"""V4.2 工况 C（反向功率 / 降压充电）分析：只用真实仿真数据 + 已验证的公式族。

做四件事：
1. 从真实 run 的稳态窗口读取 iL / Vbus / Vl 均值（时间加权），并用符号判定功率流向；
2. 用功率平衡核算（外部源、母线负载、电池）交叉验证功率方向，而不是看电压大小；
3. 用已验证的 pi_calculator 算「电流内环」在降压/充电方向的初值：
   plant=vout（V_drive = 母线电压），并同时给出 plant=vin 作对照；
4. 明确记录「电压外环固化公式不适用」的原因与缺失的模型信息（不套用、不伪造）。

输出：results/v42_generalization/v42_C_buck_charge/buck_analysis.json（+ 打印）

只读：不写 PLECS 模型，不删除任何 run。
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent.optimizer.pi_calculator import design_from_numbers

RUN_ID = "run_20261105_202347_58fe23"        # 80V 外部源 + 60V 目标 + 30Ω 负载
RUNS = Path("results/runs")
OUT = Path("results/v42_generalization/v42_C_buck_charge/buck_analysis.json")

L, R_SERIES, C_BUS, R_LOAD = 220e-6, 0.02, 470e-6, 30.0
V_AUX, R_AUX = 80.0, 5.0                      # 外部扰动/供电支路（Step=80V 串 R5=5Ω）
FC_I, FC_V, F_SW = 700.0, 100.0, 20000.0


def tail_means(run: dict, t0: float, t1: float) -> list:
    """按时间区间做梯形积分均值（与 MCP analyze_waveform 口径一致）。"""

    time = run["time"]
    values = run["values"] if isinstance(run["values"], list) else [run["values"]]
    means = []

    for series in values:
        acc = 0.0
        span = 0.0

        for k in range(1, len(time)):
            ta, tb = time[k - 1], time[k]

            if tb <= t0 or ta >= t1:
                continue

            d_t = tb - ta
            acc += 0.5 * (series[k] + series[k - 1]) * d_t
            span += d_t

        means.append(acc / span if span else float("nan"))

    return means


def main() -> int:
    run = json.loads((RUNS / (RUN_ID + ".json")).read_text(encoding="utf-8"))
    t_end = run["time"][-1]
    i_l, v_bus, v_lv = tail_means(run, t_end - 0.1, t_end)

    p_aux = (V_AUX - v_bus) / R_AUX * v_bus
    p_load = v_bus ** 2 / R_LOAD
    p_batt = v_lv * i_l
    p_loss_l = i_l ** 2 * R_SERIES

    buck = design_from_numbers(L=L, r=R_SERIES, C=C_BUS, R=R_LOAD,
                               v_in=v_lv, v_out=v_bus, f_sw=F_SW,
                               fc_i=FC_I, fc_v=FC_V, plant="vout")
    boost = design_from_numbers(L=L, r=R_SERIES, C=C_BUS, R=R_LOAD,
                                v_in=v_lv, v_out=v_bus, f_sw=F_SW,
                                fc_i=FC_I, fc_v=FC_V, plant="vin")

    data = {
        "run_id": RUN_ID,
        "steady_window_s": [round(t_end - 0.1, 6), round(t_end, 6)],
        "measured": {
            "i_l_mean_a": i_l, "v_bus_mean_v": v_bus, "v_lv_mean_v": v_lv,
            "power_flow": ("HV→LV（电池充电，buck/反向）" if i_l > 0
                           else "LV→HV（电池放电，boost）"),
        },
        "power_balance_w": {
            "aux_source_in": p_aux, "load_r4": p_load,
            "battery_charging": p_batt, "inductor_r_loss": p_loss_l,
            "balance_error_pct": (p_aux - p_load - p_batt - p_loss_l)
                                 / p_aux * 100.0,
        },
        "theory_current_loop_buck": {
            "plant": "vout", "v_drive_v": buck.drive_voltage_v,
            "kp_i": buck.kp_i, "ki_i": buck.ki_i,
            "apply_conditions": [c.as_dict() if hasattr(c, "as_dict") else str(c)
                                 for c in buck.apply_conditions],
        },
        "theory_current_loop_boost_for_compare": {
            "plant": "vin", "v_drive_v": boost.drive_voltage_v,
            "kp_i": boost.kp_i, "ki_i": boost.ki_i,
        },
        "theory_voltage_loop": {
            "kp_v": buck.kp_v, "ki_v": buck.ki_v,
            "note": "Kp_v=2*pi*fc_v*C、Ki_v=Kp_v/(R*C) 对应「母线电容经阻性负载放电」"
                    "的一阶对象；本工况母线被 80V/5Ω 外部源钳位、变换器变为负载，"
                    "该对象不成立，故 Ki_v 不可信、不得直接套用。",
        },
        "missing_model_info": [
            "母线节点真实小信号对象：C1(串 R1=0.3Ω) ∥ R4 ∥ 外部源(80V,5Ω) ∥ 变换器电流沉",
            "充电方向的功率器件损耗与死区（模型无死区，互补 PWM 由非门生成）",
            "电池作为负载的小信号阻抗（Li-ion RC Model 的 SOC 相关内阻/极化支路）",
            "引擎的工作模式判定只看 |Vout/Vin|，无法识别功率反向（本工况实测 iL>0）",
        ],
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    print("iL=%.3f A  Vbus=%.3f V  Vl=%.3f V → %s"
          % (i_l, v_bus, v_lv, data["measured"]["power_flow"]))
    print("功率：外部源 %.1f W，负载 %.1f W，电池充电 %.1f W，电感损耗 %.1f W，误差 %.2f%%"
          % (p_aux, p_load, p_batt, p_loss_l,
             data["power_balance_w"]["balance_error_pct"]))
    print("电流环(buck, plant=vout)：V_drive=%.3f V  Kp_i=%.6f  Ki_i=%.6f"
          % (buck.drive_voltage_v, buck.kp_i, buck.ki_i))
    print("电流环(boost, plant=vin 对照)：V_drive=%.3f V  Kp_i=%.6f  Ki_i=%.6f"
          % (boost.drive_voltage_v, boost.kp_i, boost.ki_i))
    print("电压环：Kp_v=%.6f Ki_v=%.6f（模型不适用，仅记录）" % (buck.kp_v, buck.ki_v))
    print("written", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
