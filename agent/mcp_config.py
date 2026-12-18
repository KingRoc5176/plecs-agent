"""打印可直接粘贴的 MCP 配置（V8.6）：把「怎么接进自己的 Agent」变成一条命令。

队友拿到仓库之后，不需要读代码、不需要手抄绝对路径：

    python -m agent.mcp_config                 # JSON + TOML 两种都打印
    python -m agent.mcp_config --format json   # Cline / Cursor / Claude Desktop / Windsurf
    python -m agent.mcp_config --format toml   # Codex CLI（~/.codex/config.toml）

pip 安装（`pip install git+<仓库地址>`）之后等价于：

    plecs-agent-config --format toml

两种形态的区别只有 `command/args`：
    repo 模式      : python <仓库>/agent/mcp_launcher.py <仓库>/server/mcp_server.py
    installed 模式 : plecs-agent-mcp （console script，无参数）

为什么必须走 mcp_launcher：server/mcp_server.py 里有 print，直接作为 stdio
服务端启动会让客户端报 "Failed to parse JSONRPC message from server"。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

__all__ = ["build_spec", "render_json", "render_toml", "main"]

DEFAULT_NAME = "plecs-agent"
DEFAULT_RPC_PORT = "1080"
DEFAULT_ENV = {"PYTHONIOENCODING": "utf-8"}


def _repo_root() -> Path:
    """agent/ 的上一级：仓库根（同时也是 server/ 所在目录的上一级）。"""

    return Path(__file__).resolve().parent.parent


def _launcher_path() -> Path:
    return Path(__file__).resolve().with_name("mcp_launcher.py")


def _server_path() -> Path:
    return _repo_root() / "server" / "mcp_server.py"


def build_spec(name: str = DEFAULT_NAME, mode: str = "auto",
               python: str | None = None, cwd: str | None = None,
               rpc_port: str = DEFAULT_RPC_PORT) -> dict:
    """拼出一份配置描述（JSON 与 TOML 渲染都从它出发，保证两边一致）。"""

    if mode == "auto":
        # 仓库里有 launcher 就用仓库模式；否则看 console script 装没装
        mode = "repo" if _launcher_path().is_file() else "installed"

    env = dict(DEFAULT_ENV)
    env["PLECS_RPC_PORT"] = str(rpc_port)

    if mode == "installed":
        command = "plecs-agent-mcp"
        args: list[str] = []
        cwd_value = cwd or ""

        if not shutil.which(command):
            print(
                "提示：PATH 里没找到 plecs-agent-mcp，请先 "
                "pip install .（或 pip install git+<仓库地址>）。",
                file=sys.stderr,
            )

    else:
        command = python or sys.executable
        args = [str(_launcher_path()), str(_server_path())]
        cwd_value = cwd or str(_repo_root())

        if not _server_path().is_file():
            print("提示：没找到 %s" % _server_path(), file=sys.stderr)

    return {
        "name": name,
        "mode": mode,
        "command": command,
        "args": args,
        "cwd": cwd_value,
        "env": env,
    }


def render_json(spec: dict) -> str:
    """Cline / Cursor / Claude Desktop / Windsurf 通用的 mcpServers 片段。"""

    server = {
        "command": spec["command"],
        "args": spec["args"],
    }

    if spec.get("cwd"):
        server["cwd"] = spec["cwd"]

    server["env"] = spec["env"]

    payload = {"mcpServers": {spec["name"]: server}}

    return json.dumps(payload, ensure_ascii=False, indent=2)


def _toml_str(value: str) -> str:
    """TOML 字符串：优先单引号字面量，含单引号时退回双引号转义。"""

    if "'" not in value and "\n" not in value and "\r" not in value:
        return "'" + value + "'"

    escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
                    .replace("\n", "\\n").replace("\r", "\\r"))

    return '"' + escaped + '"'


def render_toml(spec: dict) -> str:
    """Codex CLI（~/.codex/config.toml）里 `[mcp_servers.<name>]` 的写法。"""

    name = spec["name"]
    args = ", ".join(_toml_str(item) for item in spec["args"])

    lines = [
        "# 粘贴到 ~/.codex/config.toml（Codex CLI）；其它客户端用 --format json",
        "[mcp_servers.%s]" % name,
        "command = %s" % _toml_str(spec["command"]),
        "args = [%s]" % args,
    ]

    if spec.get("cwd"):
        lines.append("cwd = %s" % _toml_str(spec["cwd"]))

    lines += [
        "startup_timeout_sec = 120.0",
        "tool_timeout_sec = 1800.0",
        "",
        "[mcp_servers.%s.env]" % name,
    ]

    for key in sorted(spec["env"]):
        lines.append("%s = %s" % (key, _toml_str(spec["env"][key])))

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent.mcp_config",
        description="打印 PLECS Agent 的 MCP 客户端配置（可直接粘贴）",
    )
    parser.add_argument("--format", choices=("json", "toml", "all"),
                        default="all", help="输出格式，缺省 all（两种都打）")
    parser.add_argument("--json", dest="format", action="store_const",
                        const="json", help="等价于 --format json")
    parser.add_argument("--toml", dest="format", action="store_const",
                        const="toml", help="等价于 --format toml")
    parser.add_argument("--name", default=DEFAULT_NAME,
                        help="MCP 服务名，缺省 %s" % DEFAULT_NAME)
    parser.add_argument("--mode", choices=("auto", "repo", "installed"),
                        default="auto",
                        help="repo=git clone 方式；installed=pip 安装方式；缺省 auto")
    parser.add_argument("--python", default=None,
                        help="repo 模式下的解释器路径，缺省当前 sys.executable")
    parser.add_argument("--cwd", default=None,
                        help="工作目录，缺省仓库根（installed 模式缺省不写）")
    parser.add_argument("--rpc-port", default=DEFAULT_RPC_PORT,
                        help="PLECS XML-RPC 端口，缺省 %s" % DEFAULT_RPC_PORT)
    return parser


def main(argv: list[str] | None = None) -> int:

    args = build_parser().parse_args(argv)

    spec = build_spec(name=args.name, mode=args.mode,
                      python=args.python, cwd=args.cwd,
                      rpc_port=args.rpc_port)

    if args.format in ("json", "all"):
        print("=" * 60)
        print("JSON —— Cline / Cursor / Claude Desktop / Windsurf 的 mcpServers")
        print("=" * 60)
        print(render_json(spec))

    if args.format in ("toml", "all"):
        print("=" * 60)
        print("TOML —— Codex CLI（~/.codex/config.toml）")
        print("=" * 60)
        print(render_toml(spec))

    if args.format == "all":
        print("=" * 60)
        print("说明：PLECS 需先启动并打开 XML-RPC Server；换端口设 PLECS_RPC_PORT。")
        print("     PLECS 不在默认目录时设 PLECS_INSTALL_DIR；LLM 的 key 放 .env。")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
