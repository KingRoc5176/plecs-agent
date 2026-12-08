"""V3.3 第一阶段：1 s 基准仿真 + 双通道指标 + PI 快照校验（不写模型文件）。

用法：python agent/logs/v33_baseline_1s.py
说明：
  1) 只通过 MCP Server 的 simulate_model（新 stop_time_s 参数）触发一次 1 s 仿真；
  2) 只读回 PI 参数与模型参数，不调用 plecs.set、不调用 plecs.save；
  3) 指标写入 results/baseline/v33_baseline_1s.json。
"""
import hashlib
import inspect
import json
import os
import socket
import sys
import xmlrpc.client
from datetime import datetime

sys.path.insert(0, r"D:\PLECS\PLECS_AGENT\server")

import mcp_server  # noqa: E402

MODEL = "双向DCDC_agent_v3_test"
ORIG = r"D:\PLECS\projects\双向DCDC.plecs"
COPY = r"D:\PLECS\projects\双向DCDC_agent_v3_test.plecs"
OUT_DIR = r"D:\PLECS\PLECS_AGENT\results\baseline"
OUT_JSON = os.path.join(OUT_DIR, "v33_baseline_1s.json")
LOG = r"D:\PLECS\PLECS_AGENT\agent\logs\v33_baseline_1s.log"

STOP_TIME_S = 1.0
V_REF = 60.0
BAND = 0.02
FSW = 20000.0
PID_PATHS = (
    "Continuous PID\nController",
    "Continuous PID\nController1",
)

socket.setdefaulttimeout(600)
proxy = xmlrpc.client.ServerProxy("http://localhost:1080", allow_none=True)

_log_lines = []


def log(*args):
    line = " ".join(str(a) for a in args)
    print(line, flush=True)
    _log_lines.append(line)


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest().upper()


def snapshot():
    """只读快照：PI 参数 + 关键模型参数。"""
    snap = {"pid": {}, "model": {}}

    for comp in PID_PATHS:
        try:
            snap["pid"][comp] = proxy.plecs.get(f"{MODEL}/{comp}")
        except Exception as exc:
            snap["pid"][comp] = f"读取失败 {type(exc).__name__}: {exc}"

    raw = proxy.plecs.get(MODEL)
    keys = ("StartTime", "TimeSpan", "MaxStep", "Solver", "Refine", "RelTol")

    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) == 2 and item[0] in keys:
                snap["model"][item[0]] = item[1]

    return snap


def tw_stats(t, v):
    """时间加权（梯形积分）平均值与 RMS。"""
    acc = 0.0
    acc_sq = 0.0

    for i in range(1, len(t)):
        dt = t[i] - t[i - 1]
        if dt <= 0:
            continue
        acc += (v[i] + v[i - 1]) * 0.5 * dt
        acc_sq += (v[i] ** 2 + v[i - 1] ** 2) * 0.5 * dt

    duration = t[-1] - t[0]

    return acc / duration, (acc_sq / duration) ** 0.5


def cycle_ripple(t, v, fsw):
    """按开关周期分桶求纹波（max-min），返回统计量。"""
    if len(t) < 3:
        return None

    period = 1.0 / fsw
    buckets = {}

    for ti, vi in zip(t, v):
        key = int((ti - t[0]) / period)
        buckets.setdefault(key, []).append(vi)

    ripples = [max(b) - min(b) for b in buckets.values() if len(b) >= 2]

    if not ripples:
        return None

    return {
        "cycles": len(ripples),
        "mean": sum(ripples) / len(ripples),
        "max": max(ripples),
        "min": min(ripples),
    }


