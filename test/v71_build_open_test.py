"""V7.1 图生工具验证：plecs_build_topology / plecs_open_model

安全设计（本脚本的核心约束）：
    测试 plecs_open_model 前会把 mcp_server.proxy 替换成假对象，
    因此**绝对不会**真的向 PLECS 发起 plecs.load，
    即使护栏逻辑失效也只会在假对象上留下调用记录，不会动到你的模型。

验证目标：
    1. 16 个工具全部注册（7 旧 + 3 只读 + 2 图生 + 1 整定 + 2 V7.4 新增 + 1 V7.5 新增）；
    2. plecs_build_topology 能生成自证通过的 BUCK，且能被我自己的
       plecs_inspect_schematic 回读；
    3. plecs_open_model 的未保存护栏真的拦得住 load。

运行：
    cd D:\\PLECS_AGENT
    $env:PYTHONIOENCODING='utf-8'
    & 'D:\\Python\\python.exe' test\\v71_build_open_test.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile

SERVER_DIR = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "server")

if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import mcp_server  # noqa: E402

PASSED = []
FAILED = []

TEMPLATE = r"D:\PLECS4.7.5\projects\BUCK.plecs"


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


# ---------------------------------------------------------------------------
# 0. 注册与既有工具完整性
# ---------------------------------------------------------------------------

section("0. 工具注册")

registered = {tool.name for tool in asyncio.run(mcp_server.mcp.list_tools())}
print("  实际注册 %d 个：%s" % (len(registered), ", ".join(sorted(registered))))

check("注册数量不少于 16（V7.5 基线；后续版本只增不减）",
      len(registered) >= 16, "实际 %d 个" % len(registered))

for tool_name in ("get_component", "set_component_parameters",
                  "simulate_model", "analyze_waveform",
                  "list_simulation_runs", "load_simulation_run",
                  "plot_waveform", "plecs_inspect_schematic",
                  "plecs_screenshot", "plecs_theory_pi",
                  "plecs_build_topology", "plecs_open_model",
                  "plecs_tune_pi"):
    check("%s 已注册" % tool_name, tool_name in registered)


# ---------------------------------------------------------------------------
# 1. 假 proxy：让 load 永远不可能真的打出去
# ---------------------------------------------------------------------------

section("1. 安装假 proxy（隔离真实 PLECS）")


class _FakePlecs:
    """记录调用、从不接触真实 PLECS 的假 RPC 端点。"""

    def __init__(self) -> None:
        self.load_calls: list = []
        self.get_calls: list = []

    def load(self, path):
        self.load_calls.append(path)
        return 0

    def get(self, name):
        self.get_calls.append(name)
        return [["Name", name], ["TimeSpan", "0.2"], ["MaxStep", "1e-05"]]


class _FakeProxy:
    def __init__(self) -> None:
        self.plecs = _FakePlecs()


_ORIGINAL_PROXY = mcp_server.proxy
fake = _FakeProxy()
mcp_server.proxy = fake

check("假 proxy 已安装", mcp_server.proxy is fake)


# ---------------------------------------------------------------------------
# 2. plecs_build_topology
# ---------------------------------------------------------------------------

section("2. plecs_build_topology")

work_dir = tempfile.mkdtemp(prefix="v71_build_")
target = os.path.join(work_dir, "v71_buck.plecs")

text = mcp_server.plecs_build_topology(
    template_model=TEMPLATE,
    output_file=target,
    vin_v=50.0,
    inductance_h=300e-6,
    capacitance_f=1000e-6,
    load_resistance_ohm=30.0,
    fsw_hz=20000.0,
    duty=0.5,
)
print(text[-1600:])

check("生成过程未报错", "拓扑生成失败" not in text, text[:200])
check("输出文件已创建", os.path.isfile(target), target)
check("自证全部通过", "自证全部通过" in text,
      [line for line in text.splitlines() if "[NG]" in line][:5])

if os.path.isfile(target):
    content = open(target, encoding="utf-8", errors="replace").read()

    for part in ("BUCK_S1", "BUCK_L1", "BUCK_D1", "BUCK_C1", "BUCK_R1",
                 "BUCK_PWM", "BUCK_GND", "BUCK_OUT"):
        check("文件含元件 %s" % part, part in content)

    # 用我们自己的只读工具回读，形成闭环
    echo = mcp_server.plecs_inspect_schematic(target)
    check("inspect 能回读生成文件", "元件（共" in echo, echo[:120])
    check("回读结果含 BUCK_S1", "BUCK_S1" in echo)
    check("回读出现电气连接", "电气连接" in echo)

section("2.1 输入校验")

bad_duty = mcp_server.plecs_build_topology(
    template_model=TEMPLATE, output_file=os.path.join(work_dir, "d.plecs"),
    duty=1.5)
check("duty=1.5 被拒绝", "参数无效" in bad_duty, bad_duty[:100])

bad_neg = mcp_server.plecs_build_topology(
    template_model=TEMPLATE, output_file=os.path.join(work_dir, "n.plecs"),
    inductance_h=-1e-3)
check("负电感被拒绝", "参数无效" in bad_neg, bad_neg[:100])

bad_tpl = mcp_server.plecs_build_topology(
    template_model=r"D:\PLECS4.7.5\projects\__none__.plecs")
check("模板不存在被拒绝", "参数无效" in bad_tpl, bad_tpl[:100])

same = mcp_server.plecs_build_topology(
    template_model=TEMPLATE, output_file=TEMPLATE)
check("输出=模板被拒绝", "不能是 template_model 本身" in same, same[:120])

existing = mcp_server.plecs_build_topology(
    template_model=TEMPLATE, output_file=target, overwrite=False)
check("已存在且未 overwrite 被拒绝",
      "拓扑生成失败" in existing, existing[:150])


# ---------------------------------------------------------------------------
# 3. plecs_open_model 的未保存护栏
# ---------------------------------------------------------------------------

section("3. plecs_open_model 护栏（假 proxy + 伪造窗口标题）")

# 伪造 get_window_info：真实窗口状态随用户操作变化，
# 只有伪造标题才能确定性覆盖「未保存 / 读不到 / 已保存」三种场景。
import types  # noqa: E402

gui_mod = mcp_server._import_agent_module("agent.plecs.gui_session")
_ORIGINAL_INFO_FN = gui_mod.get_window_info


def _patch_title(title: str) -> None:
    gui_mod.get_window_info = lambda *a, **k: types.SimpleNamespace(
        title=title, hwnd=1, pid=0)


def _patch_no_window() -> None:
    def _raise(*a, **k):
        raise RuntimeError("没有可用的 PLECS 窗口")

    gui_mod.get_window_info = _raise


try:
    # ---- 场景 A：标题带 * → 必须拒绝 ----
    _patch_title("BUCK *")
    fake.plecs.load_calls.clear()
    fake.plecs.get_calls.clear()

    guard_a = mcp_server.plecs_open_model(target)
    print("  [A 未保存] " + guard_a.splitlines()[0])

    check("A 未保存时被拒绝", fake.plecs.load_calls == [],
          "load 竟被调用：%r" % fake.plecs.load_calls)
    check("A 提示未保存", "未保存" in guard_a, guard_a[:150])
    check("A 给出 confirm_open=True 指引", "confirm_open=True" in guard_a)

    # ---- 场景 B：读不到窗口 → 必须拒绝 ----
    _patch_no_window()
    fake.plecs.load_calls.clear()

    guard_b = mcp_server.plecs_open_model(target)
    print("  [B 读不到窗口] " + guard_b.splitlines()[0])

    check("B 读不到标题时被拒绝", fake.plecs.load_calls == [],
          "load 竟被调用：%r" % fake.plecs.load_calls)
    check("B 提示无法确认保存状态", "无法读取 PLECS 窗口标题" in guard_b,
          guard_b[:150])

    # ---- 场景 C：已保存（无 *）→ 放行 ----
    _patch_title("BUCK")
    fake.plecs.load_calls.clear()
    fake.plecs.get_calls.clear()

    ok_c = mcp_server.plecs_open_model(target)

    check("C 已保存时放行", len(fake.plecs.load_calls) == 1,
          str(fake.plecs.load_calls))
    check("C load 路径正确",
          bool(fake.plecs.load_calls) and
          os.path.abspath(fake.plecs.load_calls[0]) == os.path.abspath(target))
    check("C load 后按模型名回读", fake.plecs.get_calls == ["v71_buck"],
          str(fake.plecs.get_calls))
    check("C 返回值含模型名", "v71_buck" in ok_c)
    check("C 返回值含 TimeSpan", "TimeSpan" in ok_c)

    # ---- 场景 D：带 * 但显式确认 → 放行 ----
    _patch_title("BUCK *")
    fake.plecs.load_calls.clear()

    mcp_server.plecs_open_model(target, confirm_open=True)
    check("D 显式确认后放行", len(fake.plecs.load_calls) == 1,
          str(fake.plecs.load_calls))

finally:
    gui_mod.get_window_info = _ORIGINAL_INFO_FN

check("窗口信息函数已还原", gui_mod.get_window_info is _ORIGINAL_INFO_FN)

section("3.1 输入校验")

fake.plecs.load_calls.clear()

bad_path = mcp_server.plecs_open_model(
    r"D:\PLECS4.7.5\projects\__none__.plecs", confirm_open=True)
check("不存在的文件被拒绝", bad_path.startswith("参数无效"), bad_path[:100])

bad_ext = mcp_server.plecs_open_model(
    r"D:\PLECS4.7.5\projects\BUCK.txt", confirm_open=True)
check("非 .plecs 后缀被拒绝", bad_ext.startswith("参数无效"), bad_ext[:100])
check("非法输入没有触达 load", fake.plecs.load_calls == [],
      str(fake.plecs.load_calls))


# ---------------------------------------------------------------------------
# 4. 还原 proxy
# ---------------------------------------------------------------------------

section("4. 还原真实 proxy")

mcp_server.proxy = _ORIGINAL_PROXY
check("proxy 已还原", mcp_server.proxy is _ORIGINAL_PROXY)
check("还原后不是假对象", mcp_server.proxy is not fake)


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------

section("汇总")
print("通过 %d 项，失败 %d 项" % (len(PASSED), len(FAILED)))
print("临时产物目录：%s" % work_dir)

if FAILED:
    for name in FAILED:
        print("  ✗ %s" % name)

    raise SystemExit(1)

print("全部通过。")

