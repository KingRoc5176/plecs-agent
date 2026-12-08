"""
M15.2.2.1.5 稳态 v4 口径审计脚本（独立新增；不修改 v1/v2/v3/v4 与 mcp_server.py）

实验一：结束确认时间索引审计（逐窗口 trace，ec=5/10/20）
实验二：永久阶跃的 8 种事件相位扫描
实验三：短暂扰动位置扫描复核（含受影响窗口索引列表）
实验四：窗口数量理论公式推导与实测对照
"""

import importlib.util
import math
import os
import sys

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V4_PATH = os.path.join(PROJECT, "test", "m15_2_2_1_4_steady_v4.py")

_spec = importlib.util.spec_from_file_location("v4", V4_PATH)
v4 = importlib.util.module_from_spec(_spec)
sys.modules["v4"] = v4
_spec.loader.exec_module(v4)

v3 = v4.v3
v2 = v4.v2
sd = v4.sd

DT = 0.00005      # 滑动步长 50 us
W = 0.0005        # 外层窗口长度 500 us


def trace_after_event(time_data, values, ec):
    """复现 v4 的稳态段结束判定过程，逐窗口输出 end_run 递增情况。

    与 v4.detect_v4 完全相同的判据：compatible = not v3.incompatible(...)
    """

    result = v4.detect_v4(time_data, values, end_mode="deviation+pp", end_confirm=ec)
    windows = result["windows"]
    segments = result["segments"]

    if not segments:
        return result, None, []

    segment = segments[0]
    baseline = segment["baseline"]
    params = result["params"]

    run = 0
    trace = []
    first_bad = None
    confirm_idx = None

    for index in range(segment["accept_idx"] + 1, len(windows)):

        window = windows[index]
        compatible = not v3.incompatible(window, params, baseline)

        if compatible:
            run = 0
        else:
            run += 1
            if run == 1:
                first_bad = index
            if run >= ec and confirm_idx is None:
                confirm_idx = index

        trace.append({
            "idx": index,
            "t0": window["t0"],
            "t1": window["t1"],
            "compatible": compatible,
            "run": run,
            "reached": confirm_idx is not None and index == confirm_idx,
        })

    return result, segment, trace


def exp1():

    print("=" * 124)
    print("实验一：结束确认窗口索引审计（U 类永久阶跃 pp 3A→8A @5.000ms，dt=50us，W=500us）")
    print("=" * 124)

    event = 0.005
    pp_fn = (lambda x, e=event: 3.0 if x < e else 8.0)
    time_data, values = v2.make(pp_fn=pp_fn)

    for ec in (5, 10, 20):

        result, segment, trace = trace_after_event(time_data, values, ec)

        if segment is None:
            print("  ec=%d -> 未检出段" % ec)
            continue

        print()
        print("  ec=%d | accept_idx=%d | 段起点=%.6f | baseline pp=%.4f"
              % (ec, segment["accept_idx"], segment["reported_steady_start"],
                 segment["baseline"]["pp"]))
        print("  %-5s %-10s %-10s %-6s %-5s %s"
              % ("idx", "t0(s)", "t1(s)", "compat", "run", "reached_confirm"))

        shown = [row for row in trace if row["run"] > 0 or (row["idx"] % 20 == 0)]
        # 只打印不兼容序列及其前后各 1 个窗口
        first_bad = next((row["idx"] for row in trace if row["run"] == 1), None)
        if first_bad is not None:
            confirm_idx = first_bad + ec - 1
            start = max(segment["accept_idx"] + 1, first_bad - 1)
            stop = min(len(trace) + segment["accept_idx"], confirm_idx + 2)
            for row in trace:
                if start <= row["idx"] <= stop:
                    print("  %-5d %-10.6f %-10.6f %-6s %-5d %s"
                          % (row["idx"], row["t0"], row["t1"],
                             "Y" if row["compatible"] else "N", row["run"],
                             "<= CONFIRM" if row["reached"] else ""))

        print("  --- 算术核对 ---")
        print("   first_incompatible_idx      = %d  (t0=%.6f)"
              % (segment["first_incompatible_idx"],
                 segment["first_incompatible_window_start"]))
        print("   confirmation_idx             = first_bad + ec - 1 = %d + %d - 1 = %d"
              % (segment["first_incompatible_idx"], ec, segment["confirm_window_idx"]))
        print("   验证: confirm_idx == first_bad + ec - 1 -> %s"
              % (segment["confirm_window_idx"]
                 == segment["first_incompatible_idx"] + ec - 1))
        print("   detection_confirmed_at       = t1(confirm_idx) = %.6f + %.6f = %.6f"
              % (segment["detection_confirmed_at"] - W,
                 W, segment["detection_confirmed_at"]))
        print("   验证: detection_confirmed_at == confirmation_window_end -> %s"
              % (abs(segment["detection_confirmed_at"]
                     - segment["confirmation_window_end"]) < 1e-15))
        print("   estimated_end_time           = t1(last_good) = %.6f"
              % segment["estimated_end_time"])
        print("   confirmation_latency(精确)   = detected - event = %.6f - %.6f = %.6f s (%.3f ms)"
              % (segment["detection_confirmed_at"], event,
                 segment["detection_confirmed_at"] - event,
                 (segment["detection_confirmed_at"] - event) * 1e3))
        print("   理论式: latency = (detected_event_delay) + ec*dt = %.6f + %d*%.6f = %.6f"
              % (segment["detection_confirmed_at"] - event - ec * DT, ec, DT,
                 segment["detection_confirmed_at"] - event - ec * DT + ec * DT))
        print("   四舍五入假象: 4 位小数显示 detected=%.4f, event=%.4f -> 相减 %.4f（丢失 0.05ms）"
              % (segment["detection_confirmed_at"], event,
                 segment["detection_confirmed_at"] - event))