def block_stats(t, v, win_s, fsw):
    """取最后 win_s 秒窗口的指标。"""
    start_t = t[-1] - win_s
    pairs = [(ti, vi) for ti, vi in zip(t, v) if ti >= start_t]
    wt = [p[0] for p in pairs]
    wv = [p[1] for p in pairs]

    tw_mean, tw_rms = tw_stats(wt, wv)

    return {
        "window_s": win_s,
        "t_start_s": wt[0],
        "t_end_s": wt[-1],
        "samples": len(wt),
        "mean_arith": sum(wv) / len(wv),
        "mean_time_weighted": tw_mean,
        "rms_time_weighted": tw_rms,
        "max": max(wv),
        "min": min(wv),
        "pp": max(wv) - min(wv),
        "ripple": cycle_ripple(wt, wv, fsw),
    }


def band_stats(t, v, ref, rel_band):
    """母线电压进入/离开 ±rel_band 容差带的时间。"""
    lo = ref * (1.0 - rel_band)
    hi = ref * (1.0 + rel_band)

    first_in = next((ti for ti, vi in zip(t, v) if lo <= vi <= hi), None)

    last_out = None
    for ti, vi in zip(t, v):
        if not (lo <= vi <= hi):
            last_out = ti

    if last_out is None:
        stay_after = t[0]
    else:
        idx = t.index(last_out)
        stay_after = t[idx + 1] if idx + 1 < len(t) else None

    return {
        "band_v": [lo, hi],
        "first_entry_s": first_in,
        "last_exit_s": last_out,
        "stay_after_s": stay_after,
    }


def trend_slope(t, v):
    """最小二乘斜率（单位/秒），用于判断是否仍有趋势性变化。"""
    n = len(t)
    mean_t = sum(t) / n
    mean_v = sum(v) / n
    num = sum((ti - mean_t) * (vi - mean_v) for ti, vi in zip(t, v))
    den = sum((ti - mean_t) ** 2 for ti in t)

    return num / den if den > 0 else 0.0


