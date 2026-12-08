"""V3.3：语法检查 + 新签名校验（不启动 MCP 传输层，不执行仿真）。"""
import inspect
import py_compile
import sys

sys.path.insert(0, r"D:\PLECS\PLECS_AGENT\server")

TARGET = r"D:\PLECS\PLECS_AGENT\server\mcp_server.py"

py_compile.compile(TARGET, doraise=True)
print("[1] 语法检查通过:", TARGET)

import mcp_server  # noqa: E402

for name in ("simulate_model", "analyze_waveform", "set_component_parameters",
             "get_component", "plot_waveform", "list_simulation_runs",
             "load_simulation_run"):
    func = getattr(mcp_server, name, None)
    print(f"[2] {name}: {inspect.signature(func) if callable(func) else '不可调用'}")

doc = (mcp_server.simulate_model.__doc__ or "").strip()
print("[3] simulate_model 文档首段:", doc.splitlines()[0])

# 参数校验分支（不触发仿真）：非法值应立即返回错误文本
print("[4] stop_time_s=0 →", mcp_server.simulate_model.__wrapped__(
    "unused", None, 0) if hasattr(mcp_server.simulate_model, "__wrapped__") else "无 __wrapped__")
