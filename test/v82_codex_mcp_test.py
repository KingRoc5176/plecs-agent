"""V8.2 Codex 移植回归：同一套 MCP 服务在 Cline 与 Codex 里的注册必须一致且真能握手

为什么要这个文件
----------------
2026-11-19 把 `plecs-agent` 从 Cline 搬到 Codex（`codex mcp add`）。
这件事有三个只在**注册层**才会踩的坑，工具本身一个都不报：

1. 必须走两参数启动器（`agent\\mcp_launcher.py server\\mcp_server.py`）。
   直接写 `server\\mcp_server.py` 时，导入期的 `print` 会污染 stdout，
   客户端只报 `Failed to parse JSONRPC message`，看起来像服务坏了；
2. Codex 默认 `startup_timeout_sec` 只有 10 s，而本服务导入 matplotlib +
   恢复 `results\\latest_simulation.json`（十几万点）冷启动就要数秒，容易超时；
3. `plecs_tune_pi` 一轮整定可能几分钟，Codex 默认 `tool_timeout_sec = 60` 会中途切断。

还有一条**不是配置错、但极易误判**的现象：Codex 在每个 step 开头才采集工具清单，
首个 step 时服务若还没握手完（本服务冷启动 1.5~2 s），那一步的 `tool_search`
就是 0 条；只要这一步发生过任意一次工具调用，第二个 step 的清单就正常了。
`startup_timeout_sec` 不参与这个等待。详见 `agent\\README.md` 的 0.3.2 节。

本文件把这三条固化成可重复执行的分层检查：

    L0 配置存在   Cline 的 cline_mcp_settings.json 与 Codex 的 config.toml 都可读
    L1 注册一致   两侧 command / args 逐项相同，且 args 必须是两参数启动器形式
    L2 Codex 字段  enabled / transport / cwd / startup_timeout_sec / tool_timeout_sec
    L3 真实握手    按 **Codex 配置本身** 拉起进程，initialize + list_tools，
                   19 个工具全部在册（只增不减）

运行
----
    cd D:\\PLECS_AGENT
    $env:PYTHONIOENCODING='utf-8'
    python test\\v82_codex_mcp_test.py                 # 全跑（L3 会真起一个子进程）
    python test\\v82_codex_mcp_test.py --no-handshake  # 只查配置，不拉起服务
    python test\\v82_codex_mcp_test.py --codex-config "C:\\path\\config.toml"

安全约定
--------
1. L3 只调用 `initialize` / `list_tools`，**不调用任何工具**——不连 PLECS、
   不写 `results\\`、不动模型文件；
2. 子进程环境 = 当前进程环境 + 配置里的 `env`（与 Codex 的行为一致），
   不改任何全局设置；
3. 只读配置与文件，不写盘。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tomllib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CLINE_CONFIG = os.path.join(
    os.path.expanduser("~"), ".cline", "data", "settings",
    "cline_mcp_settings.json"
)

CODEX_CONFIG = os.path.join(os.path.expanduser("~"), ".codex", "config.toml")

SERVER_NAME = "plecs-agent"

EXPECTED_TOOLS = (
    "get_component",
    "set_component_parameters",
    "simulate_model",
    "analyze_waveform",
    "list_simulation_runs",
    "load_simulation_run",
    "plot_waveform",
    "plecs_inspect_schematic",
    "plecs_lint_schematic",
    "plecs_style_schematic",
    "plecs_screenshot",
    "plecs_theory_pi",
    "plecs_build_topology",
    "plecs_build_circuit",
    "plecs_connect",
    "plecs_open_model",
    "plecs_model_status",
    "plecs_patch_model",
    "plecs_tune_pi",
)

# L2 的下限：冷启动实测 5~8 s，给 10 倍余量；tune_pi 实测可达数分钟
STARTUP_TIMEOUT_MIN = 60.0
TOOL_TIMEOUT_MIN = 600.0

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    """记录一条断言结果。"""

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
# 命令行开关
# ---------------------------------------------------------------------------

HANDSHAKE = True

_argv = sys.argv[1:]
_index = 0

while _index < len(_argv):

    _arg = _argv[_index]

    if _arg == "--no-handshake":
        HANDSHAKE = False

    elif _arg == "--codex-config" and _index + 1 < len(_argv):
        _index += 1
        CODEX_CONFIG = _argv[_index]

    elif _arg == "--cline-config" and _index + 1 < len(_argv):
        _index += 1
        CLINE_CONFIG = _argv[_index]

    else:
        print("未知参数：%s" % _arg)
        sys.exit(2)

    _index += 1


# ---------------------------------------------------------------------------
# L0 配置存在
# ---------------------------------------------------------------------------

section("L0 配置文件可读")

cline_entry: dict = {}

try:
    with open(CLINE_CONFIG, encoding="utf-8") as handle:
        cline_data = json.load(handle)

    cline_entry = (cline_data.get("mcpServers") or {}).get(SERVER_NAME) or {}
    check("Cline 配置含 %r 条目" % SERVER_NAME, bool(cline_entry),
          "文件：%s" % CLINE_CONFIG)

except Exception as exc:  # noqa: BLE001
    check("Cline 配置可读", False, "%s：%s" % (CLINE_CONFIG, exc))

codex_data: dict = {}

try:
    with open(CODEX_CONFIG, "rb") as handle:
        codex_data = tomllib.load(handle)

    check("Codex config.toml 可解析", True)

except Exception as exc:  # noqa: BLE001
    check("Codex config.toml 可解析", False, "%s：%s" % (CODEX_CONFIG, exc))

codex_entry: dict = (
    (codex_data.get("mcp_servers") or {}).get(SERVER_NAME) or {}
)

check("Codex 配置含 %r 条目" % SERVER_NAME, bool(codex_entry),
      "文件：%s" % CODEX_CONFIG)


# ---------------------------------------------------------------------------
# L1 两侧注册一致
# ---------------------------------------------------------------------------

section("L1 Cline / Codex 注册一致")

cline_command = str(cline_entry.get("command", ""))
cline_args = [str(item) for item in (cline_entry.get("args") or [])]

codex_command = str(codex_entry.get("command", ""))
codex_args = [str(item) for item in (codex_entry.get("args") or [])]

check("command 相同",
      bool(cline_command) and cline_command == codex_command,
      "Cline=%r Codex=%r" % (cline_command, codex_command))

check("args 逐项相同",
      bool(cline_args) and cline_args == codex_args,
      "Cline=%r Codex=%r" % (cline_args, codex_args))

check("args 是两参数启动器形式",
      len(codex_args) == 2
      and os.path.basename(codex_args[0]).lower() == "mcp_launcher.py"
      and os.path.basename(codex_args[1]).lower() == "mcp_server.py",
      "实际：%r（直接跑 mcp_server.py 会让 print 污染 stdout）" % (codex_args,))

for path in (codex_command, *codex_args):

    if path and not os.path.exists(path):
        check("路径存在：%s" % path, False)
        break

else:
    check("command / args 指向的文件都存在", True)


# ---------------------------------------------------------------------------
# L2 Codex 字段
# ---------------------------------------------------------------------------

section("L2 Codex 条目字段")

check("enabled=true", codex_entry.get("enabled", True) is not False,
      "实际：%r" % (codex_entry.get("enabled"),))

check("使用 stdio 传输（无 url）", "url" not in codex_entry,
      "实际：%r" % (codex_entry.get("url"),))

check("cwd 指向仓库根",
      os.path.abspath(str(codex_entry.get("cwd", ""))) ==
      os.path.abspath(REPO_ROOT),
      "实际：%r，期望：%r" % (codex_entry.get("cwd"), REPO_ROOT))

startup = float(codex_entry.get("startup_timeout_sec", 10.0))
tool = float(codex_entry.get("tool_timeout_sec", 60.0))

check("startup_timeout_sec >= %.0f" % STARTUP_TIMEOUT_MIN,
      startup >= STARTUP_TIMEOUT_MIN, "实际：%s" % startup)

check("tool_timeout_sec >= %.0f" % TOOL_TIMEOUT_MIN,
      tool >= TOOL_TIMEOUT_MIN, "实际：%s" % tool)

codex_env = {str(k): str(v) for k, v in (codex_entry.get("env") or {}).items()}

check("env 指定 PLECS_RPC_PORT", "PLECS_RPC_PORT" in codex_env,
      "实际：%r" % (sorted(codex_env),))


# ---------------------------------------------------------------------------
# L3 按 Codex 配置真实握手
# ---------------------------------------------------------------------------

section("L3 真实握手（按 Codex 配置拉起进程）")

if not HANDSHAKE:
    print("  [跳过] --no-handshake")

elif not codex_command or not codex_args:
    check("握手前置条件", False, "Codex 条目缺 command / args")

else:

    async def handshake() -> tuple[str, str, list[str]]:
        """initialize + list_tools；不调用任何工具。"""

        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        env = dict(os.environ)
        env.update(codex_env)

        params = StdioServerParameters(
            command=codex_command,
            args=codex_args,
            env=env,
            cwd=codex_entry.get("cwd") or None,
            encoding="utf-8",
            encoding_error_handler="replace",
        )

        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:

                info = await session.initialize()
                tools = await session.list_tools()

                return (
                    info.serverInfo.name,
                    info.serverInfo.version,
                    sorted(tool.name for tool in tools.tools),
                )

    try:
        server_name, server_version, tool_names = asyncio.run(handshake())

    except Exception as exc:  # noqa: BLE001
        check("initialize + list_tools 成功", False,
              "%s: %s" % (type(exc).__name__, exc))

    else:
        check("initialize + list_tools 成功", True)

        check("serverInfo 是 PLECS Agent",
              server_name == "PLECS Agent",
              "实际：%r %s" % (server_name, server_version))

        missing = [name for name in EXPECTED_TOOLS if name not in tool_names]

        check("%d 个工具全部在册" % len(EXPECTED_TOOLS), not missing,
              "缺少：%r（实际 %d 个）" % (missing, len(tool_names)))

        print("  工具数：%d；serverInfo：%s %s"
              % (len(tool_names), server_name, server_version))


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------

print("\n" + "=" * 60)
print("通过 %d 项，失败 %d 项" % (len(PASSED), len(FAILED)))

for name in FAILED:
    print("  失败：%s" % name)

print("=" * 60)

sys.exit(0 if not FAILED else 1)
