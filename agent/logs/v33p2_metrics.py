"""V3.3 第二阶段：单轮仿真指标提取与台账记录（只读波形，不碰模型）。

用法：
    python agent/logs/v33p2_metrics.py <run_id> <label> [kp] [ki]

输出：
    results/baseline/v33p2_<label>.json   单轮完整指标
    results/baseline/v33p2_ledger.json    所有轮次台账（追加，不覆盖旧轮）

设计要点：
    开关纹波（20 kHz）与低频动态分离——先用 1 个开关周期(50us)的
    滑动平均做低通，再在低通序列上计算启动/进入带内/趋势/振荡指标；
    原始序列只用于时间加权均值/RMS 与纹波峰峰值。
"""
import json
import math
import os
import sys
from bisect import bisect_left

RUNS = r"D:\PLECS\PLECS_AGENT\results\runs"
OUT = r"D:\PLECS\PLECS_AGENT\results\baseline"
LEDGER = os.path.join(OUT, "v33p2_ledger.json")

V_REF = 60.0
BAND = 0.02
FSW = 20000.0
TP = 1.0 / FSW          # 50 us 开关周期
V_CH, I_CH = 1, 0       # channel 1 = V_HV, channel 0 = i_L


def interp(t, ts, ys):
    """在严格递增的 ts 上线性插值 ys（越界取端点）。"""
    if t <= ts[0]:
        return ys[0]
    if t >= ts[-1]:
        return ys[-1]
    j = bisect_left(ts, t)
    t0, t1 = ts[j - 1], ts[j]
    y0, y1 = ys[j - 1], ys[j]

    return y0 if t1 == t0 else y0 + (y1 - y0) * (t - t0) / (t1 - t0)


def cumulative_trapz(t, y):
    """梯形累积积分：F[i] = ∫_{t0}^{t_i} y dt。"""
    f = [0.0] * len(t)

    for i in range(1, len(t)):
        f[i] = f[i - 1] + (y[i] + y[i - 1]) * 0.5 * (t[i] - t[i - 1])

    return f


def window_mean(f, t, ta, tb):
    """用累积积分求 [ta, tb] 上的时间加权均值。"""
    ia = interp(ta, t, f)
    ib = interp(tb, t, f)

    return (ib - ia) / (tb - ta)


def period_series(t, y, f):
    """按开关周期分桶的时间加权均值序列（低通后），返回 (tc, yc)。"""
    tend = t[-1]
    k = 0
    tc, yc = [], []

    while (k + 1) * TP <= tend:
        ta, tb = k * TP, (k + 1) * TP
        tc.append(0.5 * (ta + tb))
        yc.append(window_mean(f, t, ta, tb))
        k += 1

    return tc, yc


def tw_mean_rms(t, y):
    dur = t[-1] - t[0]
    acc = acc2 = 0.0

    for i in range(1, len(t)):
        dt = t[i] - t[i - 1]
        acc += (y[i] + y[i - 1]) * 0.5 * dt
        acc2 += (y[i] ** 2 + y[i - 1] ** 2) * 0.5 * dt

    return acc / dur, math.sqrt(acc2 / dur)


