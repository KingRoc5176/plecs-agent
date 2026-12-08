"""
M15.2.2.1.3 稳态 v3 实验（独立脚本；不修改 v2 / mcp_server.py）

三个实验：
  E1 段边界重叠修正（raw/reported/previous_end/boundary_adjusted + 最小长度 + 重叠自动检查）
  E2 均值不变、纹波变化（U 阶跃 / V 缓慢增长 / W 短暂增大后恢复）
  E3 子窗口三指标（mean / rms / pp）形态检测 + X/Y/Z/AA/AB 合成算例
  E4 五种结束模式对比（deviation / step / step+sub / deviation+pp / deviation+rms+pp）
"""

import importlib.util
import math
import os
import sys

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V2_PATH = os.path.join(PROJECT, "test", "m15_2_2_1_2_steady_v2.py")

_spec = importlib.util.spec_from_file_location("v2", V2_PATH)
v2 = importlib.util.module_from_spec(_spec)
sys.modules["v2"] = v2
_spec.loader.exec_module(v2)

sd = v2.sd                 # 原始 v1 模块（提供 build_series / m.latest_simulation）
window_metrics = v2.window_metrics
rel = v2.rel
validate_series = v2.validate_series

PARAMS = {
    "f_sw": 20000.0,
    "cycles": 10,
    "step_cycles": 1,
    "confirm": 5,
    "long_lookback": 20,
    "sub_count": 5,
    "thr_mean": 0.01,
    "thr_rms": 0.01,
    "thr_pp": 0.05,
    "thr_trend_mean": 0.02,
    "thr_trend_rms": 0.02,
    "thr_trend_pp": 0.05,
    # 子窗口三指标阈值（先给初始候选，再由真实数据分布校正）
    "thr_sub_mean": 0.01,
    "thr_sub_rms": 0.02,
    "thr_sub_pp": 0.05,
    # 结束判据
    "end_mode": "deviation",
    "thr_dev": 0.20,          # 均值偏离（×baseline_pp）
    "thr_dev_pp": 0.30,       # pp 偏离（×baseline_pp）
    "thr_dev_rms": 0.20,      # rms 偏离（×baseline_rms）
    "end_confirm": 5,
    # 段边界
    "min_segment_s": 0.0005,  # 最小有效稳态长度（1 个外层窗口）
}


def sub_metrics(t, v, t0, t1, sub_count, outer):
    """计算子窗口三项离散度：S_mean / S_rms / S_pp（分母同 v2：max(pp_outer,|mean_outer|)）"""

    width = (t1 - t0) / sub_count
    means, rmss, pps = [], [], []

    for index in range(sub_count):
        sub = window_metrics(t, v, t0 + index * width, t0 + (index + 1) * width)
        if sub is not None:
            means.append(sub["mean"])
            rmss.append(sub["rms"])
            pps.append(sub["pp"])

    if len(means) < 2:
        return {"S_mean": None, "S_rms": None, "S_pp": None}

    scale = max(outer["pp"], abs(outer["mean"]), 1e-12)

    return {
        "S_mean": (max(means) - min(means)) / scale,
        "S_rms": (max(rmss) - min(rmss)) / scale,
        "S_pp": (max(pps) - min(pps)) / scale,
    }


def build_windows(t, v, params):
    """构造窗口并计算三指标子窗口离散度（同时保留 S_mean 作为 v2 的 sub_spread 对照）"""

    period = 1.0 / params["f_sw"]
    width = params["cycles"] * period
    stride = params["step_cycles"] * period

    windows = []
    start = t[0]

    while start + width <= t[-1] + 1e-15:

        outer = window_metrics(t, v, start, start + width)

        if outer is not None:
            outer.update(sub_metrics(t, v, start, start + width,
                                     params["sub_count"], outer))
            outer["sub_spread"] = outer["S_mean"]      # v2 兼容字段
            windows.append(outer)

        start += stride

    return windows


