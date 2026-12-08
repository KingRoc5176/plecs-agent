"""V3.3 补充分析（只读文件，不改模型/不改仿真记录）：
1) 当前副本 vs 原始模型的文本差异（核对副本是否被外部改动）；
2) V_HV 的启动段/稳态段补充事实；
3) 把结果并入 results/baseline/v33_baseline_1s.json 的 integrity / supplementary 两段。
"""
import hashlib
import json
import os
from datetime import datetime

ORIG = r"D:\PLECS\projects\双向DCDC.plecs"
COPY = r"D:\PLECS\projects\双向DCDC_agent_v3_test.plecs"
BASE = r"D:\PLECS\PLECS_AGENT\results\baseline\v33_baseline_1s.json"


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest().upper()


base = json.load(open(BASE, encoding="utf-8"))
run = json.load(open(base["data_archive"], encoding="utf-8"))
t = run["time"]
v = run["values"][1]

print("=== 1) 文件信息 ===")
for path in (ORIG, COPY):
    st = os.stat(path)
    print("%-46s %7d 字节  mtime=%s  SHA256=%s"
          % (os.path.basename(path), st.st_size,
             datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
             sha(path)))

orig_lines = open(ORIG, encoding="utf-8", errors="replace").read().splitlines()
copy_lines = open(COPY, encoding="utf-8", errors="replace").read().splitlines()

print("原始行数 %d，副本行数 %d" % (len(orig_lines), len(copy_lines)))

import difflib

diff = [l for l in difflib.unified_diff(orig_lines, copy_lines,
                                        "orig", "copy", lineterm="", n=0)
        if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]
print("差异行数：", len(diff))
for line in diff:
    print("   ", line[:160])

print()
print("=== 2) V_HV 补充事实 ===")
i_max = max(range(len(v)), key=lambda i: v[i])
first50 = [(ti, vi) for ti, vi in zip(t, v) if ti <= 0.05]
last = [(ti, vi) for ti, vi in zip(t, v) if ti >= 0.9]

sup = {
    "v_max_time_s": t[i_max],
    "v_max_v": v[i_max],
    "v_max_within_first_50ms_v": max(x[1] for x in first50),
    "v_max_within_first_50ms_pct": (max(x[1] for x in first50) - 60.0) / 60.0 * 100.0,
    "last100ms_share_above_61p2_pct":
        sum(1 for x in last if x[1] > 61.2) / len(last) * 100.0,
    "last100ms_share_below_58p8_pct":
        sum(1 for x in last if x[1] < 58.8) / len(last) * 100.0,
}

for lo, hi in ((0.0, 0.05), (0.05, 0.1), (0.2, 0.3), (0.5, 0.6), (0.9, 1.0)):
    seg = [x[1] for x in zip(t, v) if lo <= x[0] < hi]
    if seg:
        sup["mean_%g_%gs" % (lo, hi)] = sum(seg) / len(seg)
        print("  [%4.2f, %4.2f) s  平均 %.4f V  min %.4f  max %.4f"
              % (lo, hi, sum(seg) / len(seg), min(seg), max(seg)))

print("  全局最大值 %.4f V 出现在 t=%.6f s" % (v[i_max], t[i_max]))
print("  前 50 ms 内最大值 %.4f V（%.2f%%）"
      % (sup["v_max_within_first_50ms_v"],
         sup["v_max_within_first_50ms_pct"]))
print("  最后 100 ms 中高于 61.2 V 的采样占比 %.2f%%"
      % sup["last100ms_share_above_61p2_pct"])
print("  最后 100 ms 中低于 58.8 V 的采样占比 %.2f%%"
      % sup["last100ms_share_below_58p8_pct"])

base["integrity"] = {
    "orig_file": ORIG,
    "orig_sha256": sha(ORIG),
    "orig_mtime": datetime.fromtimestamp(
        os.stat(ORIG).st_mtime).isoformat(timespec="seconds"),
    "copy_file": COPY,
    "copy_sha256_now": sha(COPY),
    "copy_mtime_now": datetime.fromtimestamp(
        os.stat(COPY).st_mtime).isoformat(timespec="seconds"),
    "copy_sha256_when_created_v32": "350B015B6A2F0DFD59E1B0EA9182BB71B0A1A6B2"
                                    "0E4E62C9BAF0E0B53EC5E26D",
    "copy_changed_externally": True,
    "copy_diff_vs_orig_lines": diff,
    "copy_diff_line_count": len(diff),
    "note": "副本在本阶段开始前已在 PLECS GUI 中被外部修改（TimeSpan 0.1->1）。"
            "本次 1 s 仿真不依赖该改动，stop_time_s 通过 SolverOpts.TimeSpan 显式覆盖。",
    "checks_after_baseline": base.get("checks"),
}

base["supplementary"] = sup
base["supplemented_at"] = datetime.now().isoformat(timespec="seconds")

with open(BASE, "w", encoding="utf-8") as fh:
    json.dump(base, fh, ensure_ascii=False, indent=2)

print()
print("已更新：", BASE)
