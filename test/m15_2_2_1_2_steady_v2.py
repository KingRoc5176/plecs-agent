"""
M15.2.2.1.2 稳态识别 v2 实验（独立脚本；不修改 mcp_server.py、不改原测试脚本）

v2 相对 v1 的修正：
  ① 早期接受盲区：完整判定要求 index >= long_lookback；未就绪时状态为 None（不可判定），不再视为通过
  ② 统一时间定义：candidate_start / steady_start / detected_at / detected_window_end 各自有明确数学定义
  ③ 分层子窗口：外层 10 周期(500us) 拆成 5 个 2 周期(100us) 子窗口，用子窗口均值离散度识别低频振荡
  ④ 稳态结束检测：连续 end_confirm 个窗口不兼容才结束，结束后继续搜索下一段（多段输出）
"""

import importlib.util
import math
import os
import sys

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORIG = os.path.join(PROJECT, "test", "m15_2_2_1_steady_detect.py")

_spec = importlib.util.spec_from_file_location("sd", ORIG)
sd = importlib.util.module_from_spec(_spec)
sys.modules["sd"] = sd
_spec.loader.exec_module(sd)          # 仅复用 build_series 与数据加载

DEFAULTS = {
    "f_sw": 20000.0,
    "cycles": 10,            # 外层窗口 = 10 个开关周期 (500 us)
    "step_cycles": 1,        # 滑动步长 = 1 个开关周期 (50 us)
    "confirm": 5,            # 连续相邻判据通过数
    "long_lookback": 20,     # 长趋势回看窗口数（20/40/80 可配）
    "sub_count": 5,          # 每个外层窗口拆成 5 个子窗口
    # 相邻窗口变化率阈值
    "thr_mean": 0.01,
    "thr_rms": 0.01,
    "thr_pp": 0.05,
    # 趋势（短=confirm 窗、长=long_lookback 窗）阈值
    "thr_trend_mean": 0.02,
    "thr_trend_rms": 0.02,
    "thr_trend_pp": 0.05,
    # 子窗口均值离散度阈值（相对外层 max(pp, |mean|)）
    "thr_sub_mean": 0.01,
    # 稳态结束确认窗口数
    "end_confirm": 5,
    # 结束判据模式：deviation（偏离段基线，推荐）| step（仅相邻判据）| step+sub（含子窗口）
    "end_mode": "deviation",
    # 偏离阈值：|mean - 段基线均值| > thr_dev * 段基线 pp
    "thr_dev": 0.20,
}

# 字段定义（写入报告与注释，避免混用）
TIME_DEFS = """
时间字段数学定义（k 为外层窗口索引，dT=step_cycles/f_sw=50us，W=cycles/f_sw=500us）：
  t0(k) = data_start + k*dT ,  t1(k) = t0(k) + W
  step_ok(k)        : 相邻窗口变化率 d_mean<=1% 且 d_rms<=1% 且 d_pp<=5%（比较 k 与 k-1）
  sub_ok(k)         : 外层窗口内 5 个子窗口的均值离散度 <= 1%（相对外层量级）
  trend_ok(k)       : 比较 k 与 k-confirm，三项漂移 <= (2%,2%,5%)
  long_ok(k)        : 比较 k 与 k-long_lookback，三项漂移 <= (2%,2%,5%)；k<long_lookback 时为 None(不可判定)
  complete_ok(k)    : step_ok(k) 且 sub_ok(k) 且 trend_ok(k) 且 long_ok(k) 全为 True
  candidate_start   : 首个 complete_ok(k)==True 的那个窗口的起点 t0(k)        （本段第一次"完全合格"）
  ok_run_start      : 相邻判据 step_ok 连续为真的最早窗口起点 t0(k)
  A (accept index)  : 第 confirm 个连续 step_ok 且 complete_ok 为真的窗口索引
  steady_start      : max(ok_run_start, A-confirm) 对应窗口的起点 t0()          （回溯，见报告说明）
  detected_at       : A 窗口的起点 t0(A)                                        （与 steady_start 同口径）
  detected_window_end: A 窗口的终点 t1(A)
"""