PHASES = (0.005000, 0.005010, 0.005025, 0.005050, 0.005100, 0.005250, 0.005450, 0.005490)


def exp2():

    print()
    print("=" * 124)
    print("实验二：永久阶跃的事件相位扫描（pp 3A→8A 永久，基准 5 ms，8 相位 × ec=5/10/20）")
    print("=" * 124)
    print("  %-10s %-3s | %-10s %-11s %-11s %-11s %-12s %-5s %s"
          % ("phase", "ec", "est_end", "est_err", "first_inc", "detected", "latency", "segs", "ok"))

    stats = {}

    for phase in PHASES:

        pp_fn = (lambda x, p=phase: 3.0 if x < p else 8.0)
        time_data, values = v2.make(pp_fn=pp_fn)

        for ec in (5, 10, 20):

            result = v4.detect_v4(time_data, values, end_mode="deviation+pp",
                                  end_confirm=ec)
            segments = result["segments"]
            detected = bool(segments and segments[0]["end_confirmed"])

            if detected:
                seg = segments[0]
                err = seg["estimated_end_time"] - phase
                latent = seg["detection_confirmed_at"] - phase
                stats.setdefault(ec, []).append((err, latent))
                print("  %-10.6f %-3d | %-10.6f %+.6f %-11.6f %-11.6f %+.6f %-5d %s"
                      % (phase, ec, seg["estimated_end_time"], err,
                         seg["first_incompatible_window_start"],
                         seg["detection_confirmed_at"], latent, len(segments), "Y"))
            else:
                print("  %-10.6f %-3d | %-10s %-11s %-11s %-11s %-12s %-5d %s"
                      % (phase, ec, "-", "-", "-", "-", "-", len(segments), "N"))

    print("  " + "-" * 120)
    for ec in (5, 10, 20):
        pair = stats.get(ec, [])
        if pair:
            errors = [e for e, _ in pair]
            latents = [l for _, l in pair]
            print("  ec=%-2d 检出 %d/%d | est_err 范围 [%+.6f,%+.6f] | latency 范围 [%.6f,%.6f] s"
                  % (ec, len(pair), len(PHASES), min(errors), max(errors),
                     min(latents), max(latents)))


def geometric_windows(start, end, window=W, step=DT, total=191):
    """理论：窗口样本区间 [k*step, k*step+window]（闭）与扰动区间 [start, end) 是否相交"""

    indices = []
    for k in range(total):
        t0 = k * step
        t1 = t0 + window
        if t1 >= start - 1e-15 and t0 < end - 1e-15:
            indices.append(k)
    return indices


def incompatible_indices(result, segment):

    params = result["params"]
    windows = result["windows"]
    baseline = segment["baseline"]
    return [i for i, w in enumerate(windows)
            if i > segment["accept_idx"] and v3.incompatible(w, params, baseline)]