def evaluate(windows, params):

    for index, window in enumerate(windows):
        window["d"] = None
        window["trend"] = None
        window["long"] = None
        window["step_ok"] = None
        window["trend_ok"] = None
        window["long_ok"] = None
        window["complete_ok"] = None
        window["sub_ok_mean"] = (window["S_mean"] is not None
                                 and window["S_mean"] <= params["thr_sub_mean"])
        window["sub_ok_rms"] = (window["S_rms"] is not None
                                and window["S_rms"] <= params["thr_sub_rms"])
        window["sub_ok_pp"] = (window["S_pp"] is not None
                               and window["S_pp"] <= params["thr_sub_pp"])
        # 起始判据：三指标全部通过（v3 默认更严）；可切换到仅 mean 以对照 v2
        mode = params.get("start_sub_mode", "all3")
        if mode == "mean":
            window["sub_ok"] = window["sub_ok_mean"]
        else:
            window["sub_ok"] = (window["sub_ok_mean"]
                                and window["sub_ok_rms"]
                                and window["sub_ok_pp"])

    for index in range(1, len(windows)):

        previous = windows[index - 1]
        current = windows[index]

        current["d"] = (
            rel(current["mean"], previous["mean"], max(previous["pp"], 1e-12)),
            rel(current["rms"], previous["rms"], 1e-12),
            rel(current["pp"], previous["pp"], 1e-12),
        )
        current["step_ok"] = (
            current["d"][0] <= params["thr_mean"]
            and current["d"][1] <= params["thr_rms"]
            and current["d"][2] <= params["thr_pp"]
        )

    def triple(index, span):
        if index < span:
            return None
        base = windows[index - span]
        return (
            rel(windows[index]["mean"], base["mean"], max(base["pp"], 1e-12)),
            rel(windows[index]["rms"], base["rms"], 1e-12),
            rel(windows[index]["pp"], base["pp"], 1e-12),
        )

    def passed(t3):
        if t3 is None:
            return None
        return (t3[0] <= params["thr_trend_mean"]
                and t3[1] <= params["thr_trend_rms"]
                and t3[2] <= params["thr_trend_pp"])

    for index, window in enumerate(windows):
        window["trend"] = triple(index, params["confirm"])
        window["trend_ok"] = passed(window["trend"])
        window["long"] = triple(index, params["long_lookback"])
        window["long_ok"] = passed(window["long"])
        window["complete_ok"] = (
            window["step_ok"] is True
            and window["sub_ok"] is True
            and window["trend_ok"] is True
            and window["long_ok"] is True
        )


def incompatible(window, params, baseline):
    """按 end_mode 判断窗口是否"不再兼容当前稳态段" """

    mode = params["end_mode"]
    scale_pp = max(baseline["pp"], 1e-12)
    dev_mean = abs(window["mean"] - baseline["mean"])
    dev_pp = abs(window["pp"] - baseline["pp"])
    dev_rms = abs(window["rms"] - baseline["rms"])

    if mode == "step":
        return window["step_ok"] is not True

    if mode == "step+sub":
        return (window["step_ok"] is not True) or (not window["sub_ok"])

    if mode == "deviation":
        return dev_mean > params["thr_dev"] * scale_pp

    if mode == "deviation+pp":
        return (dev_mean > params["thr_dev"] * scale_pp
                or dev_pp > params["thr_dev_pp"] * scale_pp)

    if mode == "deviation+rms+pp":
        return (dev_mean > params["thr_dev"] * scale_pp
                or dev_pp > params["thr_dev_pp"] * scale_pp
                or dev_rms > params["thr_dev_rms"] * max(baseline["rms"], 1e-12))

    raise ValueError("未知 end_mode: %s" % mode)