def validate_series(t, v):
    if len(t) != len(v):
        raise ValueError("时间与数值长度不一致")
    if len(t) < 2:
        raise ValueError("采样点不足 2 个")
    prev = None
    for value in t:
        point = float(value)
        if not math.isfinite(point):
            raise ValueError("时间数组含非有限值")
        if prev is not None and not point > prev:
            raise ValueError(f"时间点重复或倒序：{prev} -> {point}")
        prev = point
    for value in v:
        if not math.isfinite(float(value)):
            raise ValueError("数值数组含非有限值")


def rel(cur, prev, floor):
    denominator = max(abs(cur), abs(prev), floor)
    return 0.0 if denominator <= 0 else abs(cur - prev) / denominator


def window_metrics(t, v, t0, t1):
    seg_t, seg_v = [], []
    for point, value in zip(t, v):
        if t0 <= point <= t1:
            seg_t.append(point)
            seg_v.append(value)
    if len(seg_t) < 2:
        return None
    span = seg_t[-1] - seg_t[0]
    if span <= 0:
        return None
    iv = iq = 0.0
    for i in range(len(seg_t) - 1):
        dt = seg_t[i + 1] - seg_t[i]
        iv += (seg_v[i] + seg_v[i + 1]) / 2.0 * dt
        iq += (seg_v[i] ** 2 + seg_v[i + 1] ** 2) / 2.0 * dt
    return {
        "t0": t0, "t1": t1, "n": len(seg_t),
        "mean": iv / span, "rms": math.sqrt(max(iq / span, 0.0)),
        "pp": max(seg_v) - min(seg_v),
    }


def sub_window_spread(t, v, t0, t1, sub_count, outer):
    """把外层窗口等分成 sub_count 个子窗口，返回子窗口均值离散度（相对外层量级）"""

    width = (t1 - t0) / sub_count
    means = []

    for index in range(sub_count):
        sub = window_metrics(t, v, t0 + index * width, t0 + (index + 1) * width)
        if sub is not None:
            means.append(sub["mean"])

    if len(means) < 2:
        return None

    scale = max(outer["pp"], abs(outer["mean"]), 1e-12)
    return (max(means) - min(means)) / scale


def build_windows(t, v, params):
    """构造全部外层窗口并计算子窗口离散度"""

    period = 1.0 / params["f_sw"]
    width = params["cycles"] * period
    stride = params["step_cycles"] * period

    windows = []
    start = t[0]

    while start + width <= t[-1] + 1e-15:

        outer = window_metrics(t, v, start, start + width)

        if outer is not None:
            outer["sub_spread"] = sub_window_spread(
                t, v, start, start + width, params["sub_count"], outer)
            windows.append(outer)

        start += stride

    return windows


def evaluate_windows(windows, params):
    """逐窗口计算相邻判据 / 短趋势 / 长趋势 / 子窗口判据 / 综合判据

    趋势数据不足时置 None（"尚不可判定"），绝不当成通过。
    """

    for index, window in enumerate(windows):
        window["d"] = None
        window["trend"] = None
        window["long"] = None
        window["step_ok"] = None
        window["trend_ok"] = None
        window["long_ok"] = None
        window["complete_ok"] = None
        window["sub_ok"] = (
            window["sub_spread"] is not None
            and window["sub_spread"] <= params["thr_sub_mean"]
        )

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

    def trend_tuple(index, span):
        if index < span:
            return None
        base = windows[index - span]
        return (
            rel(windows[index]["mean"], base["mean"], max(base["pp"], 1e-12)),
            rel(windows[index]["rms"], base["rms"], 1e-12),
            rel(windows[index]["pp"], base["pp"], 1e-12),
        )

    def trend_pass(triple):
        if triple is None:
            return None
        return (
            triple[0] <= params["thr_trend_mean"]
            and triple[1] <= params["thr_trend_rms"]
            and triple[2] <= params["thr_trend_pp"]
        )

    for index, window in enumerate(windows):

        window["trend"] = trend_tuple(index, params["confirm"])
        window["trend_ok"] = trend_pass(window["trend"])

        window["long"] = trend_tuple(index, params["long_lookback"])
        window["long_ok"] = trend_pass(window["long"])

        window["complete_ok"] = (
            window["step_ok"] is True
            and window["sub_ok"] is True
            and window["trend_ok"] is True
            and window["long_ok"] is True
        )


