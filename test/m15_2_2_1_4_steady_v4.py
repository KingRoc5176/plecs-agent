"""
M15.2.2.1.4 稳态 v4 补充实验（独立脚本：不修改 v1/v2/v3，不修改 mcp_server.py）

实验一：结束事件估计时间 vs 检测确认时间（U 类，event 5/6/7 ms × end_confirm 5/10/20）
实验二：短暂扰动位置扫描（5 时长 × 4 位置 × 3 end_confirm）+ 永久阶跃同扫描
实验三：边界修正后无效短段处理（纯函数单元测试，5 情形）
实验四：三指标分位数复核与三组阈值对比（真实数据）
"""

import importlib.util
import math
import os
import sys

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V3_PATH = os.path.join(PROJECT, "test", "m15_2_2_1_3_steady_v3.py")

_spec = importlib.util.spec_from_file_location("v3", V3_PATH)
v3 = importlib.util.module_from_spec(_spec)
sys.modules["v3"] = v3
_spec.loader.exec_module(v3)

v2 = v3.v2
sd = v3.sd


def detect_v4(t, v, **overrides):
    """与 v3.detect 判定逻辑相同，额外记录"结束事件"窗口索引与时间。

    时间定义（t0(k)=k*dT，t1(k)=t0(k)+W=500us）：
      first_incompatible_window_start = t0(首个不兼容窗口)
      confirmation_window_start       = t0(连续确认序列第一窗口)  （与上同值）
      confirmation_window_end         = t1(完成确认的窗口)
      detection_confirmed_at          = t1(完成确认的窗口)  ← 算法真正能宣布结束的时刻
      estimated_end_time              = t1(最后一个兼容窗口) ← 回溯估计的事件边界
    """

    params = dict(v3.PARAMS)
    params.update(overrides)

    v3.validate_series(t, v)

    windows = v3.build_windows(t, v, params)
    v3.evaluate(windows, params)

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
                    "baseline": {"mean": windows[accept]["mean"],
                                 "rms": windows[accept]["rms"],
                                 "pp": windows[accept]["pp"]},
                    "end": None,
                    "end_confirmed": False,
                    "end_idx": None,
                    "end_confirm_windows": 0,
                    "first_incompatible_idx": None,
                    "confirm_window_idx": None,
                }
                segments.append(cur)

                in_steady = True
                end_run = 0
                run = 0
                ok_start = None
                cand = None

            continue

        if not v3.incompatible(window, params, cur["baseline"]):
            end_run = 0
            continue

        end_run += 1

        if end_run >= params["end_confirm"]:

            first_bad = index - end_run + 1
            last_good = max(cur["accept_idx"], first_bad - 1)

            cur["first_incompatible_idx"] = first_bad
            cur["confirm_window_idx"] = index
            cur["end_idx"] = first_bad
            cur["end"] = windows[last_good]["t1"]
            cur["end_confirmed"] = True
            cur["end_confirm_windows"] = end_run
            cur["first_incompatible_window_start"] = windows[first_bad]["t0"]
            cur["confirmation_window_start"] = windows[first_bad]["t0"]
            cur["confirmation_window_end"] = windows[index]["t1"]
            cur["detection_confirmed_at"] = windows[index]["t1"]
            cur["estimated_end_time"] = windows[last_good]["t1"]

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


def finalize(raw_segments, data_end, min_length):
    """纯函数：边界钳制 + 有效性 + invalid_reason（不修改输入）"""

    output = []
    previous_end = None

    for order, raw in enumerate(raw_segments, 1):

        raw_start = raw["raw_steady_start"]
        end_time = raw["end"] if raw.get("end_confirmed") else data_end
        previous = previous_end

        reported = raw_start
        adjusted = False
        if previous_end is not None and reported < previous_end:
            reported = previous_end
            adjusted = True

        length = end_time - reported

        if length < 0:
            valid, reason = False, "负长度（reported > end）"
        elif length < min_length:
            valid, reason = False, ("长度 %.6f s < 最小 %.6f s" % (length, min_length))
        else:
            valid, reason = True, ""

        output.append({
            "idx": order,
            "raw_steady_start": raw_start,
            "reported_steady_start": reported,
            "previous_end": previous,
            "boundary_adjusted": adjusted,
            "boundary_adjust": reported - raw_start,
            "end": end_time,
            "length": length,
            "valid": valid,
            "invalid_reason": reason,
        })

        if valid:
            previous_end = end_time

    return output


