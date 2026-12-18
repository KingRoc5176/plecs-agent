"""PLECS Agent MCP Server 包。

`mcp_server.py` 仍然是可执行脚本（`python agent/mcp_launcher.py server/mcp_server.py`
或 `python server/mcp_server.py`），本文件只是让 setuptools 能把它作为包的一部分
打进 wheel，pip 安装后 `agent.mcp_launcher` 才能按路径找到它。
"""
