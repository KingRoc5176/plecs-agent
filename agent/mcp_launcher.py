"""MCP Server 启动器（不改动 server/mcp_server.py）。

背景：`mcp_server.py` 在导入阶段与个别工具里使用 `print(...)` 输出中文提示，
而 stdio 传输要求 stdout 只承载 JSON-RPC 帧，多余的行会让客户端报
"Failed to parse JSONRPC message from server"。

本启动器在**子进程内**做两件事：
1. 把 fd 1（进程 stdout）重定向到 stderr —— 所有意外的 print 变成日志；
2. 把 `sys.stdout` 换成指向"原始 stdout 管道的副本"的 TextIOWrapper，
   使 MCP SDK 写 JSON-RPC 时仍然走真正的 stdout。

因此协议流保持纯净，服务端源码零改动。

用法：
    python agent/mcp_launcher.py <server_path>   # 仓库里（与以前完全一样）
    python agent/mcp_launcher.py                 # 省略时自动定位 mcp_server.py

    pip 安装后是 console script `plecs-agent-mcp`：
    在 MCP 客户端里直接写 command = "plecs-agent-mcp"、args = [] 即可。

server_path 的定位顺序（locate_server_path）：
    1. 命令行参数；
    2. 环境变量 PLECS_AGENT_SERVER_PATH；
    3. 本包旁边的 server/mcp_server.py（仓库布局与 pip 安装布局共用这一条）。

pip 安装（代码落在 site-packages）时还会自动补一个默认值：
    PLECS_AGENT_RESULTS_DIR = ~/.plecs-agent/results
因为 site-packages 里不该写仿真产物（升级还会被删）。仓库里跑时不动任何
环境变量，results/ 仍在仓库内，行为与以前逐字一致。
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

__all__ = ["main", "locate_server_path", "is_repo_checkout"]


def is_repo_checkout(server_path: Path) -> bool:
    """server/mcp_server.py 的上一级是源码仓库（有 pyproject.toml 或 .git）吗？

    用来区分「git clone 下来直接跑」与「pip 安装进 site-packages」两种形态：
    前者不动环境变量，后者要把结果目录改道到用户主目录。
    """

    root = Path(server_path).resolve().parent.parent

    return (root / "pyproject.toml").is_file() or (root / ".git").is_dir()


def locate_server_path(argv_path: str | None = None) -> Path | None:
    """定位 mcp_server.py；找不到返回 None（由调用方给出中文提示）。"""

    candidates: list[Path] = []

    if argv_path:
        candidates.append(Path(argv_path).expanduser())

    env_path = os.environ.get("PLECS_AGENT_SERVER_PATH", "").strip()

    if env_path:
        candidates.append(Path(env_path).expanduser())

    # 本文件在 agent/ 下，上一级就是仓库根 / 安装前缀（含 server/）
    module_root = Path(__file__).resolve().parent.parent
    candidates.append(module_root / "server" / "mcp_server.py")

    for candidate in candidates:

        if candidate.is_file():
            return candidate.resolve()

    return None


def prepare_installed_defaults(server_path: Path) -> None:
    """pip 安装模式下补默认结果目录；仓库里跑什么都不做（幂等）。"""

    if os.environ.get("PLECS_AGENT_RESULTS_DIR", "").strip():
        return

    if is_repo_checkout(server_path):
        return

    os.environ["PLECS_AGENT_RESULTS_DIR"] = str(
        Path.home() / ".plecs-agent" / "results"
    )


def _split_stdout() -> None:
    """让普通 print 走 stderr，同时保留真正的 stdout 给 JSON-RPC。

    MCP SDK 在 `stdio_server()` 里使用 `sys.stdout.buffer` 写协议帧，
    而业务代码使用 `print()`（即 `sys.stdout.write`）。
    因此把 `sys.stdout` 换成一个"分裂"代理：

    - 文本写入 → stderr（变成日志）
    - `.buffer`  → 原始 stdout 管道（协议帧）

    这样无需改动 server/mcp_server.py 的任何一行。
    """

    real_buffer = sys.stdout.buffer

    try:
        sys.stdout.flush()
        sys.stderr.flush()

    except Exception:
        pass

    sys.stdout = _StdoutSplitter(sys.stderr, real_buffer)


class _StdoutSplitter:
    """文本走日志流、buffer 走协议流的 stdout 代理。"""

    def __init__(self, log_stream, protocol_buffer) -> None:
        self._log_stream = log_stream
        self.buffer = protocol_buffer

    # ---- 文本接口：全部转发到日志流 ----
    def write(self, text: str) -> int:
        return self._log_stream.write(text)

    def writelines(self, lines) -> None:
        self._log_stream.writelines(lines)

    def flush(self) -> None:
        self._log_stream.flush()

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        return self._log_stream.fileno()

    # ---- 其它属性（encoding / errors / closed 等）跟日志流一致 ----
    def __getattr__(self, item):
        return getattr(self._log_stream, item)


def main(argv: list[str] | None = None) -> int:

    args = list(sys.argv[1:] if argv is None else argv)

    if args and args[0] in ("-h", "--help"):
        print(__doc__, file=sys.stderr)
        return 0

    if len(args) > 1:
        print(
            "用法：python agent/mcp_launcher.py [server_path]"
            "（多余参数：%s）" % " ".join(args[1:]),
            file=sys.stderr,
        )
        return 2

    server_path = locate_server_path(args[0] if args else None)

    if server_path is None:
        print(
            "找不到 MCP Server 文件：请传入 server_path（如 "
            "server/mcp_server.py），或设置环境变量 PLECS_AGENT_SERVER_PATH。",
            file=sys.stderr,
        )
        return 2

    prepare_installed_defaults(server_path)

    _split_stdout()

    project_root = server_path.parent.parent

    for path in (str(server_path.parent), str(project_root)):
        if path not in sys.path:
            sys.path.insert(0, path)

    os.chdir(project_root)

    print(
        f"[launcher] 启动 MCP Server：{server_path}（stdout 已净化）",
        file=sys.stderr,
        flush=True
    )

    runpy.run_path(str(server_path), run_name="__main__")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
