"""V3.3 第二阶段：写入最终调参结果与决策台账（不碰模型、不重跑仿真）。"""
import json
import os

BASE = r"D:\PLECS\PLECS_AGENT\results\baseline"
LEDGER = os.path.join(BASE, "v33p2_ledger.json")
OUT = os.path.join(BASE, "v33p2_result.json")

REASONS = {
    "R0_baseline": {
        "decision": "基准轮（原始参数，不修改）。",
        "diagnosis": "低通分离纹波后：启动无低频超调（低通最大 59.9076 V），"
                     "上升 10-90% 仅 3.5 ms，但从 54 V 到 58.8 V 用了约 58 ms，"
                     "等效拖尾时间常数约 36 ms；末 100 ms 误差仅 -1.48 mV、"
                     "低通峰峰 2 uV，说明不是稳态问题而是末段收敛太慢"
                     "（电压环低频增益/积分作用偏弱）。",
        "action": "整体提高电压环增益：Kp x1.5、Ki x2。",
    },
    "R1_kp1.5_ki2": {
        "decision": "候选 1：Kp 0.295160->0.44274（x1.5），Ki 20.93333->41.86666（x2）。",
        "expect": "拖尾时间常数下降、进带时间减半；风险是比例项抬高初始电流需求。",
        "result": "进带 61.625->20.925 ms（-66%），仍零低频超调（低通最大 59.9959 V），"
                  "稳态误差 -1.02 mV 改善；但 i_L 启动峰值 -24.42->-30.14 A（+24%）。",
        "verdict": "性能改善但引入明显启动电流尖峰，暂列最优、继续隔离变量。",
    },
    "R2_ki2_only": {
        "decision": "候选 2：Kp 回基准 0.29516，Ki 保持 x2（41.86666）。",
        "hypothesis": "速度来自 Ki（积分器推升电流给定），启动电流尖峰来自 Kp x e(0)。",
        "result": "进带 20.675 ms（比 R1 更快），启动峰值回落至 -24.76 A（+1.4%）。",
        "verdict": "假设成立；R2 全面优于 R1，更新最优（Kp 原值 / Ki x2）。",
    },
    "R3_ki4_only": {
        "decision": "候选 3：Kp 保持 0.29516，Ki x4 = 83.73332。",
        "hypothesis": "Ki x2 仍零超调，说明积分增益有余量，继续加倍可再提速。",
        "result": "进带 4.825 ms（-93% vs 基准），但出现低频超调 +0.5596%"
                  "（低通峰值 60.3358 V @约8 ms，约 80 ms 衰回 60 V）；"
                  "i_L 启动峰值 -25.64 A。",
        "verdict": "速度提升巨大，但违反“不允许明显增加超调”约束，不更新最优。",
    },
    "R4_kp1.25_ki4": {
        "decision": "候选 4：Kp 0.29516->0.36895（x1.25）提供比例阻尼，Ki 保持 x4。",
        "hypothesis": "V>60 时比例项立即反向拉低电流给定，可压低超调并稍微提速。",
        "result": "进带 4.525 ms，超调降至 +0.4432%，上升时间 2.65 ms；"
                  "但 i_L 启动峰值升到 -28.28 A（+15.8%）。",
        "verdict": "超调仍非零且电流尖峰最大，未更新最优。",
    },
    "R5_kp1.25_ki3": {
        "decision": "候选 5：Kp 0.36895（x1.25）保留阻尼，Ki 回撤到 x3 = 62.79999。",
        "hypothesis": "略降积分增益换取“零低频超调”，同时保住 5-6 ms 级进带速度。",
        "result": "全程低通电压最大 59.9991 V（始终不越过 60 V，无超调），"
                  "进带 5.875 ms（-90.5% vs 基准），上升时间 2.75 ms，"
                  "末 100 ms 误差 -0.873 mV、趋势 +7.44e-6 V/s、低通峰峰 1 uV，"
                  "纹波 2.0464 V 不变，i_L 启动峰值 -27.90 A（+14.2%），"
                  "末 100 ms 电流 -5.7216 A 与基准一致。",
        "verdict": "在“零低频超调”前提下速度最优、电流尖峰最小，更新最优。",
    },
}

BEST = "R5_kp1.25_ki3"


