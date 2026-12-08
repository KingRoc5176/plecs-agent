"""
M15.2.2.1 稳态区间自动识别算法 —— 设计与隔离验证脚本

只读脚本：
- 不修改 mcp_server.py，不写任何 results 文件
- 不调用 simulate_model / plecs.set / PLECS RPC
- 真实数据来自 mcp_server 启动恢复（与内存同源：results\\latest_simulation.json）

用法：python test\\m15_2_2_1_steady_detect.py
"""

import math
import os
import sys

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJECT, "server"))

# --------------------------------------------------
# 默认参数（候选值，非最终最优）
# --------------------------------------------------

DEFAULTS = {
    "f_sw": 20000.0,      # 开关频率 Hz
    "cycles": 10,         # 窗口长度（开关周期数）
    "step_cycles": 1,     # 滑动步长（开关周期数）
    "confirm": 5,         # 连续满足次数
    "thr_mean": 0.01,     # 平均值变化率阈值 1%
    "thr_rms": 0.01,      # RMS 变化率阈值 1%
    "thr_pp": 0.05,       # 峰峰值变化率阈值 5%
    # 连续段首末一致性（趋势）检查：防止缓慢但持续的漂移/增长被逐步误判
    "thr_run_mean": 0.02,  # 连续段内均值漂移 <= 2%（相对 max(pp, |mean|)）
    "thr_run_rms": 0.02,   # 连续段内 RMS 漂移 <= 2%
    "thr_run_pp": 0.05,    # 连续段内峰峰值漂移 <= 5%
    "long_confirm": 20,    # 长时窗趋势检查回看窗口数（20 窗口 = 1 ms）
}


def validate_series(t, v):
    """入参校验：长度、有限性、时间严格递增（重复/倒序必须报错，不静默计算）"""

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


def window_metrics(t, v, t0, t1):
    """单个窗口的指标：时间加权平均、时间加权 RMS、峰峰值、点数、实际覆盖区间"""

    seg_t = []
    seg_v = []

    for point, value in zip(t, v):
        if t0 <= point <= t1:
            seg_t.append(point)
            seg_v.append(value)

    if len(seg_t) < 2:
        return None

    span = seg_t[-1] - seg_t[0]

    if span <= 0:
        return None

    integral = 0.0
    integral_sq = 0.0

    for i in range(len(seg_t) - 1):

        dt = seg_t[i + 1] - seg_t[i]

        integral += (seg_v[i] + seg_v[i + 1]) / 2.0 * dt
        integral_sq += (seg_v[i] ** 2 + seg_v[i + 1] ** 2) / 2.0 * dt

    mean = integral / span
    rms = math.sqrt(max(integral_sq / span, 0.0))

    return {
        "t0": t0,
        "t1": t1,
        "n": len(seg_t),
        "cover0": seg_t[0],
        "cover1": seg_t[-1],
        "mean": mean,
        "rms": rms,
        "pp": max(seg_v) - min(seg_v),
    }


def relative_change(current, previous, floor):
    """相对变化率；分母取 max(|cur|, |prev|, floor)，避免接近零时爆炸"""

    denominator = max(abs(current), abs(previous), floor)

    if denominator <= 0:
        return 0.0

    return abs(current - previous) / denominator


