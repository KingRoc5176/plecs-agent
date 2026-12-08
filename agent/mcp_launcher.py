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
    python agent/mcp_launcher.py <server_path>
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path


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


def main() -> int:

    if len(sys.argv) != 2:
        print(
            "用法：python agent/mcp_launcher.py <server_path>",
            file=sys.stderr
        )
        return 2

    server_path = Path(sys.argv[1]).resolve()

    if not server_path.is_file():
        print(f"服务端文件不存在：{server_path}", file=sys.stderr)
        return 2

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