def main():
    with open(LEDGER, encoding="utf-8") as fh:
        ledger = json.load(fh)

    rounds = ledger["rounds"]

    for r in rounds:
        r["reason"] = REASONS.get(r["label"], {})
        m = r["metrics"]
        r["key_metrics"] = {
            "band_settle_s": m["V_band_settle_filt_s"],
            "rise_10_90_s": m["V_rise_time_s"],
            "overshoot_filt_pct": m["V_overshoot_filt_pct"],
            "v_full_max_filt": m["V_full_max_filt"],
            "steady_mean_v": m["V_last100ms_mean"],
            "steady_error_mv": m["V_last100ms_error_v"] * 1e3,
            "trend_v_per_s": m["V_last100ms_trend_v_per_s"],
            "last100_filt_pp_v": m["V_last100ms_filt_pp"],
            "last2ms_pp_v": m["V_last2ms_pp"],
            "v_ripple_20k": m["V_ripple_20k_mean"],
            "i_startup_min_a": m["i_full_min_raw"],
            "i_last100_mean_a": m["i_last100ms_mean"],
            "i_last2ms_pp_a": m["i_last2ms_pp"],
        }

    base = next(r for r in rounds if r["label"] == "R0_baseline")
    best = next(r for r in rounds if r["label"] == BEST)
    bm, pm = base["metrics"], best["metrics"]

    def d(key, scale=1.0):
        return (pm[key] - bm[key]) * scale

    result = {
        "stage": "V3.3-p2-voltage-loop-tuning",
        "best_label": BEST,
        "best_run_id": best["run_id"],
        "best_pi": {"kp": best["kp"], "ki": best["ki"], "kd": "0（未改动）"},
        "baseline_pi": {"kp": base["kp"], "ki": base["ki"], "kd": "0"},
        "current_loop_pi_fixed": {"kp": "0.046053", "ki": "41.8663", "kd": "0"},
        "rounds": rounds,
        "reproducibility": {
            "run_a": best["run_id"],
            "run_b": "run_20261105_181722_2ec302",
            "time_axis_identical": True,
            "both_channels_identical": True,
            "max_abs_deviation": 0.0,
        },
        "improvement_vs_baseline": {
            "band_settle_ms": [bm["V_band_settle_filt_s"] * 1e3,
                               pm["V_band_settle_filt_s"] * 1e3,
                               d("V_band_settle_filt_s", 1e3)],
            "rise_10_90_ms": [bm["V_rise_time_s"] * 1e3,
                              pm["V_rise_time_s"] * 1e3,
                              d("V_rise_time_s", 1e3)],
            "overshoot_pct": [bm["V_overshoot_filt_pct"],
                              pm["V_overshoot_filt_pct"],
                              d("V_overshoot_filt_pct")],
            "steady_error_mv": [bm["V_last100ms_error_v"] * 1e3,
                                pm["V_last100ms_error_v"] * 1e3,
                                d("V_last100ms_error_v", 1e3)],
            "i_startup_min_a": [bm["i_full_min_raw"], pm["i_full_min_raw"],
                                d("i_full_min_raw")],
            "v_ripple_20k": [bm["V_ripple_20k_mean"], pm["V_ripple_20k_mean"],
                             d("V_ripple_20k_mean")],
            "i_steady_mean_a": [bm["i_last100ms_mean"],
                                pm["i_last100ms_mean"],
                                d("i_last100ms_mean")],
            "note": "[基准, 最优, 变化量]",
        },
    }

    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    ledger["best"] = {"label": BEST, "run_id": best["run_id"],
                      "kp": best["kp"], "ki": best["ki"]}

    with open(LEDGER, "w", encoding="utf-8") as fh:
        json.dump(ledger, fh, ensure_ascii=False, indent=2)

    print("轮次汇总（进带ms / 上升ms / 超调% / 稳态误差mV / i启动峰值A）")
    for r in rounds:
        k = r["key_metrics"]
        print("  %-16s kp=%-9s ki=%-10s %7.3f %6.3f %8.4f %8.3f %9.3f   %s"
              % (r["label"], r["kp"], r["ki"],
                 k["band_settle_s"] * 1e3, k["rise_10_90_s"] * 1e3,
                 k["overshoot_filt_pct"], k["steady_error_mv"],
                 k["i_startup_min_a"], r["run_id"]))
    print()
    print("最优：", BEST, best["run_id"], "kp =", best["kp"], "ki =", best["ki"])
    print("结果 ->", OUT)


if __name__ == "__main__":
    main()