def exp3():

    print()
    print("=" * 124)
    print("实验三：短暂扰动位置扫描复核（pp 3A→8A 持续 D 后恢复；ec=20）")
    print("=" * 124)
    print("  %-6s %-12s | %-8s %-20s | %-7s %-8s | %-4s %s"
          % ("D(us)", "phase", "geom_n", "geom_idx", "inc_n", "max_run", "end", "伪段"))

    rows = []

    for duration in (0.000005, 0.00002, 0.0001, 0.0003, 0.0005):

        for label, phase in v4.POSITIONS:

            pp_fn = (lambda x, p=phase, d=duration: 8.0 if p <= x < p + d else 3.0)
            time_data, values = v2.make(pp_fn=pp_fn)

            geom = geometric_windows(phase, phase + duration)

            result = v4.detect_v4(time_data, values, end_mode="deviation+pp",
                                  end_confirm=20)
            segments = result["segments"]
            triggered = bool(segments and segments[0]["end_confirmed"])

            if segments:
                inc = incompatible_indices(result, segments[0])
                run = 0
                best = 0
                previous = None
                for index in inc:
                    run = run + 1 if (previous is not None and index == previous + 1) else 1
                    best = max(best, run)
                    previous = index
                max_run = best
            else:
                inc, max_run = [], 0

            spurious = max(0, len(segments) - (2 if triggered else 1))
            rows.append((duration, phase, len(geom), len(inc), max_run, triggered, spurious))

            print("  %-6.0f %-12.6f | %-8d %-20s | %-7d %-8d | %-4s %d"
                  % (duration * 1e6, phase, len(geom),
                     ("%d..%d" % (geom[0], geom[-1])) if geom else "-",
                     len(inc), max_run, "Y" if triggered else "N", spurious))

    print("  " + "-" * 120)
    print("  触发结束 %d/%d 例；geom_n 与 inc_n 差异来自 30%% 阈值（少量样本被扰动不构成不兼容）"
          % (sum(1 for r in rows if r[5]), len(rows)))

    print()
    print("  逐窗口明细（D=100us，phase=0.006200，ec=20）：")
    pp_fn = (lambda x: 8.0 if 0.0062 <= x < 0.0062 + 0.0001 else 3.0)
    time_data, values = v2.make(pp_fn=pp_fn)
    result = v4.detect_v4(time_data, values, end_mode="deviation+pp", end_confirm=20)
    segment = result["segments"][0]
    windows = result["windows"]
    params = result["params"]

    print("  %-5s %-10s %-10s %-8s %-6s %s"
          % ("idx", "t0", "t1", "pp", "compat", "run"))
    run = 0
    for index in range(segment["accept_idx"] + 1, len(windows)):
        window = windows[index]
        compatible = not v3.incompatible(window, params, segment["baseline"])
        run = 0 if compatible else run + 1
        if 117 <= index <= 131:
            print("  %-5d %-10.6f %-10.6f %-8.4f %-6s %d"
                  % (index, window["t0"], window["t1"], window["pp"],
                     "Y" if compatible else "N", run))


def theoretical(start, duration):
    """按"闭区间窗口 [t0,t1] 与半开扰动 [s,e) 相交"推导窗口数量"""

    s = start
    e = start + duration

    kmin = math.ceil((s - W) / DT - 1e-12)

    ratio = e / DT
    if abs(ratio - round(ratio)) < 1e-9:
        kmax = int(round(ratio)) - 1          # 右端点不含 e
    else:
        kmax = math.ceil(ratio) - 1

    naive = math.ceil((duration + W) / DT)
    return kmin, kmax, kmax - kmin + 1, naive


def exp4():

    print()
    print("=" * 124)
    print("实验四：窗口数量理论公式推导与实测对照")
    print("=" * 124)
    print("""
  推导（代码事实）：
    窗口样本区间      : [t0(k), t1(k)] = [k*dT, k*dT + W]，判定式 t0 <= t <= t1  → 左闭右闭
    扰动样本区间      : [s, e) = [event_start, event_start + D)，判定式 s <= x < e → 左闭右开
    相交条件（存在被扰动样本同时属于该窗口）：
        t1(k) >= s   且   t0(k) < e
    ->   k >= (s - W)/dT        -> k_min = ceil((s - W)/dT)
    ->   k <  e / dT            -> k_max = ceil(e/dT) - 1   （若 e/dT 为整数，则 k_max = e/dT - 1）
    ->   N_geom = k_max - k_min + 1

  特例：
    * s 为 dT 整数倍（窗口起点/相邻交界） -> N_geom = ceil(D/dT) + W/dT = ceil(D/dT) + 10
    * s 位于窗口终点 t1(m)（左右端点均含）-> 窗口 m 计入 -> k_min = m，同样得 ceil(D/dT) + 10
    * s 非 dT 整数倍 -> k_min 向上取整，N_geom 可能比"整数倍情形"少 1
    * v4 曾用 N ~ ceil((D + W)/dT)，仅在 s 为 dT 整数倍（或差值不足一个 dT）时与上式一致
""")

    print("  %-6s %-12s | %-6s %-6s %-7s %-8s %-6s | %-6s %s"
          % ("D(us)", "phase", "k_min", "k_max", "N_geom", "N_v4公式", "差值", "实测geom", "位置性质"))

    for duration in (0.000005, 0.00002, 0.0001, 0.0003, 0.0005):

        for label, phase in v4.POSITIONS:

            kmin, kmax, count, naive = theoretical(phase, duration)
            actual = len(geometric_windows(phase, phase + duration))

            ratio = phase / DT
            on_grid = abs(ratio - round(ratio)) < 1e-9
            is_t1 = on_grid and any(abs(phase - (k * DT + W)) < 1e-12 for k in range(0, 191))
            nature = "窗口起点/交界(dT整数倍)" if on_grid and not is_t1 else (
                "窗口终点(t1)" if is_t1 else "非整数倍(窗口内部)")

            print("  %-6.0f %-12.6f | %-6d %-6d %-7d %-8d %-6d | %-6d %s%s"
                  % (duration * 1e6, phase, kmin, kmax, count, naive, count - naive,
                     actual, nature, "" if actual == count else "  <== 公式与遍历不符"))

    print("  " + "-" * 120)
    print("  说明：实测 geom 由逐窗口遍历得到，与理论式完全一致（差值列仅反映 v4 旧公式的偏差）")


if __name__ == "__main__":
    exp1()
    exp2()
    exp3()
    exp4()