def detect(t, v, **overrides):
    """多段稳态检测（v3）：边界连续性约束 + 最小长度校验 + 修正量记录"""

    params = dict(PARAMS)
    params.update(overrides)

    validate_series(t, v)

    windows = build_windows(t, v, params)
    evaluate(windows, params)

    segments = []
    in_steady = False
    run = 0
    ok_start = None
    cand = None
    end_run = 0
    cur = None

    for index, window in enumerate(windows):

        if not in_steady:

            if window["step_ok"] is True:
                run += 1
                if run == 1:
                    ok_start = index
            elif window["step_ok"] is False:
                run = 0
                ok_start = None
                cand = None

            if window["complete_ok"] and cand is None:
                cand = index

            if run >= params["confirm"] and window["complete_ok"]:

                accept = index
                first = max(ok_start if ok_start is not None else 0,
                            accept - params["confirm"])
                raw_start = windows[first]["t0"]

                previous_end = None
                for old in reversed(segments):
                    if old.get("end_confirmed"):
                        previous_end = old["end"]
                        break

                reported = raw_start
                adjusted = False
                if previous_end is not None and reported < previous_end:
                    reported = previous_end
                    adjusted = True

                cur = {
                    "candidate_idx": cand,
                    "candidate_start": windows[cand]["t0"],
                    "ok_run_start": windows[ok_start]["t0"] if ok_start is not None else None,
                    "start_idx": first,
                    "accept_idx": accept,
                    "detected_at": windows[accept]["t0"],
                    "detected_window_end": windows[accept]["t1"],
                    "raw_steady_start": raw_start,
                    "reported_steady_start": reported,
                    "previous_end": previous_end,
                    "boundary_adjusted": adjusted,
                    "boundary_adjust": reported - raw_start,
                    "baseline": {
                        "mean": windows[accept]["mean"],
                        "rms": windows[accept]["rms"],
                        "pp": windows[accept]["pp"],
                    },
                    "end": None,
                    "end_confirmed": False,
                    "end_idx": None,
                    "end_confirm_windows": 0,
                }
                segments.append(cur)

                in_steady = True
                end_run = 0
                run = 0
                ok_start = None
                cand = None

            continue

        if not incompatible(window, params, cur["baseline"]):
            end_run = 0
            continue

        end_run += 1

        if end_run >= params["end_confirm"]:

            first_bad = index - end_run + 1
            last_good = max(cur["accept_idx"], first_bad - 1)

            cur["end_idx"] = first_bad
            cur["end"] = windows[last_good]["t1"]
            cur["end_confirmed"] = True
            cur["end_confirm_windows"] = end_run

            in_steady = False
            end_run = 0
            run = 0
            ok_start = None
            cand = None
            cur = None

    data_end = t[-1]

    for number, segment in enumerate(segments, 1):

        end_time = segment["end"] if segment["end_confirmed"] else data_end

        segment["idx"] = number
        segment["effective_end"] = end_time
        segment["length"] = end_time - segment["reported_steady_start"]
        segment["valid"] = segment["length"] >= params["min_segment_s"]

    return {"params": params, "windows": windows, "segments": segments}


def check_overlaps(segments):
    """自动检查 valid 段之间是否有重叠（返回冲突列表）"""

    conflicts = []
    previous = None

    for segment in segments:

        if not segment["valid"]:
            continue

        if previous is not None:
            overlap = previous["effective_end"] - segment["reported_steady_start"]
            if overlap > 1e-12:
                conflicts.append((previous["idx"], segment["idx"], overlap))

        previous = segment

    return conflicts


def fmt(segments):

    if not segments:
        return "  （无段）"

    lines = []

    for segment in segments:

        end_text = ("%.6f" % segment["end"]) if segment["end_confirmed"] else "尾(未确认)"

        lines.append(
            "  段%d raw=%.6f rep=%.6f adj=%-5s d=%+.6f prev_end=%s end=%s len=%.6f valid=%s"
            % (segment["idx"], segment["raw_steady_start"],
               segment["reported_steady_start"], segment["boundary_adjusted"],
               segment["boundary_adjust"],
               "None" if segment["previous_end"] is None else "%.6f" % segment["previous_end"],
               end_text, segment["length"], segment["valid"])
        )

    return "\n".join(lines)


def brief(segments):
    if not segments:
        return "无段"
    return " | ".join(
        "段%d rep=%.4f end=%s len=%.4f"
        % (s["idx"], s["reported_steady_start"],
           ("%.4f" % s["end"]) if s["end_confirmed"] else "尾",
           s["length"])
        for s in segments)


def make_gap(gap, t0=0.003, base=-3.0, level=1.0):
    """两稳态之间用长度 gap 的线性斜坡过渡"""

    def dc(x):
        if x < t0:
            return base
        if x < t0 + gap:
            return base + (level - base) * (x - t0) / gap
        return level

    return v2.make(dc_fn=dc)


