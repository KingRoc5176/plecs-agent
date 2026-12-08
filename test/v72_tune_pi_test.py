"""V7.2 整定工具验证：plecs_tune_pi（第 13 个 MCP 工具）

安全设计（本脚本的核心约束）：
    全程使用假 proxy + 打桩的 PlecsBridge.reload_model，
    **绝不会**真的向 PLECS 发起 get/set/close/load/simulate，
    也不会启动 LLM。测试产物写入临时目录，不污染 results/ 与 agent/logs/。

验证目标：
    1. 16 个工具全部注册，plecs_tune_pi 在列且只要求 4 个必填参数；
    2. 非法入参在触碰 PLECS 之前就被拒绝（返回“参数无效”）；
    3. _LocalMCPToolClient 的接口语义与 MCPToolClient 一致（含错误前缀）；
    4. PlecsBridge 注入外部通道后不建子进程、也不关闭外部通道；
    5. AutoTuner 接受注入的 bridge；
    6. 没有 LLM 配置时，完整整定被拦下并给出可执行的下一步；
    7. PLECS 侧重载失败时，返回体是可读的失败报告（不抛栈）。

运行：
    cd D:\\PLECS_AGENT
    $env:PYTHONIOENCODING='utf-8'
    & 'D:\\Python\\python.exe' test\\v72_tune_pi_test.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import types
from pathlib import Path

SERVER_DIR = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "server")

if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import mcp_server  # noqa: E402

PASSED = []
FAILED = []

# 用一个真实存在的 .plecs 当 model_file（只做存在性校验，不会被 load）
MODEL_FILE = r"D:\PLECS4.7.5\projects\BUCK.plecs"
MODEL = "BUCK"
CTRL_V = "BUCK/Continuous PID\nController1"
CTRL_I = "BUCK/Continuous PID\nController"


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
        print("  [通过] %s" % name)

    else:
        FAILED.append(name)
        print("  [失败] %s %s" % (name, detail))


def section(title: str) -> None:
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)


def run(coro):
    """测试里需要一个同步执行协程的小工具（与工具内部逻辑无关）。"""

    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# 0. 工具注册
# ---------------------------------------------------------------------------

section("0. 工具注册")

registered = {tool.name for tool in run(mcp_server.mcp.list_tools())}
print("  实际注册 %d 个：%s" % (len(registered), ", ".join(sorted(registered))))

check("注册数量不少于 16（V7.5 基线；后续版本只增不减）",
      len(registered) >= 16, "实际 %d 个" % len(registered))
check("plecs_tune_pi 已注册", "plecs_tune_pi" in registered)

schema = {tool.name: tool for tool in run(mcp_server.mcp.list_tools())}
required = schema["plecs_tune_pi"].inputSchema.get("required") or []
check("必填参数只有 4 个", sorted(required) == sorted(
    ["model_name", "model_file", "ctrl_voltage", "ctrl_current"]), str(required))

for name in ("get_component", "set_component_parameters", "simulate_model",
             "analyze_waveform", "list_simulation_runs", "load_simulation_run",
             "plot_waveform", "plecs_inspect_schematic", "plecs_screenshot",
             "plecs_theory_pi", "plecs_build_topology", "plecs_open_model"):
    check("%s 仍在" % name, name in registered)


# ---------------------------------------------------------------------------
# 1. 假 proxy：让本脚本永远碰不到真实 PLECS
# ---------------------------------------------------------------------------

section("1. 安装假 proxy（隔离真实 PLECS）")


class _FakePlecs:
    """记录调用、从不接触真实 PLECS 的假 RPC 端点。"""

    def __init__(self) -> None:
        self.calls: list = []

    def get(self, path):
        self.calls.append(("get", path))
        raise RuntimeError("假 proxy：禁止访问真实模型")

    def set(self, *args):
        self.calls.append(("set",) + args)
        raise RuntimeError("假 proxy：禁止写入")

    def simulate(self, *args, **kwargs):
        self.calls.append(("simulate", args, kwargs))
        raise RuntimeError("假 proxy：禁止仿真")

    def close(self, name):
        self.calls.append(("close", name))
        raise RuntimeError("假 proxy：禁止 close")

    def load(self, path):
        self.calls.append(("load", path))
        raise RuntimeError("假 proxy：禁止 load")


class _FakeProxy:
    def __init__(self) -> None:
        self.plecs = _FakePlecs()


fakes = _FakeProxy()
_ORIGINAL_PROXY = mcp_server.proxy
mcp_server.proxy = fakes

# 临时目录：整定结果与日志都写这里，不污染仓库
TMP_ROOT = tempfile.mkdtemp(prefix="v72_tune_")
_ORIGINAL_LOG_DIR = mcp_server.TUNE_LOG_DIR
_ORIGINAL_BASE_DIR = mcp_server.TUNE_BASE_DIR
mcp_server.TUNE_LOG_DIR = os.path.join(TMP_ROOT, "logs")
mcp_server.TUNE_BASE_DIR = os.path.join(TMP_ROOT, "auto_tuning")

check("假 proxy 已安装", mcp_server.proxy is fakes)
check("整定产物改到临时目录", mcp_server.TUNE_BASE_DIR.startswith(TMP_ROOT))

# ---------------------------------------------------------------------------
# 2. 参数校验：全部在触碰 PLECS 之前就该被拒绝
# ---------------------------------------------------------------------------

section("2. 参数校验")

fakes.plecs.calls.clear()

BASE = dict(model_name=MODEL, model_file=MODEL_FILE,
            ctrl_voltage=CTRL_V, ctrl_current=CTRL_I)

cases = [
    ("model_name 为空", dict(BASE, model_name="   ")),
    ("model_file 不存在",
     dict(BASE, model_file=r"D:\PLECS4.7.5\projects\__none__.plecs")),
    ("model_file 非 .plecs",
     dict(BASE, model_file=r"D:\PLECS4.7.5\projects\BUCK.txt")),
    ("ctrl_voltage 为空", dict(BASE, ctrl_voltage="")),
    ("ctrl_current 为空", dict(BASE, ctrl_current="   ")),
    ("ctrl 路径前缀不符",
     dict(BASE, ctrl_voltage="别的模型/Continuous PID")),
    ("band_pct 越界", dict(BASE, band_pct=0.0)),
    ("fc_v 不小于 fc_i", dict(BASE, fc_v_hz=2000.0, fc_i_hz=1000.0)),
    ("plant 非法", dict(BASE, plant="voutt")),
    ("max_rounds 为 0", dict(BASE, max_rounds=0)),
    ("max_rounds 超上限", dict(BASE, max_rounds=999)),
    ("start_params 值太少", dict(BASE, start_params="1,2,3")),
    ("start_params 含负数", dict(BASE, start_params="1,-2,3,4")),
    ("full_stop_s 非正", dict(BASE, full_stop_s=0.0)),
    ("max_step_s 为负", dict(BASE, max_step_s=-1e-5)),
]

for label, kwargs in cases:
    text = mcp_server.plecs_tune_pi(**kwargs)
    check("%s 被拒绝" % label, text.startswith("参数无效"), text[:120])

check("非法入参全程没有触碰 PLECS", fakes.plecs.calls == [],
      str(fakes.plecs.calls))



# ---------------------------------------------------------------------------
# 3. 本地工具通道
# ---------------------------------------------------------------------------

section("3. _LocalMCPToolClient")

local = mcp_server._LocalMCPToolClient()

check("暴露 4 个工具名",
      sorted(local.tool_names)
      == sorted(mcp_server._LocalMCPToolClient.ALLOWED_TOOLS),
      str(local.tool_names))

check("未放行 plecs_build_topology",
      "plecs_build_topology" not in local.tool_names)

rejected = run(local.call_tool("plecs_build_topology",
                               {"template_model": MODEL_FILE}))
check("越权工具被拒绝", rejected.startswith("[工具返回错误]"), rejected[:120])

missing = run(local.call_tool("list_simulation_runs", {}))
check("未在允许表里的工具被拒绝",
      missing.startswith("[工具返回错误]"), missing[:120])

read_text = run(local.call_tool("get_component",
                                {"component_path": "%s/R1" % MODEL}))
check("get_component 走了真实工具实现",
      read_text.startswith("读取失败"), read_text[:120])
check("假 proxy 确实被调用", any(c[0] == "get" for c in fakes.plecs.calls),
      str(fakes.plecs.calls))

wrong_args = run(local.call_tool("get_component", {"unexpected": 1}))
check("参数不匹配时返回错误前缀",
      wrong_args.startswith("[工具返回错误]"), wrong_args[:120])

run(local.close())
after_close = run(local.call_tool("get_component",
                                  {"component_path": "%s/R1" % MODEL}))
check("关闭后拒绝调用", after_close.startswith("[工具返回错误]"),
      after_close[:120])
check("关闭不会影响外层通道", mcp_server.proxy is fakes)



# ---------------------------------------------------------------------------
# 4. PlecsBridge 的通道注入语义
# ---------------------------------------------------------------------------

section("4. PlecsBridge 注入")

bridge_mod = mcp_server._import_agent_module("agent.tuning.bridge")
engine_mod = mcp_server._import_agent_module("agent.tuning.engine")
params_mod = mcp_server._import_agent_module("agent.tuning.params")
metrics_mod = mcp_server._import_agent_module("agent.tuning.metrics")

created_clients = []


class _FakeMCPToolClient:
    """替代真实 MCPToolClient：只记录，不启动子进程。"""

    def __init__(self, server_path, call_timeout_s=600.0) -> None:
        created_clients.append(server_path)
        self.tool_names = ["get_component"]
        self.closed = False

    async def __aenter__(self):
        return self

    async def close(self):
        self.closed = True


_ORIGINAL_CLIENT_CLS = bridge_mod.MCPToolClient
bridge_mod.MCPToolClient = _FakeMCPToolClient

try:
    external = mcp_server._LocalMCPToolClient()
    injected = bridge_mod.PlecsBridge(
        None, MODEL, Path(TMP_ROOT) / "runs", log=None, client=external)

    run(injected.connect())
    check("注入通道时不再新建 MCP 子进程", created_clients == [],
          str(created_clients))
    check("注入通道后 bridge 复用了它", injected._client is external)

    run(injected.close())
    check("close 不关闭外部通道", external._closed is False)

    owned = bridge_mod.PlecsBridge(
        types.SimpleNamespace(server_path="fake_server.py"), MODEL,
        Path(TMP_ROOT) / "runs", log=None)
    run(owned.connect())
    check("未注入时仍按原行为自建通道",
          created_clients == ["fake_server.py"], str(created_clients))

    run(owned.close())
    check("自建通道会被自己关闭", created_clients == ["fake_server.py"])

finally:
    bridge_mod.MCPToolClient = _ORIGINAL_CLIENT_CLS


# ---------------------------------------------------------------------------
# 5. AutoTuner 接受注入的 bridge
# ---------------------------------------------------------------------------

section("5. AutoTuner 注入")


class _NoopLog:
    def info(self, text: str) -> None:
        pass

    def rule(self, title: str = "") -> None:
        pass

    def close(self) -> None:
        pass


settings = engine_mod.TunerSettings(
    project_root=Path(tempfile.gettempdir()),
    model_name=MODEL,
    model_file=MODEL_FILE,
    ctrl_voltage=CTRL_V,
    ctrl_current=CTRL_I,
    runs_dir=Path(TMP_ROOT) / "runs",
    base_dir=Path(TMP_ROOT) / "auto_tuning",
    goals=metrics_mod.Goals(),
    initial=params_mod.ParamSet(1.0, 1.0, 1.0, 1.0),
    max_candidates=1,
)

fake_bridge = object()
tuner = engine_mod.AutoTuner(settings, None, None, _NoopLog(),
                             bridge=fake_bridge)
check("显式 bridge 被直接采用", tuner._bridge is fake_bridge)

tuner_default = engine_mod.AutoTuner(settings, None, None, _NoopLog())
check("不传 bridge 时仍是 PlecsBridge",
      isinstance(tuner_default._bridge, bridge_mod.PlecsBridge))
check("默认 bridge 未被注入外部通道",
      tuner_default._bridge._owns_client is True)




# ---------------------------------------------------------------------------
# 6. 没有 LLM 配置时：必须停在配置这一步，不能乱跑
# ---------------------------------------------------------------------------

section("6. 没有 LLM 配置时")

_KEEP = {}

for _key in ("PLECS_AGENT_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY",
             "PLECS_AGENT_BASE_URL", "PLECS_AGENT_MODEL"):
    _KEEP[_key] = os.environ.pop(_key, None)

fakes.plecs.calls.clear()

try:
    text = mcp_server.plecs_tune_pi(**BASE)

finally:
    for _key, _value in _KEEP.items():
        if _value is not None:
            os.environ[_key] = _value

check("被拦在 LLM 配置这一步", "LLM 配置不可用" in text, text[:200])
check("给出了 safety_only 的替代方案", "safety_only=True" in text)
check("这一路没有触碰 PLECS", fakes.plecs.calls == [], str(fakes.plecs.calls))


# ---------------------------------------------------------------------------
# 7. PLECS 侧重载失败：返回可读报告，且不真的 close/load
# ---------------------------------------------------------------------------

section("7. PLECS 侧失败时的返回体")

_ORIGINAL_RELOAD = bridge_mod.PlecsBridge.reload_model


def _fake_reload(self, *args, **kwargs):
    # 注意：reload_model 是**同步**方法（引擎里直接取返回值 ["ok"]），
    # 写成 async def 会得到 coroutine 对象，导致 AttributeError。
    return {"ok": False, "reason": "测试桩：故意让重载失败"}


bridge_mod.PlecsBridge.reload_model = _fake_reload
fakes.plecs.calls.clear()

try:
    text = mcp_server.plecs_tune_pi(**BASE, safety_only=True)

finally:
    bridge_mod.PlecsBridge.reload_model = _ORIGINAL_RELOAD

print("  ---- 返回体 ----")

for line in text.splitlines():
    print("  | " + line)

check("返回失败报告而不是抛栈", text.startswith("整定未完成"), text[:120])
check("点明了失败类型", ("TunerError" in text) or ("BridgeError" in text),
      text[:200])
check("给了日志路径", "日志：" in text)
check("建议了缩小问题范围的方式", "safety_only=True" in text)
check("全程没有真的 close/load 模型",
      not any(call[0] in ("close", "load") for call in fakes.plecs.calls),
      str(fakes.plecs.calls))


# ---------------------------------------------------------------------------
# 8. _run_coroutine_blocking：活动 loop 下也不能崩
# ---------------------------------------------------------------------------

section("8. _run_coroutine_blocking")


async def _sample(value):
    await asyncio.sleep(0)
    return value


check("当前无线程内 loop 时直接跑",
      mcp_server._run_coroutine_blocking(_sample(7)) == 7)


async def _outer():
    # 此刻当前线程已有活动 loop，内部应另起线程而不是抛
    # "asyncio.run() cannot be called from a running event loop"
    return mcp_server._run_coroutine_blocking(_sample("in-loop"))


check("有活动 loop 时也不崩", asyncio.run(_outer()) == "in-loop")


# ---------------------------------------------------------------------------
# 汇总与还原
# ---------------------------------------------------------------------------

section("汇总")

mcp_server.proxy = _ORIGINAL_PROXY
mcp_server.TUNE_LOG_DIR = _ORIGINAL_LOG_DIR
mcp_server.TUNE_BASE_DIR = _ORIGINAL_BASE_DIR

print("  临时目录（可删）：%s" % TMP_ROOT)
print("  通过 %d 项，失败 %d 项" % (len(PASSED), len(FAILED)))

if FAILED:
    for name in FAILED:
        print("    失败：" + name)

    print("V7.2 TEST FAILED")
    raise SystemExit(1)

print("V7.2 TEST PASSED")