def analyse(run):
    t = run["time"]
    i_l = run["values"][I_CH]
    v = run["values"][V_CH]
    tend = t[-1]

    fv = cumulative_trapz(t, v)
    fi = cumulative_trapz(t, i_l)
    tcv, vc = period_series(t, v, fv)      # 低通后的母线电压（50us 均值）
    tci, ic = period_series(t, i_l, fi)    # 低通后的电感电流

    lo, hi = V_REF * (1 - BAND), V_REF * (1 + BAND)

    # ---- 启动阶段（低通序列，前 200 ms）----
    st = [(a, b) for a, b in zip(tcv, vc) if a <= 0.2]
    startup_max_filt = max(b for _, b in st)
    startup_max_raw = max(b for a, b in zip(t, v) if a <= 0.2)

    full_max_filt = max(vc)

    # ---- 上升时间 10% -> 90%（低通）----
    t10 = next((a for a, b in zip(tcv, vc) if b >= 0.1 * V_REF), None)
    t90 = next((a for a, b in zip(tcv, vc) if b >= 0.9 * V_REF), None)

    # ---- 首次进入 / 最终稳定在 ±2% 带（低通）----
    first_in = next((a for a, b in zip(tcv, vc) if lo <= b <= hi), None)
    last_out = None
    for a, b in zip(tcv, vc):
        if not (lo <= b <= hi):
            last_out = a
    settle = 0.0 if last_out is None else last_out + TP

    # ---- 最后窗口指标 ----
    last100 = [(a, b) for a, b in zip(t, v) if a >= tend - 0.1]
    last2 = [(a, b) for a, b in zip(t, v) if a >= tend - 0.002]
    li100 = [(a, b) for a, b in zip(t, i_l) if a >= tend - 0.1]
    li2 = [(a, b) for a, b in zip(t, i_l) if a >= tend - 0.002]

    v100_mean, v100_rms = tw_mean_rms([p[0] for p in last100],
                                      [p[1] for p in last100])
    i100_mean, i100_rms = tw_mean_rms([p[0] for p in li100],
                                      [p[1] for p in li100])

    vc100_t = [a for a in tcv if a >= tend - 0.1]
    vc100 = [b for a, b in zip(tcv, vc) if a >= tend - 0.1]
    ic100 = [b for b in ic if True][-len(vc100):] if vc100 else []

    half = len(vc100) // 2
    v_1st = sum(vc100[:half]) / half
    v_2nd = sum(vc100[half:]) / (len(vc100) - half)

    # ---- 纹波（原始序列每周期 max-min，与 MCP analyze_waveform 同算法）----
    ripple = {}
    for name, sig in (("V_HV", v), ("i_L", i_l)):
        buckets = {}
        for a, b in zip(t, sig):
            if a >= tend - 0.1:
                buckets.setdefault(int(a / TP), []).append(b)
        rs = [max(x) - min(x) for x in buckets.values() if len(x) >= 2]
        ripple[name] = sum(rs) / len(rs) if rs else None

    return {
        "t_end_s": tend,
        "samples": len(t),
        "V_full_max_raw": max(v),
        "V_full_min_raw": min(v),
        "i_full_max_raw": max(i_l),
        "i_full_min_raw": min(i_l),
        "V_startup_max_filt_0_200ms": startup_max_filt,
        "V_startup_max_raw_0_200ms": startup_max_raw,
        "V_full_max_filt": full_max_filt,
        "V_overshoot_filt_v": full_max_filt - V_REF,
        "V_overshoot_filt_pct": (full_max_filt - V_REF) / V_REF * 100.0,
        "V_rise_t10_s": t10,
        "V_rise_t90_s": t90,
        "V_rise_time_s": (t90 - t10) if (t10 and t90) else None,
        "V_band_low_v": lo,
        "V_band_high_v": hi,
        "V_band_first_entry_filt_s": first_in,
        "V_band_settle_filt_s": settle,
        "V_last100ms_mean": v100_mean,
        "V_last100ms_rms": v100_rms,
        "V_last100ms_error_v": v100_mean - V_REF,
        "V_last100ms_error_pct": (v100_mean - V_REF) / V_REF * 100.0,
        "V_last100ms_trend_v_per_s": slope(vc100_t, vc100),
        "V_last100ms_drift_1st_minus_2nd_v": v_1st - v_2nd,
        "V_last100ms_filt_pp": max(vc100) - min(vc100),
        "V_last2ms_max": max(b for _, b in last2),
        "V_last2ms_min": min(b for _, b in last2),
        "V_last2ms_pp": max(b for _, b in last2) - min(b for _, b in last2),
        "V_ripple_20k_mean": ripple["V_HV"],
        "i_last100ms_mean": i100_mean,
        "i_last100ms_rms": i100_rms,
        "i_last100ms_filt_pp": (max(ic100) - min(ic100)) if ic100 else None,
        "i_last2ms_pp": max(b for _, b in li2) - min(b for _, b in li2),
        "i_ripple_20k_mean": ripple["i_L"],
        "i_full_filt_pp": (max(ic) - min(ic)) if ic else None,
    }


