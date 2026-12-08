"""V3.4 汇总：把各轮指标拼成对比表，补算启动电荷积分，写 v34_result.json。

只读 results/runs 与 v34_ledger.json，不修改任何波形或模型。
"""
import json
import os

RUNS = r"D:\PLECS\PLECS_AGENT\results\runs"
OUT = r"D:\PLECS\PLECS_AGENT\results\baseline"
LEDGER = os.path.join(OUT, "v34_ledger.json")
RESULT = os.path.join(OUT, "v34_result.json")


def charge(run, t0=0.0, t1=0.005):
    """0~t1 秒内 |i_L| 的时间积分（安秒），梯形积分。"""
    t, i = run["time"], run["values"][0]
    acc = 0.0

    for k in range(1, len(t)):
        if t[k] > t1:
            break
        if t[k - 1] >= t0:
            acc += 0.5 * (abs(i[k]) + abs(i[k - 1])) * (t[k] - t[k - 1])

    return acc


def main():
    with open(LEDGER, encoding="utf-8") as fh:
        rounds = json.load(fh)["rounds"]

    rows = []

    for r in rounds:
        with open(os.path.join(RUNS, r["run_id"] + ".json"),
                  encoding="utf-8") as fh:
            run = json.load(fh)

        m = r["metrics"]
        rows.append({
            "label": r["label"],
            "run_id": r["run_id"],
            "i_kp": r["i_kp"],
            "i_ki": r["i_ki"],
            "i_peak_startup_a": round(m["i_startup_max_abs_0_200ms"], 6),
            "i_mean_100ms_a": round(m["i_last100ms_mean"], 6),
            "i_rms_100ms_a": round(m["i_last100ms_rms"], 6),
            "i_pp_2ms_a": round(m["i_last2ms_pp"], 6),
            "i_ripple_20k_a": round(m["i_ripple_20k_mean"], 6),
            "v_settle_2pct_ms": (None if m["V_band_settle_filt_s"] is None
                                 else round(m["V_band_settle_filt_s"] * 1e3, 6)),
            "v_rise_10_90_ms": (None if m["V_rise_time_s"] is None
                                else round(m["V_rise_time_s"] * 1e3, 6)),
            "v_overshoot_lp_pct": round(m["V_overshoot_filt_pct"], 6),
            "v_mean_100ms": round(m["V_last100ms_mean"], 6),
            "v_ss_err_mv": round(m["V_last100ms_error_v"] * 1e3, 6),
            "v_pp_100ms_lp": round(m["V_last100ms_filt_pp"], 9),
            "v_pp_2ms": round(m["V_last2ms_pp"], 6),
            "v_ripple_20k": round(m["V_ripple_20k_mean"], 6),
            "i_charge_0_5ms_as": round(charge(run), 6),
        })

    head = ("label", "Kp", "Ki", "i峰(A)", "进带(ms)", "上升(ms)", "超调(%)",
            "V均(V)", "V误差(mV)", "i均(A)", "i纹波(A)", "V纹波(V)",
            "启动电荷(As)")
    fmt = ("%-14s %-10s %-9s %9.3f %9.3f %8.3f %8.4f %10.4f %9.4f "
           "%9.4f %8.4f %8.4f %10.5f")
    hfmt = "%-14s %-10s %-9s %9s %9s %8s %8s %10s %9s %9s %8s %8s %10s"
    print(hfmt % head)

    for r in rows:
        print(fmt % (r["label"], r["i_kp"], r["i_ki"], r["i_peak_startup_a"],
                     r["v_settle_2pct_ms"], r["v_rise_10_90_ms"],
                     r["v_overshoot_lp_pct"], r["v_mean_100ms"],
                     r["v_ss_err_mv"], r["i_mean_100ms_a"],
                     r["i_ripple_20k_a"], r["v_ripple_20k"],
                     r["i_charge_0_5ms_as"]))

    base = next(r for r in rows if r["label"] == "C0_baseline")
    best = next(r for r in rows if r["label"] == "C1_kp_x1.2")

    result = {
        "stage": "V3.4-P1 电流内环 PI 优化",
        "model": "双向DCDC_agent_v3_test",
        "voltage_loop_fixed": {"kp": 0.36895, "ki": 62.79999, "kd": 0,
                              "source": "V3.3-P2 最优 R5，本阶段全程未修改"},
        "sim_settings": {"stop_time_s": 1.0, "max_step": "未指定（模型自身）",
                         "channels": 3,
                         "ch0": "i_L (A)", "ch1": "V_HV (V)",
                         "ch2": "Vm2 低压侧电压 (V)，新增观测通道，未参与评价"},
        "rounds": rows,
        "baseline": base,
        "best": best,
        "improvement_vs_baseline": {
            "i_peak_startup_a": round(best["i_peak_startup_a"]
                                      - base["i_peak_startup_a"], 6),
            "i_peak_startup_pct": round(
                (best["i_peak_startup_a"] / base["i_peak_startup_a"] - 1) * 100, 4),
            "v_settle_ms": round(base["v_settle_2pct_ms"]
                                 - best["v_settle_2pct_ms"], 6),
            "v_settle_pct": round(
                (1 - best["v_settle_2pct_ms"] / base["v_settle_2pct_ms"]) * 100, 4),
            "v_steady_err_mv": round(best["v_ss_err_mv"] - base["v_ss_err_mv"], 6),
            "v_pp_2ms": round(best["v_pp_2ms"] - base["v_pp_2ms"], 6),
            "i_ripple_20k": round(best["i_ripple_20k_a"] - base["i_ripple_20k_a"], 6),
            "i_charge_0_5ms_as": round(
                best["i_charge_0_5ms_as"] - base["i_charge_0_5ms_as"], 6),
        },
        "selection_reason": [
            "C1(Kp×1.2)：启动电流峰值 27.896→26.937 A(−3.4%)，进带 5.875→5.625 ms，"
            "上升时间/超调/稳态误差/纹波全部不劣化 → 胜出",
            "C2(Ki×1.2)：电流峰值 28.184 A(+1.0%)、进带 6.175 ms、上升 2.80 ms，"
            "各项略差于基准 → 淘汰",
            "C3(两者×1.2)：电流峰值 27.208 A(−2.5%)，进带 5.975 ms（略慢 0.1 ms）、"
            "上升 2.80 ms → 次优，次于 C1",
        ],
        "reproducibility": {
            "best_run": "run_20261105_182631_c1d9f8",
            "repro_run": "run_20261105_182807_03fad9",
            "time_axis_identical": True,
            "max_abs_deviation": 0.0,
            "channels_compared": 3,
        },
        "caveats": [
            "无独立 Iref 输出通道，未直接测量电流跟踪误差；电流动态评价基于 iL 与 VHV 实测波形间接推断",
            "±2% 带判定使用 20 kHz 纹波分离后的 50 µs 周期平均（低通）信号；"
            "原始瞬时母线纹波 2.0466 V（3.41%）由电流环/功率级决定，本阶段未改变",
            "本阶段改动为内存生效，未保存模型文件",
            "外部在 18:23:07 保存过实验副本并新增第 3 个输出通道(Out2=Vm2)；"
            "经与前一轮逐点比对，ch0/ch1 完全一致，控制结构未变",
        ],
    }

    with open(RESULT, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    print("\n结果 ->", RESULT, "（%d 轮）" % len(rows))


if __name__ == "__main__":
    main()
