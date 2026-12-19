"""一键体检：`python -m agent.doctor`

给「装完之后没反应」的队友一个不用猜的检查：逐项告诉你卡在哪。

检查项（不需要 LLM API Key，也不会去调 LLM）：
  1. Python 版本（>= 3.10）；
  2. 依赖能否导入：mcp / numpy / matplotlib / httpx / dotenv；
  3. server/mcp_server.py 与 agent/mcp_launcher.py 是否存在；
  4. 真的把 MCP Server 拉起来并列出工具（走 mcp_launcher，和客户端同一条路）；
  5. PLECS XML-RPC 端口能不能连上（localhost:PLECS_RPC_PORT，可选）；
  6. 各 MCP 客户端配置里有没有 plecs-agent（Codex / Cline / Cursor / Claude）。

退出码：0 = 硬检查全过（1、2 不在范围内的警告不算失败）；1 = 有硬失败。
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import socket
import sys
from pathlib import Path

from .config import PROJECT_ROOT, AgentConfig, ConfigError
from .mcp_client import MCPToolClient

OK = "[通过]"
WARN = "[警告]"
FAIL = "[失败]"

REQUIRED_MODULES = ("mcp", "numpy", "matplotlib", "httpx", "dotenv")

__all__ = ["main"]


def _client_config_candidates() -> dict:
    """各 MCP 客户端配置文件的标准位置（不存在的跳过）。"""

    home = Path.home()
    appdata = os.environ.get("APPDATA")
    roaming = Path(appdata) if appdata else home / "AppData" / "Roaming"

    return {
        "Codex": home / ".codex" / "config.toml",
        "Cline": (roaming / "Code" / "User" / "globalStorage"
                  / "saoudrizwan.claude-dev" / "settings"
                  / "cline_mcp_settings.json"),
        "Cursor": home / ".cursor" / "mcp.json",
        "Claude Desktop": roaming / "Claude" / "claude_desktop_config.json",
    }


async def _handshake(server_path: Path) -> tuple[bool, str]:
    """按客户端同样的方式连一次 MCP Server，返回 (是否成功, 说明)。"""

    try:
        async with MCPToolClient(server_path) as tools:
            names = sorted(t.name for t in tools.raw_tools)
            return True, "%d 个工具" % len(names)

    except Exception as exc:                                         # noqa: BLE001
        return False, "%s: %s" % (type(exc).__name__, str(exc)[:300])


def _rpc_port() -> int:
    try:
        return int(os.environ.get("PLECS_RPC_PORT", "1080"))

    except ValueError:
        return 1080


def main() -> int:
    failed = 0

    print("=" * 60)
    print("PLECS Agent 体检（python -m agent.doctor）")
    print("=" * 60)

    # 1) Python
    version = "%d.%d.%d" % sys.version_info[:3]
    good = sys.version_info >= (3, 10)
    failed += 0 if good else 1
    print("%s Python %s  解释器：%s" % (OK if good else FAIL, version,
                                       sys.executable))

    # 2) 依赖
    missing = [name for name in REQUIRED_MODULES
               if importlib.util.find_spec(name) is None]
    failed += 0 if not missing else 1

    if missing:
        print("%s 依赖缺失：%s" % (FAIL, ", ".join(missing)))
        print("        → 在仓库目录执行：python -m pip install -r requirements.txt")
    else:
        print("%s 依赖齐全：%s" % (OK, ", ".join(REQUIRED_MODULES)))

    # 3) 关键文件
    try:
        config = AgentConfig.from_env(require_api_key=False)

    except ConfigError as exc:
        print("%s 配置读取失败：%s" % (FAIL, exc))
        return 1

    server_path = Path(config.server_path)
    launcher = Path(__file__).with_name("mcp_launcher.py")
    files_ok = server_path.is_file() and launcher.is_file()
    failed += 0 if files_ok else 1
    print("%s Server 文件：%s" % (OK if server_path.is_file() else FAIL,
                                 server_path))
    print("%s 启动器：%s" % (OK if launcher.is_file() else FAIL, launcher))

    # 4) MCP 握手
    if files_ok:
        ok, detail = asyncio.run(_handshake(server_path))
        failed += 0 if ok else 1
        print("%s MCP 握手：%s" % (OK if ok else FAIL, detail))

        if not ok:
            print("        → 上面这条失败说明 Server 本身起不来，"
                  "把这里的报错发给维护者")

    # 5) PLECS XML-RPC（可选）
    port = _rpc_port()

    with socket.socket() as sock:
        sock.settimeout(1.0)
        reachable = sock.connect_ex(("127.0.0.1", port)) == 0

    print("%s PLECS XML-RPC localhost:%d：%s"
          % (OK if reachable else WARN, port,
             "可连" if reachable
             else "连不上（PLECS 没开，或没勾 XML-RPC Server）"))

    # 6) 客户端配置
    found = []

    for label, path in _client_config_candidates().items():

        if not path.is_file():
            continue

        text = path.read_text(encoding="utf-8", errors="replace")

        if "plecs-agent" in text:
            found.append("%s（%s）" % (label, path))

    if found:
        print("%s 客户端已配置：%s" % (OK, "；".join(found)))

    else:
        print("%s 没找到任何客户端配置了 plecs-agent" % FAIL)
        print("        → 在仓库目录执行：python -m agent.mcp_config "
              "--install codex（或 cline / cursor / claude）")
        failed += 1

    print("=" * 60)
    print("结论：" + ("全部通过，重启客户端即可使用" if failed == 0
                      else "有 %d 项失败，按上面带 [失败] 的提示处理" % failed))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
