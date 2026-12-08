"""V3.5：多 run 统一口径指标对比（ch0=iL、ch1=VHV、ch2=Vm1 低压侧）。

指标算法与 v33p2_metrics.analyse() 完全一致（20 kHz 纹波分离用 50 us 周期平均），
保证与 V3.3/V3.4 历史数据可比。ch2 若不存在则跳过，不做强行比较。

用法：python agent/logs/v35_compare.py
输出：控制台表格 + results/baseline/v35_compare.json
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from v33p2_metrics import analyse, tw_mean_rms  # noqa: E402

RUNS = r"D:\PLECS\PLECS_AGENT\results\runs"
OUT = r"D:\PLECS\PLECS_AGENT\results\baseline"
SAVE = os.path.join(OUT, "v35_compare.json")

CASES = [
    ("V3.3-base", "run_20261105_180417_262da2",
     "电压环 0.29516/41.86666 + 电流环 0.046053/41.8663"),
    ("V3.3-best", "run_20261105_181535_25e654",
     "电压环 0.36895/62.79999 + 电流环 0.046053/41.8663"),
    ("V3.4-base", "run_20261105_182546_620f00",
     "电压环 0.36895/62.79999 + 电流环 0.046053/41.8663"),
    ("V3.4-best", "run_20261105_182631_c1d9f8",
     "电压环 0.36895/62.79999 + 电流环 0.0552636/41.8663"),
    ("V3.4-repro", "run_20261105_182807_03fad9",
     "同上（复现）"),
    ("V3.5-joint", "run_20261105_183914_ce53e1",
     "重载后写入：电压环 0.36895/62.79999 + 电流环 0.0552636/41.8663"),
    ("V3.5-repro", "run_20261105_183943_bd5166",
     "同上（不修改参数二次运行）"),
]


def startup_abs_max(run, window=0.2):
    best = 0.0

    for a, b in zip(run["time"], run["values"][0]):
        if a > window:
            break
        best = max(best, abs(b))

    return best


def ch_stats(run, ch):
    """对任意通道求末 100 ms 时间加权均值/RMS、末 2 ms 峰峰、0-0.2 s 极值。"""
    t = run["time"]
    y = run["values"][ch]
    tend = t[-1]

    w = [(a, b) for a, b in zip(t, y) if a >= tend - 0.1]
    mean, rms = tw_mean_rms([p[0] for p in w], [p[1] for p in w])
    w2 = [b for a, b in zip(t, y) if a >= tend - 0.002]
    st = [b for a, b in zip(t, y) if a <= 0.2]

    return {
        "mean_100ms": mean,
        "rms_100ms": rms,
        "pp_2ms": max(w2) - min(w2),
        "startup_max": max(st),
        "startup_min": min(st),
        "full_max": max(y),
        "full_min": min(y),
    }


def main():
    rows = []

    for name, run_id, desc in CASES:
        path = os.path.join(RUNS, run_id + ".json")

        if not os.path.exists(path):
            print("缺失 run：%s (%s)" % (run_id, name))
            continue

        with open(path, encoding="utf-8") as fh:
            run = json.load(fh)

        m = analyse(run)
        row = {
            "case": name,
            "run_id": run_id,
            "desc": desc,
            "channels": len(run["values"]),
            "i_startup_absmax": startup_abs_max(run),
            "i_mean_100ms": m["i_last100ms_mean"],
            "i_rms_100ms": m["i_last100ms_rms"],
            "i_pp_2ms": m["i_last2ms_pp"],
            "i_ripple_20k": m["i_ripple_20k_mean"],
            "v_settle_ms": (None if m["V_band_settle_filt_s"] is None
                            else m["V_band_settle_filt_s"] * 1e3),
            "v_first_entry_ms": (None if m["V_band_first_entry_filt_s"] is None
                                 else m["V_band_first_entry_filt_s"] * 1e3),
            "v_rise_ms": (None if m["V_rise_time_s"] is None
                          else m["V_rise_time_s"] * 1e3),
            "v_overshoot_lp_pct": m["V_overshoot_filt_pct"],
            "v_max_lp": m["V_full_max_filt"],
            "v_mean_100ms": m["V_last100ms_mean"],
            "v_ss_err_mv": m["V_last100ms_error_v"] * 1e3,
            "v_pp_100ms_lp": m["V_last100ms_filt_pp"],
            "v_pp_2ms": m["V_last2ms_pp"],
            "v_ripple_20k": m["V_ripple_20k_mean"],
            "ch2": (ch_stats(run, 2) if len(run["values"]) >= 3 else None),
        }
        rows.append(row)

    hdr = ("%-11s %-27s %8s %8s %8s %8s %8s %8s %8s %8s %8s" %
           ("case", "run_id", "i峰(A)", "进带ms", "上升ms", "超调%",
            "V均V", "err mV", "i均A", "i纹波A", "V纹波V"))
    print(hdr)
    print("-" * len(hdr))

    for r in rows:
        print("%-11s %-27s %8.3f %8.3f %8.3f %8.4f %8.4f %8.4f %8.4f %8.4f %8.4f"
              % (r["case"], r["run_id"], r["i_startup_absmax"],
                 r["v_settle_ms"], r["v_rise_ms"], r["v_overshoot_lp_pct"],
                 r["v_mean_100ms"], r["v_ss_err_mv"], r["i_mean_100ms"],
                 r["i_ripple_20k"], r["v_ripple_20k"]))

    print("\nch2（Vm1 低压侧）仅对 3 通道 run：")
    for r in rows:
        if r["ch2"] is None:
            print("  %-11s 仅 %d 通道，跳过" % (r["case"], r["channels"]))
        else:
            c = r["ch2"]
            print("  %-11s 均 %8.4f V  RMS %8.4f V  末2ms峰峰 %7.4f V  "
                  "启动 %7.4f~%7.4f V" %
                  (r["case"], c["mean_100ms"], c["rms_100ms"], c["pp_2ms"],
                   c["startup_min"], c["startup_max"]))

    os.makedirs(OUT, exist_ok=True)

    with open(SAVE, "w", encoding="utf-8") as fh:
        json.dump({"cases": rows}, fh, ensure_ascii=False, indent=2)

    print("\n对比数据 ->", SAVE)


if __name__ == "__main__":
    main()