def detect_segments(t, v, **overrides):
    """多段稳态检测（含结束确认）。

    返回 dict:
      windows  : 逐窗口判据（含 sub_spread / complete_ok）
      segments : [{candidate_start, ok_run_start, steady_start, detected_at,
                   detected_window_end, end, end_confirmed, start_idx, accept_idx, end_idx}]
    """

    params = dict(DEFAULTS)
    params.update(overrides)

    validate_series(t, v)

    windows = build_windows(t, v, params)
    evaluate_windows(windows, params)

    segments = []
    in_steady = False
    run = 0
    ok_run_start = None
    candidate_idx = None
    end_run = 0
    current = None

    for index, window in enumerate(windows):

        if not in_steady:

            if window["step_ok"] is True:
                run += 1
                if run == 1:
                    ok_run_start = index
            elif window["step_ok"] is False:
                run = 0
                ok_run_start = None
                candidate_idx = None

            if window["complete_ok"] and candidate_idx is None:
                candidate_idx = index

            if run >= params["confirm"] and window["complete_ok"]:

                accept = index
                first = max(ok_run_start if ok_run_start is not None else 0,
                            accept - params["confirm"])

                current = {
                    "candidate_idx": candidate_idx,
                    "ok_run_start_idx": ok_run_start,
                    "accept_idx": accept,
                    "start_idx": first,
                    "candidate_start": windows[candidate_idx]["t0"],
                    "ok_run_start": windows[ok_run_start]["t0"],
                    "steady_start": windows[first]["t0"],
                    "detected_at": windows[accept]["t0"],
                    "detected_window_end": windows[accept]["t1"],
                    "end": None,
                    "end_confirmed": False,
                    "end_idx": None,
                    "baseline_mean": windows[accept]["mean"],
                    "baseline_pp": windows[accept]["pp"],
                }
                segments.append(current)

                in_steady = True
                end_run = 0
                run = 0
                ok_run_start = None
                candidate_idx = None

            continue

        # ---- 稳态维持 / 结束确认 ----
        mode = params["end_mode"]

        if mode == "deviation":
            deviation = abs(window["mean"] - current["baseline_mean"])
            compatible = deviation <= params["thr_dev"] * max(current["baseline_pp"], 1e-12)
        elif mode == "step+sub":
            compatible = (window["step_ok"] is True) and window["sub_ok"]
        else:  # "step"
            compatible = window["step_ok"] is True

        if compatible:
            end_run = 0
            continue

        end_run += 1

        if end_run >= params["end_confirm"]:

            first_bad = index - end_run + 1
            last_good = max(current["accept_idx"], first_bad - 1)

            current["end_idx"] = first_bad
            current["end"] = windows[last_good]["t1"]
            current["end_confirmed"] = True

            in_steady = False
            end_run = 0
            run = 0
            ok_run_start = None
            candidate_idx = None
            current = None

    return {"params": params, "windows": windows, "segments": segments}


def fmt_segments(result):

    if not result["segments"]:
        return "  （未检测到稳态段）"

    lines = []

    for number, segment in enumerate(result["segments"], 1):

        if segment["end_confirmed"]:
            end_text = "%.6f s" % segment["end"]
        else:
            end_text = "未确认（数据末尾）"

        lines.append(
            "  段%d candidate=%.6f steady=%.6f detected=%.6f det_end=%.6f end=%s "
            "[idx start=%d accept=%d/end=%s]"
            % (
                number,
                segment["candidate_start"],
                segment["steady_start"],
                segment["detected_at"],
                segment["detected_window_end"],
                end_text,
                segment["start_idx"],
                segment["accept_idx"],
                "None" if segment["end_idx"] is None else segment["end_idx"],
            )
        )

    return "\n".join(lines)


# --------------------------------------------------
# 真实数据验证（只读，当前恢复的数据）
# --------------------------------------------------

