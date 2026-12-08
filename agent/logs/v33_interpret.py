"""V3.3：为基准结果补充指标解释（不改动仿真数据文件本身）。"""
import json
from datetime import datetime

BASE = r"D:\PLECS\PLECS_AGENT\results\baseline\v33_baseline_1s.json"

base = json.load(open(BASE, encoding="utf-8"))
sup = base["supplementary"]
v = base["metrics"]["V_HV"]

v["v_max_occurrence_s"] = sup["v_max_time_s"]
v["startup_overshoot_interpretation"] = (
    "0~1 s 最大值 61.4214 V 出现在 t=1.000000 s，属于稳态纹波的上峰值，"
    "不是启动超调。启动段（前 50 ms）最大值仅 59.6717 V（-0.55%），"
    "母线电压自下方单调逼近 60 V，无超调。"
)
v["startup_overshoot_true_pct"] = sup["v_max_within_first_50ms_pct"]

base["interpretation"] = {
    "stability": (
        "不能仅凭最后 2 ms 判定稳定：0.2~0.3 s 平均 59.9816 V、"
        "0.5~0.6 s 平均 60.0249 V、0.9~1.0 s 平均 60.0258 V，"
        "后两段相差 0.0009 V；最后 100 ms 最小二乘斜率 -0.0064 V/s，"
        "前后 50 ms 均值差 0.00027 V，说明母线电压已进入稳态。"
    ),
    "band_criterion": (
        "母线电压瞬时纹波峰峰值约 2.05 V（约 3.4%），"
        "最后 100 ms 有 12.51% 的采样点高于 61.2 V（+2% 带），"
        "因此 ±2% 判据按瞬时值无法满足，最后一次越界发生在 1.000000 s。"
        "若用最后 100 ms 平均值衡量，稳态误差仅 -0.0015 V（-0.0025%）。"
    ),
    "current_sign": (
        "通道 0 电感电流全程为负（稳态约 -5.72 A），"
        "对应本模型电流正方向定义（放电/充电方向相反），本阶段未改动。"
    ),
    "model_timespan": (
        "两个 .plecs 文件里 TimeSpan 均为 0.1，"
        "但 PLECS 运行时内存中该模型 TimeSpan=1（未保存的 GUI 改动）。"
        "本次 1 s 仿真不依赖它，由 SolverOpts.TimeSpan 显式覆盖。"
    ),
}

base["interpreted_at"] = datetime.now().isoformat(timespec="seconds")

with open(BASE, "w", encoding="utf-8") as fh:
    json.dump(base, fh, ensure_ascii=False, indent=2)

print("已补充解释：", BASE)
print("keys:", list(base.keys()))