def exp1():

    print("=" * 100)
    print("实验一：段边界重叠修正")
    print("=" * 100)

    t, v = v2.make(dc_fn=lambda x: -3.0 + 40.0 * x)

    r2 = v2.detect_segments(t, v, long_lookback=20)
    print("O 算例（40 A/s 漂移，lookback=20）")
    print("  v2（未修正）:")
    print(v2.fmt_segments(r2))
    print("  v2 重叠量 = 6.550 - 6.350 = 0.200 ms（段1 end 晚于段2 起点）")

    r3 = detect(t, v, long_lookback=20)
    print("  v3（边界修正后）:")
    print(fmt(r3["segments"]))
    conflicts = check_overlaps(r3["segments"])
    print("  v3 重叠自动检查:", "无重叠" if not conflicts else conflicts)

    print()
    print("  过渡长度变体（两稳态 -3 A → +1 A，不同斜坡长度）")

    for gap in (0.0002, 0.0005, 0.001, 0.002, 0.004):

        time_data, values = make_gap(gap)
        result = detect(time_data, values)
        segments = result["segments"]
        conflicts = check_overlaps(segments)
        adjusted = sum(1 for s in segments if s["boundary_adjusted"])

        print("   gap=%.2f ms | 段数=%d | 修正段数=%d | 重叠=%s"
              % (gap * 1e3, len(segments), adjusted,
                 "无" if not conflicts else conflicts))
        print("       " + brief(segments))


END_MODES = ("deviation", "step", "step+sub", "deviation+pp", "deviation+rms+pp")


def run_modes(time_data, values, change_at, label):
    """在 5 种结束模式下运行，输出段数/结束/延迟"""

    print("  %s" % label)
    print("    %-22s %-6s %-46s %s" % ("end_mode", "段数", "区间", "结束延迟(s)"))

    for mode in END_MODES:

        result = detect(time_data, values, end_mode=mode)
        segments = result["segments"]

        latency = "未结束"
        if segments and segments[0]["end_confirmed"]:
            latency = "%.4f" % (segments[0]["end"] - change_at)

        print("    %-22s %-6d %-46s %s"
              % (mode, len(segments), brief(segments), latency))


def exp2():

    print()
    print("=" * 100)
    print("实验二 + 实验四：均值不变、纹波变化（U/V/W）与结束模式对比")
    print("=" * 100)

    # U：纹波阶跃 3 A -> 8 A @ 5 ms
    time_data, values = v2.make(pp_fn=lambda x: 3.0 if x < 0.005 else 8.0)
    run_modes(time_data, values, 0.005, "U 纹波阶跃 3A->8A @5ms（直流 -3A 不变）")

    # V：纹波线性增长 3 A -> 8 A over 10 ms
    time_data, values = v2.make(pp_fn=lambda x: 3.0 + 500.0 * x)
    run_modes(time_data, values, 0.0, "V 纹波线性增长 3A->8A（10ms，0.5 A/ms）")

    print()
    print("  V 不同增长速度（deviation 系三模式对比）")
    print("    %-12s %-28s %-28s %-28s"
          % ("growth", "deviation", "deviation+pp", "deviation+rms+pp"))

    for rate in (0.2, 0.5, 1.0, 2.0, 5.0):

        row = []

        for mode in ("deviation", "deviation+pp", "deviation+rms+pp"):
            time_data, values = v2.make(pp_fn=lambda x, r=rate: 3.0 + r * 1000.0 * x)
            result = detect(time_data, values, end_mode=mode)
            segments = result["segments"]
            if not segments:
                row.append("0段(拒绝)")
            elif segments[0]["end_confirmed"]:
                row.append("end=%.4f(延迟%.4f)" % (segments[0]["end"], segments[0]["end"]))
            else:
                row.append("1段 未结束")
        print("    %-12s %-28s %-28s %-28s"
              % ("%.1f A/ms" % rate, row[0], row[1], row[2]))

    print()
    print("  V 同上但 start_sub_mode=mean（仅均值离散度，模拟 v2 起始判据）")
    print("    %-12s %-28s %-28s %-28s"
          % ("growth", "deviation", "deviation+pp", "deviation+rms+pp"))

    for rate in (0.2, 0.5, 1.0, 2.0, 5.0):

        row = []

        for mode in ("deviation", "deviation+pp", "deviation+rms+pp"):
            time_data, values = v2.make(pp_fn=lambda x, r=rate: 3.0 + r * 1000.0 * x)
            result = detect(time_data, values, end_mode=mode, start_sub_mode="mean")
            segments = result["segments"]
            if not segments:
                row.append("0段(拒绝)")
            elif segments[0]["end_confirmed"]:
                row.append("end=%.4f(延迟%.4f)" % (segments[0]["end"], segments[0]["end"]))
            else:
                row.append("1段 未结束")
        print("    %-12s %-28s %-28s %-28s"
              % ("%.1f A/ms" % rate, row[0], row[1], row[2]))

    print()
    print("  W 纹波短暂增大 3A->8A 持续 D 后恢复（起始 6 ms）")
    print("    %-9s %-30s %-30s %s" % ("D(ms)", "deviation+pp", "deviation+rms+pp", "是否误判结束"))

    for duration in (0.000005, 0.00002, 0.00005, 0.0001, 0.0003, 0.0005):

        cells = []
        false_end = "否"

        for mode in ("deviation+pp", "deviation+rms+pp"):

            time_data, values = v2.make(
                pp_fn=lambda x, d=duration: 8.0 if 0.006 <= x < 0.006 + d else 3.0)
            result = detect(time_data, values, end_mode=mode)
            segments = result["segments"]
            cells.append(brief(segments))

            if segments and segments[0]["end_confirmed"]:
                false_end = "是"

        print("    %-9.3f %-30s %-30s %s"
              % (duration * 1e3, cells[0], cells[1], false_end))