def main():
    log("=" * 72)
    log("V3.3 第一阶段 1 s 基准仿真开始：", datetime.now().isoformat(timespec="seconds"))
    log("=" * 72)
    log("[0] simulate_model 签名：", inspect.signature(mcp_server.simulate_model))

    files_before = {ORIG: sha256(ORIG), COPY: sha256(COPY)}
    pre = snapshot()
    log("[1] 仿真前快照：", json.dumps(pre, ensure_ascii=False))

    log("[2] 调用 simulate_model(model_name=%r, stop_time_s=%.1f)"
        % (MODEL, STOP_TIME_S))
    report = mcp_server.simulate_model(MODEL, stop_time_s=STOP_TIME_S)
    log("---- 工具返回 ----")
    log(report)
    log("------------------")

    sim = mcp_server.latest_simulation

    if sim is None:
        log("!! latest_simulation 为空，终止")
        return 3

    post = snapshot()
    files_after = {ORIG: sha256(ORIG), COPY: sha256(COPY)}
    log("[3] 仿真后快照：", json.dumps(post, ensure_ascii=False))

    t = sim["time"]
    channels = sim["values"]

    checks = {
        "pi_and_model_params_unchanged": pre == post,
        "orig_model_sha256_unchanged": files_before[ORIG] == files_after[ORIG],
        "copy_file_sha256_unchanged": files_before[COPY] == files_after[COPY],
        "time_start_is_zero": abs(t[0]) < 1e-12,
        "time_end_reached_stop_time": abs(t[-1] - STOP_TIME_S) < 1e-6,
        "channel_count_is_2": len(channels) == 2,
        "both_channels_have_data": all(len(c) == len(t) for c in channels),
        "time_strictly_increasing": all(
            t[i + 1] > t[i] for i in range(len(t) - 1)
        ),
    }

    log("[4] 时间范围：%.6f s ～ %.6f s，采样点数 %d，通道数 %d"
        % (t[0], t[-1], len(t), len(channels)))
    log("    原模型 SHA256 前：", files_before[ORIG])
    log("    原模型 SHA256 后：", files_after[ORIG])
    log("    副本 SHA256 前：", files_before[COPY])
    log("    副本 SHA256 后：", files_after[COPY])

    metrics = {}

    for idx, name in ((0, "i_L"), (1, "V_HV")):
        v = channels[idx]
        metrics[name] = {
            "channel_index": idx,
            "full_max": max(v),
            "full_min": min(v),
            "full_pp": max(v) - min(v),
            "last_100ms": block_stats(t, v, 0.1, FSW),
            "last_2ms": block_stats(t, v, 0.002, FSW),
        }

    v_hv = channels[1]
    band = band_stats(t, v_hv, V_REF, BAND)
    tail = [(ti, vi) for ti, vi in zip(t, v_hv) if ti >= t[-1] - 0.1]
    tail_t = [p[0] for p in tail]
    tail_v = [p[1] for p in tail]
    half = len(tail) // 2
    first_half = sum(tail_v[:half]) / half
    second_half = sum(tail_v[half:]) / (len(tail_v) - half)

    mean_100 = metrics["V_HV"]["last_100ms"]["mean_time_weighted"]
    v_max = max(v_hv)

    metrics["V_HV"].update({
        "reference_v": V_REF,
        "steady_state_error_v": mean_100 - V_REF,
        "steady_state_error_pct": (mean_100 - V_REF) / V_REF * 100.0,
        "v_max_0_1s": v_max,
        "startup_overshoot_v": v_max - V_REF,
        "startup_overshoot_pct": (v_max - V_REF) / V_REF * 100.0,
        "band_low_v": band["band_v"][0],
        "band_high_v": band["band_v"][1],
        "band_first_entry_s": band["first_entry_s"],
        "band_last_exit_s": band["last_exit_s"],
        "band_stay_after_s": band["stay_after_s"],
        "tail_100ms_slope_v_per_s": trend_slope(tail_t, tail_v),
        "tail_first50ms_mean_v": first_half,
        "tail_last50ms_mean_v": second_half,
        "tail_drift_50ms_v": second_half - first_half,
    })

    log("[5] 指标：")
    log(json.dumps(metrics, ensure_ascii=False, indent=2))

    run_id = sim.get("source_run_id")
    archive = os.path.join(
        r"D:\PLECS\PLECS_AGENT\results\runs", f"{run_id}.json"
    )

    result = {
        "stage": "V3.3-1s-baseline",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "run_id": run_id,
        "model_name": sim.get("model_name"),
        "model_file": COPY,
        "stop_time_s": STOP_TIME_S,
        "time_start_s": t[0],
        "time_end_s": t[-1],
        "sample_count": len(t),
        "channel_count": len(channels),
        "channels": [
            {"index": 0, "name": "i_L", "meaning": "电感电流",
             "unit": "A", "source": "Am1 -> Out1"},
            {"index": 1, "name": "V_HV", "meaning": "高压母线电压",
             "unit": "V", "source": "Vm2 -> Out2"},
        ],
        "switching_frequency_hz": FSW,
        "reference_v": V_REF,
        "pi_snapshot_before": pre,
        "pi_snapshot_after": post,
        "checks": checks,
        "metrics": metrics,
        "data_archive": archive,
        "latest_json": r"D:\PLECS\PLECS_AGENT\results\latest_simulation.json",
    }

    os.makedirs(OUT_DIR, exist_ok=True)

    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    log("[6] 基准指标已写入：", OUT_JSON)
    log("[7] 校验结果：", json.dumps(checks, ensure_ascii=False))

    return 0 if all(checks.values()) else 4


if __name__ == "__main__":
    try:
        exit_code = main()
    except Exception as exc:
        log(f"!! 异常终止：{type(exc).__name__}: {exc}")
        exit_code = 1
    finally:
        with open(LOG, "w", encoding="utf-8") as fh:
            fh.write("\n".join(_log_lines) + "\n")

    print("日志文件：", LOG)
    sys.exit(exit_code)