def real_report():

    simulation = sd.m.latest_simulation

    if simulation is None:
        print("内存中无数据")
        return

    time_data = simulation["time"]
    channel = simulation["values"][0]

    print("=" * 100)
    print("真实数据（当前恢复）")
    print("  模型     :", simulation.get("model_name"))
    print("  来源     :", simulation.get("source_kind"), "/", simulation.get("source_run_id"))
    print("  采样点数 :", len(time_data), "| 通道数:", len(simulation["values"]))
    print("  时间范围 : %.6f ~ %.6f s" % (time_data[0], time_data[-1]))
    print()
    print(TIME_DEFS)
    print()

    v1 = sd.detect_steady_state(time_data, channel)
    print("v1（旧算法）结果: steady_start=%.6f  detected_at=%.6f  accept_idx=%s"
          % (v1["steady_start"], v1["detected_at"],
             next((i for i, w in enumerate(v1["windows"]) if w.get("accepted")), None)))
    print()

    print("=" * 100)
    print("v2：不同长趋势回看长度的对比（真实数据）")
    print("=" * 100)

    for lookback in (20, 40, 80):

        result = detect_segments(time_data, channel, long_lookback=lookback)
        windows = result["windows"]
        segments = result["segments"]

        spreads = [w["sub_spread"] for w in windows if w["sub_spread"] is not None]
        sub_bad = sum(1 for w in windows if not w["sub_ok"])

        print()
        print("long_lookback = %d 窗口 (=%.3f ms) | 窗口数=%d | 段数=%d"
              % (lookback, lookback * 0.05, len(windows), len(segments)))
        print(fmt_segments(result))
        print("  子窗口判据不通过窗口数=%d | sub_spread min/mean/max = %.6f / %.6f / %.6f"
              % (sub_bad, min(spreads), sum(spreads) / len(spreads), max(spreads)))

        if segments:
            first = segments[0]
            print("  段1 换算: candidate-start 与 steady-start 差 = %.6f s (candidate 晚于 steady 时为正)"
                  % (first["candidate_start"] - first["steady_start"]))
            print("  段1 detected_at - steady_start = %.6f s" % (first["detected_at"] - first["steady_start"]))

        # 长趋势判据首次成立窗口
        first_long = next((i for i, w in enumerate(windows) if w["long_ok"] is True), None)
        first_complete = next((i for i, w in enumerate(windows) if w["complete_ok"]), None)
        print("  首次 long_ok 成立 idx = %s | 首次 complete_ok idx = %s"
              % (first_long, first_complete))


# --------------------------------------------------
# 合成算例 A–T
# --------------------------------------------------

def make(dc_fn=None, pp_fn=None, jitter=0.0, duration=0.01):
    return sd.build_series(duration=duration, dc_fn=dc_fn, pp_fn=pp_fn, jitter=jitter)


def pulse(x, start, width, amp):
    return amp if start <= x < start + width else 0.0


def summarize(result):
    parts = []
    for segment in result["segments"]:
        end_text = ("%.6f" % segment["end"]) if segment["end_confirmed"] else "None(尾)"
        parts.append("[ss=%.6f det=%.6f end=%s]"
                     % (segment["steady_start"], segment["detected_at"], end_text))
    return "%d段 %s" % (len(result["segments"]), " ".join(parts))


def check(name, time_data, values, expect_count, start_range=None,
          expect_error=False, **kw):

    try:
        result = detect_segments(time_data, values, **kw)
    except Exception as exc:
        ok = expect_error
        print("%-40s exp_err=%-5s actual=%s -> %s"
              % (name, expect_error, type(exc).__name__, "PASS" if ok else "FAIL"))
        return ok

    if expect_error:
        print("%-40s exp_err=True actual=OK -> FAIL" % name)
        return False

    segments = result["segments"]
    status = True

    if expect_count is not None and len(segments) != expect_count:
        status = False

    if start_range is not None and segments:
        low, high = start_range
        if not (low <= segments[0]["steady_start"] <= high):
            status = False

    print("%-40s exp_n=%-4s actual=%-3d %s -> %s"
          % (name, expect_count, len(segments), summarize(result),
             "PASS" if status else "FAIL"))

    return status


