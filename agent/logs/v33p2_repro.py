"""V3.3 第二阶段：最优参数复现验证（两轮记录逐点对比，只读）。"""
import json
import sys

RUNS = r"D:\PLECS\PLECS_AGENT\results\runs"


def load(rid):
    with open(RUNS + "\\" + rid + ".json", encoding="utf-8") as fh:
        return json.load(fh)


a = load(sys.argv[1])
b = load(sys.argv[2])

print("A =", sys.argv[1], " stop_time_s =", a.get("stop_time_s"),
      " 点数 =", len(a["time"]), " 通道 =", len(a["values"]))
print("B =", sys.argv[2], " stop_time_s =", b.get("stop_time_s"),
      " 点数 =", len(b["time"]), " 通道 =", len(b["values"]))
print("A 区间 %.6f~%.6f ；B 区间 %.6f~%.6f"
      % (a["time"][0], a["time"][-1], b["time"][0], b["time"][-1]))
print("时间轴完全一致：", a["time"] == b["time"])
print("两个通道数据完全一致：",
      all(x == y for ca, cb in zip(a["values"], b["values"])
          for x, y in zip(ca, cb)))
for i, (ca, cb) in enumerate(zip(a["values"], b["values"])):
    if len(ca) == len(cb):
        print("  通道 %d 最大绝对偏差：%.3e" % (i + 1, max(
            abs(x - y) for x, y in zip(ca, cb))))