def slope(t, y):
    n = len(t)
    mt = sum(t) / n
    my = sum(y) / n
    num = sum((a - mt) * (b - my) for a, b in zip(t, y))
    den = sum((a - mt) ** 2 for a in t)

    return num / den if den > 0 else 0.0


ORDER = [
    ("启动最大电压(低通0-200ms)", "V_startup_max_filt_0_200ms", "V"),
    ("启动最大电压(原始0-200ms)", "V_startup_max_raw_0_200ms", "V"),
    ("全程最大电压(低通)", "V_full_max_filt", "V"),
    ("低频超调(低通)", "V_overshoot_filt_pct", "%"),
    ("上升时间 10-90%", "V_rise_time_s", "s"),
    ("首次进±2%带(低通)", "V_band_first_entry_filt_s", "s"),
    ("最终稳定±2%带(低通)", "V_band_settle_filt_s", "s"),
    ("末100ms 平均电压", "V_last100ms_mean", "V"),
    ("末100ms 稳态误差", "V_last100ms_error_v", "V"),
    ("末100ms RMS", "V_last100ms_rms", "V"),
    ("末100ms 趋势", "V_last100ms_trend_v_per_s", "V/s"),
    ("末100ms 低通峰峰", "V_last100ms_filt_pp", "V"),
    ("末2ms 峰峰", "V_last2ms_pp", "V"),
    ("20kHz 电压纹波", "V_ripple_20k_mean", "V"),
    ("末100ms 电流平均", "i_last100ms_mean", "A"),
    ("末100ms 电流低通峰峰", "i_last100ms_filt_pp", "A"),
    ("末2ms 电流峰峰", "i_last2ms_pp", "A"),
    ("20kHz 电流纹波", "i_ripple_20k_mean", "A"),
]


def main():
    run_id, label = sys.argv[1], sys.argv[2]
    kp = sys.argv[3] if len(sys.argv) > 3 else None
    ki = sys.argv[4] if len(sys.argv) > 4 else None

    with open(os.path.join(RUNS, run_id + ".json"), encoding="utf-8") as fh:
        run = json.load(fh)

    m = analyse(run)

    print("run_id = %s  label = %s  PI = %s / %s  点数 = %d  区间 = %.6f~%.6f s"
          % (run_id, label, kp, ki, m["samples"],
             run["time"][0], m["t_end_s"]))

    for title, key, unit in ORDER:
        val = m[key]
        txt = "None" if val is None else (
            "%.9f" % val if unit in ("s", "V/s") else "%.6f" % val)
        print("  %-26s %-16s %s" % (title, txt, unit))

    os.makedirs(OUT, exist_ok=True)

    with open(os.path.join(OUT, "v33p2_%s.json" % label),
              "w", encoding="utf-8") as fh:
        json.dump({"label": label, "run_id": run_id, "kp": kp, "ki": ki,
                   "metrics": m}, fh, ensure_ascii=False, indent=2)

    ledger = {"rounds": []}

    if os.path.exists(LEDGER):
        with open(LEDGER, encoding="utf-8") as fh:
            ledger = json.load(fh)

    ledger["rounds"] = [r for r in ledger["rounds"] if r["label"] != label]
    ledger["rounds"].append({"label": label, "run_id": run_id,
                             "kp": kp, "ki": ki, "metrics": m})

    with open(LEDGER, "w", encoding="utf-8") as fh:
        json.dump(ledger, fh, ensure_ascii=False, indent=2)

    print("单轮指标 ->", os.path.join(OUT, "v33p2_%s.json" % label))
    print("台账     ->", LEDGER, "（共 %d 轮）" % len(ledger["rounds"]))


if __name__ == "__main__":
    main()