def synthetic_suite():

    print()
    print("=" * 100)
    print("合成算例 A-T（v2 算法）")
    print("=" * 100)

    results = []

    t, v = make()
    results.append(check("A 恒定DC+固定纹波", t, v, 1, (0.0, 0.0012)))

    t, v = make(dc_fn=lambda x: -3.0 + 1000.0 * x)
    results.append(check("B 基线漂移 1A/ms", t, v, 0))

    t, v = make(pp_fn=lambda x: 1.0 + 2000.0 * x)
    results.append(check("C 纹波增长 2A/ms", t, v, 0))

    t, v = make(dc_fn=lambda x: -3.0 + 21.0 * math.exp(-x / 0.0008))
    results.append(check("D 启动冲击->固定纹波", t, v, 1, (0.002, 0.0095)))

    t, v = make(dc_fn=lambda x: -3.0 + 20.0 * math.sin(2 * math.pi * 100.0 * x))
    results.append(check("E 全程大幅振荡", t, v, 0))

    t, v = make(jitter=0.4)
    results.append(check("F 非均匀采样", t, v, 1, (0.0, 0.002)))

    t, v = make()
    bad = list(t)
    bad[100] = bad[99]
    results.append(check("G 重复时间点", bad, v, None, expect_error=True))

    t, v = make()
    bad = list(t)
    bad[200], bad[201] = bad[201], bad[200]
    results.append(check("H 倒序时间点", bad, v, None, expect_error=True))

    t, v = make(dc_fn=lambda x: -3.0 if x < 0.005 else 12.0)
    results.append(check("M 前稳后阶跃", t, v, 2))

    t, v = make(dc_fn=lambda x: -3.0 if x < 0.004 else -8.0)
    results.append(check("N 稳态->阶跃->新稳态", t, v, 2))

    t, v = make(dc_fn=lambda x: -3.0 + 5.0 * math.sin(2 * math.pi * 2000.0 * x))
    results.append(check("P 2kHz 5A 振荡", t, v, 0))

    t, v = make(dc_fn=lambda x: -3.0 + 5.0 * math.sin(2 * math.pi * 3000.0 * x))
    results.append(check("Q 3kHz 5A 振荡", t, v, 0))

    t, v = make(dc_fn=lambda x: -3.0 + 5.0 * math.sin(2 * math.pi * 5000.0 * x))
    results.append(check("R 5kHz 5A 振荡", t, v, 0))

    t, v = make(dc_fn=lambda x: -3.0 + pulse(x, 0.006, 5e-6, 5.0))
    results.append(check("S1 5us x 5A 尖峰", t, v, 1))
    check("S1b 同上(end=step)", t, v, 1, end_mode="step")
    check("S1c 同上(end=step+sub)", t, v, 2, end_mode="step+sub")

    t, v = make(dc_fn=lambda x: -3.0 + pulse(x, 0.006, 200e-6, 5.0))
    results.append(check("S2 200us x 5A 较大扰动", t, v, 2))
    check("S2b 同上(end=step)", t, v, 1, end_mode="step")
    check("S2c 同上(end=step+sub)", t, v, 2, end_mode="step+sub")

    t, v = make(dc_fn=lambda x: -3.0 if x < 0.002 else (
        1.0 if x >= 0.004 else -3.0 + (x - 0.002) * 4000.0))
    results.append(check("T 两稳态间2ms线性过渡", t, v, 2))

    print()
    print("合成算例通过: %d/%d" % (sum(1 for r in results if r), len(results)))

    print()
    print("=" * 100)
    print("O 极缓慢漂移 x 长趋势回看长度")
    print("=" * 100)
    print("  %-12s %-26s %-26s %-26s" % ("drift", "lookback=20", "lookback=40", "lookback=80"))

    for rate in (20.0, 40.0, 60.0, 100.0):

        row = []

        for lookback in (20, 40, 80):
            t, v = make(dc_fn=lambda x, r=rate: -3.0 + r * x)
            result = detect_segments(t, v, long_lookback=lookback)
            segments = result["segments"]
            if segments:
                row.append("段=%d start=%.4f" % (len(segments), segments[0]["steady_start"]))
            else:
                row.append("段=0 拒绝")

        print("  %-12s %-26s %-26s %-26s" % ("%.0f A/s" % rate, row[0], row[1], row[2]))


if __name__ == "__main__":
    real_report()
    synthetic_suite()
