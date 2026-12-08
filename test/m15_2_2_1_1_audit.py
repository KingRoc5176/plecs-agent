"""
M15.2.2.1.1 稳态识别算法审计脚本（只读）

- 不修改 mcp_server.py，不修改 m15_2_2_1_steady_detect.py
- 复用该脚本的检测实现，重算每个索引的三级判据，输出 idx 70-140 完整表
- 补充 4 类边界算例
"""

import importlib.util
import math
import os
import sys

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.join(PROJECT, "test", "m15_2_2_1_steady_detect.py")

spec = importlib.util.spec_from_file_location("sd", BASE)
sd = importlib.util.module_from_spec(spec)
sys.modules["sd"] = sd
spec.loader.exec_module(sd)


def pct(value):
    return "  None" if value is None else "%6.2f%%" % (value * 100)


def trend_of(windows, index, span):
    """回看 span 个窗口的相对变化率（与算法内部公式完全一致）"""

    if index < span:
        return None

    base = windows[index - span]

    return (
        sd.relative_change(windows[index]["mean"], base["mean"],
                           max(base["pp"], 1e-12)),
        sd.relative_change(windows[index]["rms"], base["rms"], 1e-12),
        sd.relative_change(windows[index]["pp"], base["pp"], 1e-12),
    )


def flags_of(params, d3, t3, l3):

    step_ok = None
    if d3 is not None and all(x is not None for x in d3):
        step_ok = (
            d3[0] <= params["thr_mean"]
            and d3[1] <= params["thr_rms"]
            and d3[2] <= params["thr_pp"]
        )

    trend_ok = None
    if t3 is not None:
        trend_ok = (
            t3[0] <= params["thr_run_mean"]
            and t3[1] <= params["thr_run_rms"]
            and t3[2] <= params["thr_run_pp"]
        )

    long_ok = True
    if l3 is not None:
        long_ok = (
            l3[0] <= params["thr_run_mean"]
            and l3[1] <= params["thr_run_rms"]
            and l3[2] <= params["thr_run_pp"]
        )

    return step_ok, trend_ok, long_ok


def audit_real():
    sim = sd.m.latest_simulation
    t, v = sim["time"], sim["values"][0]

    result = sd.detect_steady_state(t, v)
    windows = result["windows"]
    params = result["params"]

    print("参数:")
    for key in ("f_sw", "cycles", "step_cycles", "confirm", "long_confirm",
                "thr_mean", "thr_rms", "thr_pp",
                "thr_run_mean", "thr_run_rms", "thr_run_pp"):
        print("   %-14s = %s" % (key, params[key]))

    print()
    print("窗口数量 =", len(windows))
    print("窗口 k: [t0, t1] = [k*%.6f, k*%.6f + %.6f] s" % (
        params["step_cycles"] / params["f_sw"],
        params["step_cycles"] / params["f_sw"],
        params["cycles"] / params["f_sw"]))
    print()

    dT = params["step_cycles"] / params["f_sw"]
    W = params["cycles"] / params["f_sw"]

    first_ok = next((i for i, w in enumerate(windows) if w["ok"]), None)
    first_run_confirm = next(
        (i for i, w in enumerate(windows) if w["run"] >= params["confirm"]), None)
    first_trend_ok = next(
        (i for i in range(len(windows))
         if flags_of(params, None, trend_of(windows, i, params["confirm"]), None)[1]),
        None)
    first_long_ok = next(
        (i for i in range(params["long_confirm"], len(windows))
         if flags_of(params, None, None, trend_of(windows, i, params["long_confirm"]))[2]),
        None)
    first_accepted = next(
        (i for i, w in enumerate(windows) if w.get("accepted")), None)

    print("关键索引")
    print("   首次相邻判据通过 ok=True     : idx = %s | t0 = %.6f s"
          % (first_ok, windows[first_ok]["t0"]))
    print("   首次 run >= confirm          : idx = %s | run = %d"
          % (first_run_confirm, windows[first_run_confirm]["run"]))
    print("   首次 trend_ok 成立           : idx = %s" % first_trend_ok)
    print("   首次 long_ok  成立           : idx = %s" % first_long_ok)
    print("   首次 accepted（综合通过）    : idx = %s" % first_accepted)
    print()

    if first_accepted is not None:
        acc = first_accepted
        first = acc - params["confirm"]
        print("时间定义")
        print("   candidate_start (windows[%d].t0) = %.6f s" % (acc, windows[acc]["t0"]))
        print("   steady_start    (windows[%d].t0) = %.6f s" % (first, windows[first]["t0"]))
        print("   detected_at     (windows[%d].t1) = %.6f s" % (acc, windows[acc]["t1"]))
        print("   detected_at - steady_start    = %.6f s  = W(%.6f) + confirm*dT(%.6f)"
              % (windows[acc]["t1"] - windows[first]["t0"], W, params["confirm"] * dT))
        print("   detected_at - candidate_start = %.6f s  = W(%.6f)"
              % (windows[acc]["t1"] - windows[acc]["t0"], W))

    print()
    return result


