"""打印可直接粘贴的 MCP 配置（V8.6）：把「怎么接进自己的 Agent」变成一条命令。

队友拿到仓库之后，不需要读代码、不需要手抄绝对路径：

    python -m agent.mcp_config                 # JSON + TOML 两种都打印
    python -m agent.mcp_config --format json   # Cline / Cursor / Claude Desktop / Windsurf
    python -m agent.mcp_config --format toml   # Codex CLI（~/.codex/config.toml）

更省事：直接写进客户端的配置文件（不用手抄、不用找文件）：

    python -m agent.mcp_config --install codex   # ~/.codex/config.toml
    python -m agent.mcp_config --install cline   # cline_mcp_settings.json
    python -m agent.mcp_config --install cursor  # ~/.cursor/mcp.json
    python -m agent.mcp_config --install claude  # claude_desktop_config.json

写之前会自动备份成 <原文件名>.bak-plecs-agent；已有同名服务段会被替换而不是重复追加
（Codex 的 TOML 段按 `[mcp_servers.<name>]` 到下一个表头整段替换，JSON 只覆盖
mcpServers 里那一个键，其它服务原样保留）。写完重启客户端即可。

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
import os
import shutil
import sys
from pathlib import Path

__all__ = [
    "build_spec", "render_json", "render_toml", "main",
    "target_config_path", "install_codex", "install_json",
]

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


# ---------------------------------------------------------------------------
# 自动写入客户端配置文件（--install）
# ---------------------------------------------------------------------------

AGENT_LABELS = {
    "codex": "Codex",
    "cursor": "Cursor",
    "claude": "Claude Desktop",
    "cline": "VS Code / Cline",
}


def target_config_path(agent: str) -> Path:
    """按客户端名给出配置文件路径；不认识的客户端抛 ValueError。"""

    home = Path.home()
    appdata = os.environ.get("APPDATA")
    roaming = Path(appdata) if appdata else home / "AppData" / "Roaming"

    if agent == "codex":
        return home / ".codex" / "config.toml"

    if agent == "cursor":
        return home / ".cursor" / "mcp.json"

    if agent == "claude":
        return roaming / "Claude" / "claude_desktop_config.json"

    if agent == "cline":
        return (roaming / "Code" / "User" / "globalStorage"
                / "saoudrizwan.claude-dev" / "settings"
                / "cline_mcp_settings.json")

    raise ValueError(
        "不支持的客户端：%s（可用：%s）" % (agent, " / ".join(AGENT_LABELS)))


def _backup(path: Path) -> Path | None:
    """写之前先备份一份（<原文件名>.bak-plecs-agent），改坏了也能还原。"""

    if not path.is_file():
        return None

    backup = path.with_name(path.name + ".bak-plecs-agent")
    shutil.copy2(path, backup)
    return backup


def _markers(name: str) -> tuple[str, str]:
    """托管块的起止注释行：用于幂等替换（重复执行结果一致）。"""

    return ("# >>> mcp_servers.%s (plecs-agent managed) >>>" % name,
            "# <<< mcp_servers.%s <<<" % name)


def _strip_toml_section(text: str, name: str) -> str:
    """去掉已存在的 [mcp_servers.<name>]（含子表与托管块标记），其余逐字保留。"""

    header = "[mcp_servers.%s]" % name
    prefix = "[mcp_servers.%s." % name
    start_mark, end_mark = _markers(name)
    kept: list[str] = []
    skipping = False
    in_marked = False

    for line in text.splitlines(keepends=True):

        stripped = line.strip()

        if stripped == start_mark:
            in_marked = True
            continue

        if in_marked:
            if stripped == end_mark:
                in_marked = False
            continue

        if stripped.startswith("["):
            skipping = stripped == header or stripped.startswith(prefix)

        if not skipping:
            kept.append(line)

    return "".join(kept)


def install_codex(spec: dict, path: Path) -> str:
    """把 [mcp_servers.<name>] 写进 Codex 的 config.toml（幂等：同名段整段替换）。"""

    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    body = _strip_toml_section(text, spec["name"]).rstrip()
    start_mark, end_mark = _markers(spec["name"])
    block = "\n".join([start_mark, render_toml(spec), end_mark])

    new_text = (body + "\n\n" + block + "\n") if body else (block + "\n")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_text, encoding="utf-8")
    return new_text


def install_json(spec: dict, path: Path) -> dict:
    """把 mcpServers.<name> 合并进 JSON 配置（同文件里的其它服务原样保留）。"""

    if path.is_file():
        raw = path.read_text(encoding="utf-8").strip()
        data = json.loads(raw) if raw else {}
    else:
        data = {}

    if not isinstance(data, dict):
        raise ValueError("%s 顶层不是 JSON 对象，不敢改" % path)

    servers = data.get("mcpServers")

    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers

    entry: dict = {"command": spec["command"], "args": spec["args"]}

    if spec.get("cwd"):
        entry["cwd"] = spec["cwd"]

    entry["env"] = spec["env"]
    servers[spec["name"]] = entry

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return data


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
    parser.add_argument("--install", choices=tuple(AGENT_LABELS), default=None,
                        help="直接写进该客户端的配置文件（codex / cursor / "
                             "claude / cline），写完提示重启")
    parser.add_argument("--config", default=None,
                        help="配合 --install：覆盖目标配置文件路径"
                             "（默认去各客户端标准位置找）")
    return parser


def main(argv: list[str] | None = None) -> int:

    args = build_parser().parse_args(argv)

    spec = build_spec(name=args.name, mode=args.mode,
                      python=args.python, cwd=args.cwd,
                      rpc_port=args.rpc_port)

    if args.install:
        path = (Path(args.config).expanduser() if args.config
                else target_config_path(args.install))
        backup = _backup(path)

        try:
            if args.install == "codex":
                install_codex(spec, path)
            else:
                install_json(spec, path)
        except Exception as exc:                                   # noqa: BLE001
            print("写入失败：%s: %s" % (type(exc).__name__, exc),
                  file=sys.stderr)
            return 3

        print("已写入：%s" % path)

        if backup is not None:
            print("原文件已备份：%s" % backup)

        print("→ 重启 %s 让配置生效。" % AGENT_LABELS[args.install])
        print("→ 验证：让它执行 plecs_model_status（PLECS 需先启动并开 XML-RPC）。")
        return 0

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