def exp1():

    print("=" * 132)
    print("实验一：结束事件估计时间 vs 检测确认时间（U 类：pp 3A→8A 永久阶跃，均值 -3A）")
    print("=" * 132)

    header = ("  %-7s %-4s | %-8s %-9s %-9s %-9s %-9s | %-9s %-9s | %s"
              % ("event", "ec", "est_end", "first_inc", "conf_start", "conf_end",
                 "detected", "err", "latency", "结果"))
    print(header)
    print("  " + "-" * 128)

    rows = []

    for event in (0.005, 0.006, 0.007):

        for end_confirm in (5, 10, 20):

            pp_fn = (lambda x, e=event: 3.0 if x < e else 8.0)
            time_data, values = v2.make(pp_fn=pp_fn)
            result = detect_v4(time_data, values, end_mode="deviation+pp",
                               end_confirm=end_confirm)
            segments = result["segments"]

            if segments and segments[0]["end_confirmed"]:
                seg = segments[0]
                err = seg["estimated_end_time"] - event
                latency = seg["detection_confirmed_at"] - event
                verdict = "检出"
                rows.append(True)
                print("  %-7.4f %-4d | %-8.4f %-9.4f %-9.4f %-9.4f %-9.4f | %+.5f %+.5f | %s"
                      % (event, end_confirm, seg["estimated_end_time"],
                         seg["first_incompatible_window_start"],
                         seg["confirmation_window_start"],
                         seg["confirmation_window_end"],
                         seg["detection_confirmed_at"],
                         err, latency, verdict))
            else:
                rows.append(False)
                print("  %-7.4f %-4d | %-8s %-9s %-9s %-9s %-9s | %-9s %-9s | 未检出"
                      % (event, end_confirm, "-", "-", "-", "-", "-", "-", "-"))

    print("  " + "-" * 128)
    print("  检出率: %d/%d | ec=20 是否仍能检出永久阶跃: %s"
          % (sum(1 for r in rows if r), len(rows),
             "是" if all(rows[i] for i in (2, 5, 8)) else "否"))
    print()
    print("  说明：estimated_end_time 是回溯估计（t1 最后兼容窗口），"
          "detection_confirmed_at 是算法真正能宣布结束的时刻（t1 完成确认的窗口）；")
    print("        两者之差 = (end_confirm-1)*dT + W = 例如 ec=20 时 19*50us + 500us = 1.45 ms")


def max_incompatible_run(result, segment):
    """统计该段内最长的连续不兼容窗口数（独立重算，用于核对受影响范围）"""

    params = result["params"]
    windows = result["windows"]
    baseline = segment["baseline"]

    run = 0
    best = 0

    for window in windows[segment["accept_idx"] + 1:]:
        if v3.incompatible(window, params, baseline):
            run += 1
            best = max(best, run)
        else:
            run = 0

    return best


POSITIONS = (
    ("win_start", 0.005950),
    ("win_center", 0.006200),
    ("win_end", 0.006445),
    ("win_boundary", 0.006450),
)

DURATIONS = (0.000005, 0.00002, 0.0001, 0.0003, 0.0005)


def exp2():

    print()
    print("=" * 132)
    print("实验二：短暂扰动位置扫描（pp 3A→8A 持续 D 后恢复，起点位置扫描）× end_confirm")
    print("=" * 132)
    print("  %-6s %-8s %-3s | %-5s %-5s | %-9s %-9s | %-4s %s"
          % ("D(us)", "位置", "ec", "误结束", "伪段", "est_end", "detected", "inc", "符合持续时长"))

    rows = []

    for duration in DURATIONS:

        for position_label, position in POSITIONS:

            for end_confirm in (5, 10, 20):

                pp_fn = (lambda x, p=position, d=duration:
                         8.0 if p <= x < p + d else 3.0)
                time_data, values = v2.make(pp_fn=pp_fn)
                result = detect_v4(time_data, values, end_mode="deviation+pp",
                                   end_confirm=end_confirm)
                segments = result["segments"]

                false_end = bool(segments and segments[0]["end_confirmed"])
                spurious = max(0, len(segments) - (2 if false_end else 1))

                est = "-"
                det = "-"
                inc = 0

                if false_end:
                    seg = segments[0]
                    est = "%.4f" % seg["estimated_end_time"]
                    det = "%.4f" % seg["detection_confirmed_at"]
                    inc = max_incompatible_run(result, seg)

                expected = int(math.ceil((duration + 0.0005) / 0.00005))
                consistent = "-" if not false_end else ("是" if abs(inc - expected) <= 2 else "否")

                rows.append((duration, position_label, end_confirm, false_end,
                             spurious, est, det, inc, consistent))

                print("  %-6.0f %-12s %-3d | %-5s %-5d | %-9s %-9s | %-4d %s"
                      % (duration * 1e6, position_label, end_confirm,
                         "Y" if false_end else "N", spurious, est, det, inc, consistent))

    false_count = sum(1 for r in rows if r[3])
    print("  " + "-" * 128)
    print("  小结：误结束 %d/%d 例（ec=5: %d/%d，ec=10: %d/%d，ec=20: %d/%d）"
          % (false_count, len(rows),
             sum(1 for r in rows if r[3] and r[2] == 5), sum(1 for r in rows if r[2] == 5),
             sum(1 for r in rows if r[3] and r[2] == 10), sum(1 for r in rows if r[2] == 10),
             sum(1 for r in rows if r[3] and r[2] == 20), sum(1 for r in rows if r[2] == 20)))

    print()
    print("  永久纹波阶跃（pp 3A→8A 不再恢复）同样的位置扫描：")
    print("  %-8s %-3s | %-5s %-9s %-9s | %-4s" % ("位置", "ec", "检出", "est_end", "detected", "inc"))

    permanent = []

    for position_label, position in POSITIONS:

        for end_confirm in (5, 10, 20):

            pp_fn = (lambda x, p=position: 3.0 if x < p else 8.0)
            time_data, values = v2.make(pp_fn=pp_fn)
            result = detect_v4(time_data, values, end_mode="deviation+pp",
                               end_confirm=end_confirm)
            segments = result["segments"]
            detected = bool(segments and segments[0]["end_confirmed"])
            permanent.append(detected)

            if detected:
                seg = segments[0]
                print("  %-12s %-3d | %-5s %-9.4f %-9.4f | %-4d"
                      % (position_label, end_confirm, "Y",
                         seg["estimated_end_time"], seg["detection_confirmed_at"],
                         max_incompatible_run(result, seg)))
            else:
                print("  %-12s %-3d | %-5s %-9s %-9s | %-4s"
                      % (position_label, end_confirm, "N", "-", "-", "-"))

    print("  " + "-" * 128)
    print("  永久阶跃检出率: %d/%d（ec=20 时 %d/4）"
          % (sum(1 for d in permanent if d), len(permanent),
             sum(1 for i, d in enumerate(permanent) if d and i % 3 == 2)))