def detect_steady_state(t, v, **overrides):
    """
    滑动窗口稳态识别。

    返回 dict：
      windows      : 每个窗口的指标与判据结果
      steady_start : 稳态起点（回溯到连续满足段的第一个窗口起点）
      detected_at  : 确认时刻（连续满足达成时那个窗口的结束时间）
      ok           : 是否识别到稳态
    """

    params = dict(DEFAULTS)
    params.update(overrides)

    validate_series(t, v)

    period = 1.0 / params["f_sw"]
    window_len = params["cycles"] * period
    stride = params["step_cycles"] * period

    data_start = t[0]
    data_end = t[-1]

    windows = []
    window_start = data_start

    while window_start + window_len <= data_end + 1e-15:

        metrics = window_metrics(t, v, window_start, window_start + window_len)

        if metrics is not None:
            windows.append(metrics)

        window_start += stride

    run = 0
    steady_start = None
    detected_at = None

    for index, window in enumerate(windows):

        window["d_mean"] = None
        window["d_rms"] = None
        window["d_pp"] = None
        window["ok"] = False
        window["run"] = 0

        if index == 0:
            continue

        previous = windows[index - 1]

        # 平均值接近 0 时用上一窗口峰峰值作为量级参考，避免除以近零值
        mean_floor = max(previous["pp"], 1e-12)

        d_mean = relative_change(window["mean"], previous["mean"], mean_floor)
        d_rms = relative_change(window["rms"], previous["rms"], 1e-12)
        d_pp = relative_change(window["pp"], previous["pp"], 1e-12)

        ok = (
            d_mean <= params["thr_mean"]
            and d_rms <= params["thr_rms"]
            and d_pp <= params["thr_pp"]
        )

        run = run + 1 if ok else 0

        window["d_mean"] = d_mean
        window["d_rms"] = d_rms
        window["d_pp"] = d_pp
        window["ok"] = ok
        window["run"] = run

        if run >= params["confirm"] and steady_start is None:

            # 趋势检查固定回看 confirm 个窗口（不能随 run 增长而无限回溯）
            first = windows[max(0, index - params["confirm"])]

            # 连续段首末一致性（趋势）检查：确认窗内指标整体漂移也要足够小
            run_delta_mean = relative_change(window["mean"], first["mean"],
                                             max(first["pp"], 1e-12))
            run_delta_rms = relative_change(window["rms"], first["rms"], 1e-12)
            run_delta_pp = relative_change(window["pp"], first["pp"], 1e-12)

            window["run_deltas"] = (run_delta_mean, run_delta_rms, run_delta_pp)

            trend_ok = (
                run_delta_mean <= params["thr_run_mean"]
                and run_delta_rms <= params["thr_run_rms"]
                and run_delta_pp <= params["thr_run_pp"]
            )

            # 长时窗趋势检查：回看 long_confirm 个窗口，捕捉"缓慢但持续"的漂移/增长
            long_ok = True

            if index >= params["long_confirm"]:

                base = windows[index - params["long_confirm"]]

                long_delta_mean = relative_change(window["mean"], base["mean"],
                                                  max(base["pp"], 1e-12))
                long_delta_rms = relative_change(window["rms"], base["rms"], 1e-12)
                long_delta_pp = relative_change(window["pp"], base["pp"], 1e-12)

                window["long_deltas"] = (
                    long_delta_mean, long_delta_rms, long_delta_pp
                )

                long_ok = (
                    long_delta_mean <= params["thr_run_mean"]
                    and long_delta_rms <= params["thr_run_rms"]
                    and long_delta_pp <= params["thr_run_pp"]
                )

            if trend_ok and long_ok:
                # 回溯：连续满足段的第一个窗口起点
                steady_start = first["t0"]
                detected_at = window["t1"]
                window["accepted"] = True

    return {
        "params": params,
        "windows": windows,
        "ok": steady_start is not None,
        "steady_start": steady_start,
        "detected_at": detected_at,
    }


# --------------------------------------------------
# 真实数据分析（当前内存恢复数据）
# --------------------------------------------------

import mcp_server as m  # noqa: E402  （import 只读磁盘，不写任何文件）


def fmt_pct(value):
    return "   n/a " if value is None else f"{value * 100:7.3f}%"


def print_table(result, title):
    params = result["params"]

    print("=" * 108)
    print(title)
    print(
        "  参数: f_sw=%.0f Hz | 窗口=%d 周期(%.3f ms) | 步长=%d 周期(%.0f us) | 连续确认=%d"
        % (
            params["f_sw"], params["cycles"],
            params["cycles"] / params["f_sw"] * 1e3,
            params["step_cycles"],
            params["step_cycles"] / params["f_sw"] * 1e6,
            params["confirm"],
        )
    )
    print(
        "  阈值: 平均值 %.1f%% | RMS %.1f%% | 峰峰值 %.1f%%"
        % (params["thr_mean"] * 100, params["thr_rms"] * 100, params["thr_pp"] * 100)
    )
    print("  idx   t0[ms]   t1[ms]    n      mean       rms        pp      dmean    drms     dpp    ok run")
    print("  " + "-" * 104)

    for index, window in enumerate(result["windows"]):
        print(
            "  %3d %8.3f %8.3f %4d %10.4f %9.4f %9.4f %s %s %s %s %3d"
            % (
                index, window["t0"] * 1e3, window["t1"] * 1e3, window["n"],
                window["mean"], window["rms"], window["pp"],
                fmt_pct(window["d_mean"]), fmt_pct(window["d_rms"]), fmt_pct(window["d_pp"]),
                "Y" if window["ok"] else ".",
                window["run"],
            )
        )

    print("=" * 108)


def analyze_real_data():
    simulation = m.latest_simulation

    if simulation is None:
        print("内存中没有仿真数据，跳过真实数据分析")
        return

    time_data = simulation["time"]
    channel = simulation["values"][0]

    print("真实数据")
    print("  模型      :", simulation.get("model_name"))
    print("  数据来源  :", simulation.get("source_kind"), "/", simulation.get("source_run_id"))
    print("  采样点数  :", len(time_data), "| 通道数:", len(simulation["values"]))
    print("  时间范围  : %.6f ~ %.6f s | 跨度 %.6f s"
          % (time_data[0], time_data[-1], time_data[-1] - time_data[0]))

    steps = [time_data[i + 1] - time_data[i] for i in range(len(time_data) - 1)]
    print("  步长      : min %.3e / max %.3e / avg %.3e s（非均匀）"
          % (min(steps), max(steps), sum(steps) / len(steps)))
    print("  幅值范围  : min %.6f / max %.6f" % (min(channel), max(channel)))
    print()

    result = detect_steady_state(time_data, channel)
    print_table(result, "真实数据逐窗口结果")

    windows = result["windows"]

    print()
    print("真实数据结论")
    print("  窗口总数            :", len(windows))
    print("  满足三判据的窗口数  :", sum(1 for w in windows if w["ok"]))

    if result["ok"]:
        print("  识别到稳态          : 是")
        print("  稳态起点（回溯）    : %.6f s" % result["steady_start"])
        print("  确认时刻            : %.6f s" % result["detected_at"])
        print("  稳态持续时间        : %.6f s（至数据末尾）"
              % (time_data[-1] - result["steady_start"]))
    else:
        print("  识别到稳态          : 否（当前数据不足以判定稳态）")