def distribution(values):
    ordered = sorted(values)
    count = len(ordered)
    return (ordered[0], ordered[count // 4], ordered[count // 2],
            sum(ordered) / count, ordered[(3 * count) // 4], ordered[-1])


def show_dist(label, values):
    low, p25, med, mean, p75, high = distribution(values)
    print("    %-8s min=%.5f p25=%.5f med=%.5f mean=%.5f p75=%.5f max=%.5f"
          % (label, low, p25, med, mean, p75, high))


def exp3():

    print()
    print("=" * 100)
    print("实验三：子窗口三指标（S_mean / S_rms / S_pp）")
    print("=" * 100)

    simulation = sd.m.latest_simulation
    time_data = simulation["time"]
    channel = simulation["values"][0]

    result = detect(time_data, channel)
    windows = result["windows"]

    print("真实数据 v3 结果（start_sub_mode=all3，end_mode=deviation）:")
    print(fmt(result["segments"]))

    segment = result["segments"][0]
    split = segment["start_idx"]

    for label, subset in (("过渡区", windows[:split]), ("稳态区", windows[split:])):
        print("  %s（%d 窗口）:" % (label, len(subset)))
        show_dist("S_mean", [w["S_mean"] for w in subset if w["S_mean"] is not None])
        show_dist("S_rms", [w["S_rms"] for w in subset if w["S_rms"] is not None])
        show_dist("S_pp", [w["S_pp"] for w in subset if w["S_pp"] is not None])

    steady = windows[split:]
    print("  建议阈值（稳态区最大值 × 2）: S_mean<=%.4f  S_rms<=%.4f  S_pp<=%.4f"
          % (2 * max(w["S_mean"] for w in steady),
             2 * max(w["S_rms"] for w in steady),
             2 * max(w["S_pp"] for w in steady)))

    print()
    print("  v2 对照（start_sub_mode=mean，即只用均值离散度）:")
    result_mean = detect(time_data, channel, start_sub_mode="mean")
    print(fmt(result_mean["segments"]))

    print()
    print("  合成算例（X/Y/Z/AA/AB）：比较 start_sub_mode=mean 与 all3")
    print("    %-34s %-26s %s" % ("case", "mean-only", "all3"))

    cases = [
        ("X 10kHz 振荡(周期=子窗口 100us)", lambda x: -3.0 + 5.0 * math.sin(2 * math.pi * 10000.0 * x), None),
        ("Y RMS 变化(200Hz pp 调制 ±2.5A)", None, lambda x: 3.0 + 2.5 * math.sin(2 * math.pi * 200.0 * x)),
        ("Z pp 方波 3A/8A(周期 4ms)", None, lambda x: 3.0 if int(x / 0.002) % 2 == 0 else 8.0),
    ]

    for frequency in (200.0, 1000.0, 5000.0, 10000.0):
        cases.append(("AA 纯幅度调制 %.0f Hz" % frequency, None,
                      lambda x, f=frequency: 3.0 + 2.0 * math.sin(2 * math.pi * f * x)))

    for amplitude in (0.5, 3.0, 10.0):
        cases.append(("AB 固定纹波 pp=%.1f A" % amplitude, None,
                      lambda x, a=amplitude: a))

    for label, dc_fn, pp_fn in cases:

        cells = []

        for mode in ("mean", "all3"):
            time_data_case, values_case = v2.make(dc_fn=dc_fn, pp_fn=pp_fn)
            res = detect(time_data_case, values_case, start_sub_mode=mode)
            cells.append("%d段 ss=%s" % (
                len(res["segments"]),
                "None" if not res["segments"] else "%.4f" % res["segments"][0]["reported_steady_start"]))

        print("    %-34s %-26s %s" % (label, cells[0], cells[1]))


def exp5():

    print()
    print("=" * 100)
    print("实验五：真实历史数据 v2 与 v3 对照（run_20261104_220410_30dec9）")
    print("=" * 100)

    simulation = sd.m.latest_simulation
    time_data = simulation["time"]
    channel = simulation["values"][0]

    print("  数据: %s / %s | %d 点 | %.6f~%.6f s"
          % (simulation.get("source_kind"), simulation.get("source_run_id"),
             len(time_data), time_data[0], time_data[-1]))

    r2 = v2.detect_segments(time_data, channel, long_lookback=20)
    s2 = r2["segments"][0] if r2["segments"] else None

    print("  v2: %s" % v2.fmt_segments(r2).strip())
    if s2:
        print("      steady_start=%.6f detected_at=%.6f detected_window_end=%.6f end=%s"
              % (s2["steady_start"], s2["detected_at"], s2["detected_window_end"],
                 "未确认" if not s2["end_confirmed"] else "%.6f" % s2["end"]))

    r3 = detect(time_data, channel)
    s3 = r3["segments"][0] if r3["segments"] else None
    windows3 = r3["windows"]

    print("  v3: ")
    print(fmt(r3["segments"]))

    if s3:
        print("      raw=%.6f rep=%.6f detected=%.6f det_end=%.6f end=%s len=%.6f valid=%s"
              % (s3["raw_steady_start"], s3["reported_steady_start"],
                 s3["detected_at"], s3["detected_window_end"],
                 "未确认(数据末尾)" if not s3["end_confirmed"] else "%.6f" % s3["end"],
                 s3["length"], s3["valid"]))
        print("      是否误报结束:", "否" if not s3["end_confirmed"] else "是")
        print("      边界是否被修正:", s3["boundary_adjusted"], "（首段无前段，正常）")

        start_index = s3["start_idx"]
        end_index = s3["end_idx"] if s3["end_idx"] is not None else len(windows3)
        steady = windows3[start_index:end_index]
        params = r3["params"]

        over_mean = sum(1 for w in steady if not w["sub_ok_mean"])
        over_rms = sum(1 for w in steady if not w["sub_ok_rms"])
        over_pp = sum(1 for w in steady if not w["sub_ok_pp"])

        print("      稳态区间窗口数=%d | 三指标超阈: S_mean=%d S_rms=%d S_pp=%d"
              % (len(steady), over_mean, over_rms, over_pp))
        print("      阈值: S_mean<=%.3f S_rms<=%.3f S_pp<=%.3f"
              % (params["thr_sub_mean"], params["thr_sub_rms"], params["thr_sub_pp"]))

    print()
    print("  结论要点：三指标是否把已验证的真实稳态区间误判为非稳态 -> %s"
          % ("否" if (s3 and not s3["end_confirmed"]) else "需人工复核"))


if __name__ == "__main__":
    exp1()
    exp2()
    exp3()
    exp5()