CASES = (
    ("C1 raw 早于 prev_end，修正后 len>0.5ms",
     [{"raw_steady_start": 0.0010, "end": 0.0050, "end_confirmed": True},
      {"raw_steady_start": 0.0045, "end": 0.0070, "end_confirmed": True}]),
    ("C2 修正后 len 恰为 0.5ms",
     [{"raw_steady_start": 0.0010, "end": 0.0050, "end_confirmed": True},
      {"raw_steady_start": 0.0048, "end": 0.0055, "end_confirmed": True}]),
    ("C3 修正后 len 略小于 0.5ms",
     [{"raw_steady_start": 0.0010, "end": 0.0050, "end_confirmed": True},
      {"raw_steady_start": 0.0048, "end": 0.005499, "end_confirmed": True}]),
    ("C4 无效短段 + 后续有效段",
     [{"raw_steady_start": 0.0010, "end": 0.0050, "end_confirmed": True},
      {"raw_steady_start": 0.0048, "end": 0.0052, "end_confirmed": True},
      {"raw_steady_start": 0.0060, "end": 0.0090, "end_confirmed": True}]),
    ("C5 负长度（end < raw）",
     [{"raw_steady_start": 0.0060, "end": 0.0055, "end_confirmed": True}]),
)


def exp3():

    print()
    print("=" * 132)
    print("实验三：边界修正后的无效短段处理（finalize 单元测试；data_end=0.010s，min_len=0.5ms）")
    print("=" * 132)

    data_end = 0.010
    min_length = 0.0005

    checks = []

    for label, raw_segments in CASES:

        result = finalize(raw_segments, data_end, min_length)

        print("  %s" % label)
        print("    %-4s %-9s %-9s %-9s %-6s %-10s %-6s %s"
              % ("idx", "raw", "reported", "prev_end", "adj", "len", "valid", "reason"))

        for row in result:
            print("    %-4d %-9.4f %-9.4f %-9s %-6s %-10.6f %-6s %s"
                  % (row["idx"], row["raw_steady_start"], row["reported_steady_start"],
                     "None" if row["previous_end"] is None else "%.4f" % row["previous_end"],
                     row["boundary_adjusted"], row["length"], row["valid"],
                     row["invalid_reason"] or "-"))

        ok_raw = all(r["raw_steady_start"] == raw["raw_steady_start"]
                     for r, raw in zip(result, raw_segments))
        ok_clamp = all(r["reported_steady_start"] >= (r["previous_end"] or -1e18) - 1e-12
                       for r in result)
        ok_len = all(abs(r["length"] - (r["end"] - r["reported_steady_start"])) < 1e-15
                     for r in result)
        ok_reason = all((r["valid"] and not r["invalid_reason"])
                        or ((not r["valid"]) and bool(r["invalid_reason"])) for r in result)

        valid = [r for r in result if r["valid"]]
        overlap = 0.0
        for first, second in zip(valid, valid[1:]):
            overlap = max(overlap, first["end"] - second["reported_steady_start"])
        ok_overlap = overlap <= 1e-12

        print("    检查: raw保留=%s 钳制正确=%s len自洽=%s reason明确=%s 零重叠=%s"
              % (ok_raw, ok_clamp, ok_len, ok_reason, ok_overlap))

        checks.append(ok_raw and ok_clamp and ok_len and ok_reason and ok_overlap)

    print("  " + "-" * 128)
    print("  单元测试通过: %d/%d" % (sum(1 for c in checks if c), len(checks)))
    print("  说明：C4 中 seg3 的 prev_end 仍取 seg1.end（跳过无效 seg2），验证无效段不阻断后续搜索；")
    print("        C5 给出负长度保护，不输出零/负长度区间。")


