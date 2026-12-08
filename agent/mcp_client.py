"""MCP stdio 客户端封装。

职责：
- 以子进程方式拉起现有 `server/mcp_server.py`（不留驻、不修改该文件）
- 读取工具列表与 inputSchema
- 把 MCP 工具 schema 转成 OpenAI function calling 的 schema
- 执行工具调用并把结果压平成文本
"""

from __future__ import annotations

import os
import sys
from contextlib import AsyncExitStack
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


# 默认启动器：把服务端的意外 print 重定向到 stderr，保持 stdout 纯净
DEFAULT_LAUNCHER = Path(__file__).resolve().parent / "mcp_launcher.py"


class MCPToolError(RuntimeError):
    """MCP 连接或工具执行失败。"""


def _server_env() -> dict[str, str]:
    """子进程环境：强制 UTF-8，避免 Windows 默认代码页破坏中文输出。"""

    env = os.environ.copy()

    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONUNBUFFERED", "1")

    return env


class MCPToolClient:
    """一个 MCP Server 子进程 + 一个 ClientSession。"""

    def __init__(
        self,
        server_path: Path,
        call_timeout_s: float = 600.0,
        python_executable: str | None = None,
        launcher_path: Path | None = None
    ) -> None:

        self._server_path = Path(server_path)
        self._launcher = Path(launcher_path) if launcher_path else DEFAULT_LAUNCHER
        self._call_timeout = timedelta(seconds=call_timeout_s)
        self._python = python_executable or sys.executable
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._tools: list = []

    # --------------------------------------------------
    # 连接生命周期
    # --------------------------------------------------

    async def __aenter__(self) -> "MCPToolClient":

        if not self._server_path.is_file():
            raise MCPToolError(
                f"MCP Server 不存在：{self._server_path}"
            )

        if not self._launcher.is_file():
            raise MCPToolError(
                f"MCP 启动器不存在：{self._launcher}"
            )

        self._stack = AsyncExitStack()

        try:
            params = StdioServerParameters(
                command=self._python,
                args=[str(self._launcher), str(self._server_path)],
                env=_server_env(),
                cwd=str(self._server_path.parent.parent)
            )

            read_stream, write_stream = await self._stack.enter_async_context(
                stdio_client(params)
            )

            self._session = await self._stack.enter_async_context(
                ClientSession(read_stream, write_stream)
            )

            await self._session.initialize()

            result = await self._session.list_tools()

            self._tools = list(result.tools)

        except Exception as exc:
            await self.close()
            raise MCPToolError(
                f"连接 MCP Server 失败：{type(exc).__name__}: {exc}"
            ) from exc

        if not self._tools:
            await self.close()
            raise MCPToolError("MCP Server 未返回任何工具。")

        return self

    async def __aexit__(self, *_exc) -> None:
        await self.close()

    async def close(self) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()

            except Exception:
                # 关闭阶段的异常不影响主流程
                pass

            finally:
                self._stack = None
                self._session = None

    # --------------------------------------------------
    # 工具信息
    # --------------------------------------------------

    @property
    def tool_names(self) -> list[str]:
        return [tool.name for tool in self._tools]

    @property
    def raw_tools(self) -> list:
        """原始 MCP Tool 对象（含 name / description / inputSchema）。"""

        return list(self._tools)

    def describe_tools(self) -> str:
        """人类可读的工具清单（用于启动日志）。"""

        lines = [f"发现 {len(self._tools)} 个 MCP 工具："]

        for tool in self._tools:
            schema = getattr(tool, "inputSchema", None) or {}
            params = list((schema.get("properties") or {}).keys())
            required = schema.get("required") or []

            param_text = ", ".join(
                (name + ("*" if name in required else ""))
                for name in params
            ) or "（无参数）"

            lines.append(f"  - {tool.name}: {param_text}")

        return "\n".join(lines)

    def to_openai_tools(self) -> list[dict]:
        """转换成 OpenAI function calling 的 tools 数组。"""

        tools: list[dict] = []

        for tool in self._tools:

            schema = getattr(tool, "inputSchema", None) or {}

            if not isinstance(schema, dict) or not schema.get("type"):
                schema = {"type": "object", "properties": {}}

            tools.append({
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": (tool.description or tool.name).strip(),
                    "parameters": schema
                }
            })

        return tools

    # --------------------------------------------------
    # 工具调用
    # --------------------------------------------------

    async def call_tool(self, name: str, arguments: dict) -> str:
        """执行工具并返回文本结果。

        连接层失败抛 MCPToolError；
        工具自身报错（isError=True）以文本返回，交由 LLM 处理。
        """

        if self._session is None:
            raise MCPToolError("MCP 会话未建立，无法调用工具。")

        if name not in self.tool_names:
            raise MCPToolError(
                f"工具不存在：{name}；可用工具：{', '.join(self.tool_names)}"
            )

        try:
            result = await self._session.call_tool(
                name, arguments, read_timeout_seconds=self._call_timeout
            )

        except Exception as exc:
            raise MCPToolError(
                f"调用工具 {name} 失败：{type(exc).__name__}: {exc}"
            ) from exc

        text = self._flatten_content(result)

        if getattr(result, "isError", False):
            return f"[工具返回错误] {text}"

        return text

    @staticmethod
    def _flatten_content(result) -> str:
        """把 CallToolResult.content 压平成文本。"""

        parts: list[str] = []

        for item in getattr(result, "content", None) or []:

            text = getattr(item, "text", None)

            if isinstance(text, str):
                parts.append(text)
                continue

            item_type = getattr(item, "type", None)

            if item_type == "image":
                parts.append("[图片内容] MCP 未返回 base64 图片数据。")
                continue

            parts.append(f"[{item_type or 'unknown'} 内容] {item!r}")

        if not parts:

            structured = getattr(result, "structuredContent", None)

            if structured:
                return str(structured)

            return "（工具未返回任何内容）"

        return "\n".join(parts)

