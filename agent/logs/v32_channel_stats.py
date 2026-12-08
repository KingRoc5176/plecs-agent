"""V3.2：两通道全程统计 + 与历史基线逐点比对 + 原模型完整性复核（只读）。"""
import hashlib
import json
import os

NEW = r"D:\PLECS\PLECS_AGENT\results\runs\run_20261105_175231_3db709.json"
OLD = r"D:\PLECS\PLECS_AGENT\results\runs\run_20261105_172344_4c6766.json"
ORIG = r"D:\PLECS\projects\双向DCDC.plecs"
COPY = r"D:\PLECS\projects\双向DCDC_agent_v3_test.plecs"

data = json.load(open(NEW, encoding="utf-8"))
t = data["time"]
ch = data["values"]
print("模型        :", data.get("model_name"))
print("时间范围    : %.6f s ~ %.6f s" % (t[0], t[-1]))
print("采样点数    :", len(t))
print("通道数      :", len(ch))
print("每通道点数  :", [len(c) for c in ch])
print()


def twmean(x, t):
    """梯形积分时间加权平均"""
    s = 0.0
    for i in range(1, len(t)):
        s += (x[i] + x[i - 1]) * 0.5 * (t[i] - t[i - 1])
    return s / (t[-1] - t[0])


for i, c in enumerate(ch):
    print("通道 index=%d" % i)
    print("  最小值            : %.6f" % min(c))
    print("  最大值            : %.6f" % max(c))
    print("  全程算术平均      : %.6f" % (sum(c) / len(c)))
    print("  全程时间加权平均  : %.6f" % twmean(c, t))

print()
print("=== 与历史基线 run_20261105_172344_4c6766 的通道 0 逐点比对 ===")
old = json.load(open(OLD, encoding="utf-8"))
ot, oc = old["time"], old["values"]
print("基线通道数        :", len(oc), " 点数:", len(ot))
same_t = len(ot) == len(t) and all(a == b for a, b in zip(ot, t))
same_c = len(oc[0]) == len(ch[0]) and all(a == b for a, b in zip(oc[0], ch[0]))
print("时间轴完全一致    :", same_t)
print("新通道0 == 基线通道0 :", same_c)
if not same_c:
    d = max(abs(a - b) for a, b in zip(oc[0], ch[0]))
    print("  最大绝对偏差    :", d)

print()
print("=== 文件完整性 ===")
for p in (ORIG, COPY):
    b = open(p, "rb").read()
    st = os.stat(p)
    print("%-52s %d 字节  SHA256=%s" % (os.path.basename(p), len(b),
                                       hashlib.sha256(b).hexdigest().upper()))
    print("    LastWriteTime:", __import__("datetime").datetime.fromtimestamp(st.st_mtime))