def exp4():

    print()
    print("=" * 132)
    print("实验四：子窗口三指标分位数复核与阈值对比（真实数据 run_20261104_220410_30dec9）")
    print("=" * 132)

    simulation = sd.m.latest_simulation
    time_data = simulation["time"]
    channel = simulation["values"][0]

    result = detect_v4(time_data, channel)
    windows = result["windows"]
    split = result["segments"][0]["start_idx"]

    transition = windows[:split]
    steady = windows[split:]

    def percentile(values, ratio):
        ordered = sorted(values)
        rank = max(1, int(math.ceil(ratio * len(ordered))))
        return ordered[rank - 1]

    def describe(label, values):
        ordered = sorted(values)
        stat = {
            "min": ordered[0], "p25": percentile(values, 0.25),
            "med": percentile(values, 0.50), "mean": sum(values) / len(values),
            "p75": percentile(values, 0.75), "p95": percentile(values, 0.95),
            "p99": percentile(values, 0.99), "max": ordered[-1],
        }
        print("    %-7s min=%.5f p25=%.5f med=%.5f mean=%.5f p75=%.5f p95=%.5f p99=%.5f max=%.5f"
              % (label, stat["min"], stat["p25"], stat["med"], stat["mean"],
                 stat["p75"], stat["p95"], stat["p99"], stat["max"]))
        print("            核对: 样本数=%d sorted[-1]=%.5f sorted[-2]=%.5f sorted[-5]=%.5f"
              % (len(ordered), ordered[-1], ordered[-2], ordered[-5]))
        return stat

    stats = {}

    for region, subset in (("过渡区", transition), ("稳态区", steady)):
        print("  %s（%d 窗口）:" % (region, len(subset)))
        for metric in ("S_mean", "S_rms", "S_pp"):
            values = [w[metric] for w in subset if w[metric] is not None]
            stats[(region, metric)] = describe(metric, values)

    steady_values = {m: [w[m] for w in steady if w[m] is not None]
                     for m in ("S_mean", "S_rms", "S_pp")}
    transition_values = {m: [w[m] for w in transition if w[m] is not None]
                         for m in ("S_mean", "S_rms", "S_pp")}

    threshold_sets = (
        ("A 原始 1% / 2% / 5%", (0.01, 0.02, 0.05)),
        ("B 建议 1.18% / 1.14% / 0.21%", (0.0118, 0.0114, 0.0021)),
        ("C 稳态 p99 x 2", (2 * stats[("稳态区", "S_mean")]["p99"],
                            2 * stats[("稳态区", "S_rms")]["p99"],
                            2 * stats[("稳态区", "S_pp")]["p99"])),
    )

    print()
    print("  阈值对比（三项同时 <= 阈值 视为「通过」）:")
    print("    %-30s %-26s %-22s %s"
          % ("阈值组", "阈值(mean/rms/pp)", "稳态误拒率", "过渡区误接受率"))

    for label, thresholds in threshold_sets:

        rejected = 0
        for index in range(len(steady_values["S_mean"])):
            if any(steady_values[m][index] > thresholds[i]
                   for i, m in enumerate(("S_mean", "S_rms", "S_pp"))):
                rejected += 1

        accepted = 0
        for index in range(len(transition_values["S_mean"])):
            if all(transition_values[m][index] <= thresholds[i]
                   for i, m in enumerate(("S_mean", "S_rms", "S_pp"))):
                accepted += 1

        total_steady = len(steady_values["S_mean"])
        total_transition = len(transition_values["S_mean"])

        print("    %-30s %-26s %-22s %s"
              % (label, "%.4f/%.4f/%.4f" % thresholds,
                 "%.2f%% (%d/%d)" % (100.0 * rejected / total_steady, rejected, total_steady),
                 "%.2f%% (%d/%d)" % (100.0 * accepted / total_transition,
                                     accepted, total_transition)))

    print()
    print("  结论限定：上表分位数仅针对当前模型（双向DCDC，-3 A 量级、pp≈3.1 A）标定；")
    print("            换模型/量级必须重新统计，不可直接套用。")


if __name__ == "__main__":
    exp1()
    exp2()
    exp3()
    exp4()
