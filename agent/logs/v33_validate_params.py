"""V3.3：simulate_model 的 stop_time_s 校验分支（不触发任何仿真）。"""
import sys

sys.path.insert(0, r"D:\PLECS\PLECS_AGENT\server")

import mcp_server

cases = [
    ("stop_time_s=0", dict(model_name="unused", stop_time_s=0)),
    ("stop_time_s=-1", dict(model_name="unused", stop_time_s=-1)),
    ("stop_time_s='abc'", dict(model_name="unused", stop_time_s="abc")),
    ("stop_time_s=inf", dict(model_name="unused", stop_time_s=float("inf"))),
    ("max_step_s=0", dict(model_name="unused", max_step_s=0)),
    ("max_step_s='x'", dict(model_name="unused", max_step_s="x")),
]

for label, kwargs in cases:
    out = mcp_server.simulate_model(**kwargs)
    flag = "OK" if out.startswith(("stop_time_s 参数无效", "max_step_s 参数无效")) else "意外"
    print(f"[{flag}] {label:20s} -> {out}")

print("latest_simulation 是否仍为基准记录：",
      (mcp_server.latest_simulation or {}).get("source_run_id"))