def print_table(result):

    windows = result["windows"]
    params = result["params"]

    print()
    print("逐窗口判据表 idx 70-140（T=5窗趋势, L=20窗趋势；百分比为相对变化率）")
    print("idx t0[ms] t1[ms]    mean     rms      pp   |dmean  drms   dpp |Tdmn  Tdrms  Tdpp |Ldmn  Ldrms  Ldpp |stp Trd Lng All run acc")
    print("-" * 156)

    for index in range(70, 141):

        window = windows[index]

        d3 = (window["d_mean"], window["d_rms"], window["d_pp"])
        t3 = trend_of(windows, index, params["confirm"])
        l3 = trend_of(windows, index, params["long_confirm"])

        step_ok, trend_ok, long_ok = flags_of(params, d3, t3, l3)
        all_ok = bool(step_ok) and (trend_ok is not False) and long_ok

        print(
            "%3d %7.3f %6.3f %8.3f %7.3f %7.3f |%s %s %s |%s %s %s |%s %s %s | %s   %s   %s   %s %3d %s"
            % (
                index, window["t0"] * 1e3, window["t1"] * 1e3,
                window["mean"], window["rms"], window["pp"],
                pct(d3[0]), pct(d3[1]), pct(d3[2]),
                pct(t3[0] if t3 else None)[:6], pct(t3[1] if t3 else None)[:6],
                pct(t3[2] if t3 else None)[:6],
                pct(l3[0] if l3 else None)[:6], pct(l3[1] if l3 else None)[:6],
                pct(l3[2] if l3 else None)[:6],
                "Y" if step_ok else ".",
                "N" if trend_ok is None else ("Y" if trend_ok else "."),
                "Y" if long_ok else ".",
                "Y" if all_ok else ".",
                window["run"],
                "ACC" if window.get("accepted") else "",
            )
        )

    print("-" * 156)

    mismatches = []

    for index, window in enumerate(windows):

        if "run_deltas" in window:
            recomputed = trend_of(windows, index, params["confirm"])
            if any(abs(a - b) > 1e-12 for a, b in zip(window["run_deltas"], recomputed)):
                mismatches.append(("run_deltas", index))

        if "long_deltas" in window:
            recomputed = trend_of(windows, index, params["long_confirm"])
            if any(abs(a - b) > 1e-12 for a, b in zip(window["long_deltas"], recomputed)):
                mismatches.append(("long_deltas", index))

    print("审计重算 vs 算法内部记录:", "完全一致" if not mismatches else mismatches)


def run_extended_tests():

    print()
    print("=" * 100)
    print("扩展边界算例（I–L）")
    print("=" * 100)

    def show(name, time_data, values):
        result = sd.detect_steady_state(time_data, values)
        print("%-44s ok=%-6s start=%-9s confirm_at=%-9s"
              % (name, result["ok"],
                 "None" if result["steady_start"] is None else "%.6f" % result["steady_start"],
                 "None" if result["detected_at"] is None else "%.6f" % result["detected_at"]))
        return result

    # I 前半稳定 + 后半突变
    t, v = sd.build_series(dc_fn=lambda x: -3.0 if x < 0.005 else 12.0)
    result = show("I 前半稳定(t<5ms)+后半阶跃(+15A)", t, v)
    after = [w for w in result["windows"] if w["t0"] >= 0.0052]
    print("       阶跃后窗口数=%d, ok 数=%d, 最大 run=%d"
          % (len(after), sum(1 for w in after if w["ok"]), max(w["run"] for w in after)))
    print("       -> 算法只返回 start=0（前半段），**无稳态结束/分段信息**")

    # J 稳态后负载变化
    t, v = sd.build_series(dc_fn=lambda x: -3.0 if x < 0.004 else -8.0)
    result = show("J 稳态后负载阶跃(-3A -> -8A @4ms)", t, v)
    print("       -> 同样只返回最初 start，无法给出\"原稳态结束于约 4 ms\"与\"新稳态起点\"")

    # K 极缓慢漂移：盲区探测
    for rate, label in ((40.0, "K1 极缓慢漂移 40 A/s (0.04 A/ms)"),
                        (100.0, "K2 漂移 100 A/s (0.10 A/ms)")):
        t, v = sd.build_series(dc_fn=lambda x, r=rate: -3.0 + r * x)
        show(label, t, v)

    # L 窗口内低频振荡（周期整除窗口长度 -> 指标被平均掉）
    for f_osc, label in ((2000.0, "L1 叠加 2 kHz 5A 振荡 (周期=窗口0.5ms)"),
                         (3000.0, "L2 叠加 3 kHz 5A 振荡 (周期≠窗口)")):
        t, v = sd.build_series(dc_fn=lambda x, f=f_osc: -3.0 + 5.0 * math.sin(2 * math.pi * f * x))
        show(label, t, v)


if __name__ == "__main__":
    real = audit_real()
    print_table(real)
    run_extended_tests()
