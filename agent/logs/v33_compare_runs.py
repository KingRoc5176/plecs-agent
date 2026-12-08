"""V3.3：基准记录(run A) 与回归记录(run B) 的可复现性对比（只读）。"""
import json

A = r"D:\PLECS\PLECS_AGENT\results\runs\run_20261105_180417_262da2.json"
B = r"D:\PLECS\PLECS_AGENT\results\runs\run_20261105_180605_bd72b0.json"

a = json.load(open(A, encoding="utf-8"))
b = json.load(open(B, encoding="utf-8"))

print("A 字段：", sorted(a.keys()))
print("B 字段：", sorted(b.keys()))
print("A stop_time_s =", a.get("stop_time_s"), " max_step_s =", a.get("max_step_s"))
print("B stop_time_s =", b.get("stop_time_s"), " max_step_s =", b.get("max_step_s"))
print("A 点数 %d / 通道 %d ；B 点数 %d / 通道 %d"
      % (len(a["time"]), len(a["values"]), len(b["time"]), len(b["values"])))
print("A 区间 %.6f~%.6f ；B 区间 %.6f~%.6f"
      % (a["time"][0], a["time"][-1], b["time"][0], b["time"][-1]))

same_t = a["time"] == b["time"]
same_v = all(x == y for ca, cb in zip(a["values"], b["values"])
             for x, y in zip(ca, cb))
print("时间轴完全一致：", same_t)
print("两个通道全部数据完全一致：", same_v)

if not same_v:
    for i, (ca, cb) in enumerate(zip(a["values"], b["values"])):
        d = max(abs(x - y) for x, y in zip(ca, cb))
        print("  通道 %d 最大绝对偏差：%.3e" % (i + 1, d))