# --------------------------------------------------
# 合成数据验证
# --------------------------------------------------

def build_series(duration=0.01, dt=5e-6, f_sw=20000.0,
                 dc_fn=None, pp_fn=None, jitter=0.0):
    """构造 dc_fn(t) + 幅度 pp_fn(t) 的三角纹波；jitter 控制采样不均匀度"""

    dc_fn = dc_fn or (lambda t: -3.0)
    pp_fn = pp_fn or (lambda t: 1.0)

    time_data = []
    values = []

    point = 0.0
    index = 0

    while point < duration - 1e-15:

        phase = (point * f_sw) % 1.0
        triangle = 4.0 * abs(phase - 0.5) - 1.0  # -1 .. +1

        time_data.append(point)
        values.append(dc_fn(point) + 0.5 * pp_fn(point) * triangle)

        point += dt * (1.0 + jitter * math.sin(2 * math.pi * 37 * index))
        index += 1

    return time_data, values


def run_case(name, time_data, values, expect_ok, start_range=None, expect_error=False):

    try:
        result = detect_steady_state(time_data, values)

    except Exception as exc:

        if expect_error:
            print("[PASS] %-40s 正确抛出 %s: %s" % (name, type(exc).__name__, exc))
            return True

        print("[FAIL] %-40s 意外异常 %s: %s" % (name, type(exc).__name__, exc))
        return False

    if expect_error:
        print("[FAIL] %-40s 期望抛异常但正常返回" % name)
        return False

    ok = result["ok"]
    start = result["steady_start"]

    print("%-40s ok=%-5s windows=%-3d 起始=%s"
          % (name, ok, len(result["windows"]),
             "None" if start is None else "%.6f s" % start))

    if ok != expect_ok:
        print("       [FAIL] 期望 ok=%s，实际 %s" % (expect_ok, ok))
        return False

    if ok and start_range is not None:

        low, high = start_range

        if not (low <= start <= high):
            print("       [FAIL] 起点 %.6f 不在期望区间 [%.6f, %.6f]" % (start, low, high))
            return False

        print("       [PASS] 起点 %.6f 落在期望区间 [%.6f, %.6f]" % (start, low, high))
        return True

    print("       [PASS]")
    return True


def run_synthetic_tests():

    print()
    print("=" * 108)
    print("合成数据验证 A-E（+ 非均匀采样 F，+ 异常时间序列 G/H）")
    print("=" * 108)

    results = []

    t, v = build_series()
    results.append(run_case("A 恒定直流+固定纹波(应稳态)", t, v, True, (0.0, 0.001)))

    t, v = build_series(dc_fn=lambda x: -3.0 + 1000.0 * x)
    results.append(run_case("B 基线持续漂移(不应稳态)", t, v, False))

    t, v = build_series(pp_fn=lambda x: 1.0 + 2000.0 * x)
    results.append(run_case("C 纹波幅度持续增大(不应稳态)", t, v, False))

    t, v = build_series(dc_fn=lambda x: -3.0 + 21.0 * math.exp(-x / 0.0008))
    results.append(run_case("D 启动冲击->固定纹波", t, v, True, (0.001, 0.006)))

    t, v = build_series(dc_fn=lambda x: -3.0 + 20.0 * math.sin(2 * math.pi * 100.0 * x))
    results.append(run_case("E 全程大幅振荡(不得误报)", t, v, False))

    t, v = build_series(jitter=0.4)
    results.append(run_case("F 非均匀采样+固定纹波(应稳态)", t, v, True, (0.0, 0.002)))

    t, v = build_series()
    bad = list(t)
    bad[100] = bad[99]
    results.append(run_case("G 重复时间点(应报错)", bad, v, False, expect_error=True))

    t, v = build_series()
    bad = list(t)
    bad[200], bad[201] = bad[201], bad[200]
    results.append(run_case("H 倒序时间点(应报错)", bad, v, False, expect_error=True))

    print()
    print("合成测试汇总: %d/%d 通过" % (sum(1 for r in results if r), len(results)))


if __name__ == "__main__":
    analyze_real_data()
    run_synthetic_tests()
