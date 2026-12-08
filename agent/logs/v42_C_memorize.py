"""把 C 工况（功率反向 / 降压充电）作为一条「负面知识」写入 V4.2 的记忆与台账。

为什么单独写：C 工况**没有**进入整定（引擎按规则拒绝套用 Boost 公式族），
因此不会由 engine.run() 自动产生 memory / ledger 记录。但"这条路走不通、
缺哪个模型"本身就是必须留给下一次的知识，否则下次还会重犯。

本脚本只做三件事：
    1. 用 A 工况的记忆条目做模板（保证字段与 schema 完全一致）；
    2. 覆盖成 C 的实测数值（全部来自 buck_analysis.json / case_meta.json，不手填）；
    3. 追加到 V4.2 的 experiment_memory.jsonl 与 ledger.json，并回读校验。

运行：
    python agent/logs/v42_C_memorize.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent.optimizer.memory import ExperimentMemory            # noqa: E402

OUT = ROOT / "results" / "v42_generalization"
BUCK = OUT / "v42_C_buck_charge"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                      # noqa: BLE001
            pass

    memory = ExperimentMemory(OUT / "experiment_memory.jsonl")
    entries = memory.load()

    if not entries:
        print("[失败] 记忆文件为空，无法取得模板")
        return 1

    template = next((e for e in entries if e.get("task_id") == "v42_A_load20"), None)

    if template is None:
        print("[失败] 找不到 v42_A_load20 模板条目")
        return 1

    case = json.loads((BUCK / "case_meta.json").read_text(encoding="utf-8"))
    ana = json.loads((BUCK / "buck_analysis.json").read_text(encoding="utf-8"))

    measured = ana["measured"]
    buck_loop = ana["theory_current_loop_buck"]
    boost_loop = ana["theory_current_loop_boost_for_compare"]
    volt_loop = ana["theory_voltage_loop"]
    v_bus = measured["v_bus_mean_v"]
    v_lv = measured["v_lv_mean_v"]

    entry = json.loads(json.dumps(template))                   # 深拷贝
    entry.update({
        "task_id": "v42_C_buck_charge",
        "timestamp": case.get("finished_at"),
        "started_at": case.get("started_at"),
        "topology": {
            "mode": "buck_charge（功率反向）",
            "basis": "实测 iL=+%.3f A > 0（电池充电）、VHV=%.3f V、功率平衡误差 %.2f%%；"
                     "电压比 Vbus/Vl=%.3f>1 会把该工况误判成 boost_ccm"
                     % (measured["i_l_mean_a"], v_bus,
                        ana["power_balance_w"]["balance_error_pct"], v_bus / v_lv),
            "ratio": round(v_bus / v_lv, 6),
        },
        "circuit": {
            "L_h": 220e-6,
            "r_ohm": 0.02,
            "C_f": 470e-6,
            "R_ohm": 30.0,
            "v_in_v": round(v_lv, 6),
            "v_out_v": round(v_bus, 6),
            "f_sw_hz": 20000.0,
            "sources": {"aux_source_v": 80.0, "aux_source_r_ohm": 5.0},
        },
        "theory": {
            "params": {
                "voltage": {"kp": volt_loop["kp_v"], "ki": volt_loop["ki_v"]},
                "current": {"kp": buck_loop["kp_i"], "ki": buck_loop["ki_i"]},
            },
            "crossover_hz": {"current": 700.0, "voltage": 100.0},
            "plant": "vout",
            "drive_voltage_v": round(v_bus, 6),
            "critical_ok": False,
            "voltage_loop_note": volt_loop["note"],
            "boost_for_compare": {
                "plant": "vin",
                "kp_i": boost_loop["kp_i"],
                "ki_i": boost_loop["ki_i"],
                "ratio_to_buck": round(boost_loop["kp_i"] / buck_loop["kp_i"], 4),
            },
        },
        "initial_params": {
            "voltage": {"kp": volt_loop["kp_v"], "ki": volt_loop["ki_v"], "kd": 0.0},
            "current": {"kp": buck_loop["kp_i"], "ki": buck_loop["ki_i"], "kd": 0.0},
        },
        "initial_source": "仅电流环可算（plant=vout）；电压环拒绝套用 Boost 公式",
        "rounds": [
            {
                "round_index": 0,
                "kind": "theory",
                "timestamp": case.get("finished_at"),
                "params": {
                    "voltage": {"kp": volt_loop["kp_v"], "ki": volt_loop["ki_v"]},
                    "current": {"kp": buck_loop["kp_i"], "ki": buck_loop["ki_i"]},
                },
                "feasible": False,
                "violations": [],
                "aborts": ["电压环小信号对象不成立（母线被 80V/5Ω 外部源钳位）"],
                "objectives": {},
                "run_id": ana["run_id"],
                "decision_source": "适用条件检查",
                "agent_analysis": "Ki_v=Kp_v/(R*C) 对应「母线电容经阻性负载放电」的一阶对象；"
                                  "本工况母线被外部源钳位、变换器变成负载，该对象不成立",
                "agent_strategy": "拒绝套用，只保留电流环初值，并列出缺失的模型信息",
                "agent_expected": "若强行套用 Boost 电压环参数，理论上会得到偏大的积分增益",
                "note": "工况 C 未进入闭环整定（0 次候选仿真）",
            },
        ],
        "final_params": None,
        "final_objectives": {},
        "final_metrics_core": {
            "V_tail_mean": round(v_bus, 6),
            "V_tail_error_pct": round((v_bus / 60.0 - 1.0) * 100.0, 6),
            "i_abs_max": round(abs(measured["i_l_mean_a"]), 6),
            "V_ripple_20k_mean": None,
            "oscillating": False,
        },
        "success": False,
        "final_checks": {},
        "verdict": "不通过（未整定）：功率反向工况下 Boost 公式族的电压环对象不成立，"
                   "按规则拒绝套用；已给出 buck 电流环初值 Kp_i=%.6f/Ki_i=%.5f 与缺失模型清单"
                   % (buck_loop["kp_i"], buck_loop["ki_i"]),
        "stop_reason": "缺少「母线被外部源钳位」的电压环小信号对象，拒绝用错误对象整定",
        "candidate_sims": 0,
        "task_dir": str(BUCK),
    })

    memory.append(entry)
    print("[写入] 记忆条目 v42_C_buck_charge → %s" % memory.path)

    ledger_path = OUT / "ledger.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    tasks = [t for t in ledger.get("tasks") or []
             if t.get("task_id") != entry["task_id"]]
    tasks.append({
        "task_id": entry["task_id"],
        "finished_at": entry["timestamp"],
        "verdict": entry["verdict"],
        "final_params_text": "未整定（电压环拒绝套用）；电流环理论值 Kp=%.6f/Ki=%.5f"
                             % (buck_loop["kp_i"], buck_loop["ki_i"]),
        "candidate_sims": 0,
        "success": False,
        "dir": str(BUCK),
    })
    ledger_path.write_text(json.dumps({"tasks": tasks}, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    print("[写入] 台账 → %s（%d 条任务）" % (ledger_path, len(tasks)))

    # ---- 回读校验（写入返回码不算证据，必须重新读盘）----
    back = [e for e in memory.load() if e.get("task_id") == entry["task_id"]]

    if len(back) != 1:
        print("[失败] 回读条数异常：%d" % len(back))
        return 1

    got = back[0]
    checks = {
        "schema 一致": got.get("schema") == entry["schema"],
        "success=False": got.get("success") is False,
        "candidate_sims=0": got.get("candidate_sims") == 0,
        "plant=vout": (got.get("theory") or {}).get("plant") == "vout",
        "kp_i 一致": ((got.get("theory") or {}).get("params") or {})
        .get("current", {}).get("kp") == buck_loop["kp_i"],
        "台账含 C": any(t.get("task_id") == entry["task_id"] for t in tasks),
    }

    for name, ok in checks.items():
        print("  [%s] %s" % ("OK" if ok else "FAIL", name))

    all_items = memory.load()
    print("")
    print("记忆总数：%d ｜ 成功 %d ｜ 未达标 %d"
          % (len(all_items), sum(1 for e in all_items if e.get("success")),
             sum(1 for e in all_items if not e.get("success"))))
    print("")
    for line in memory.render_table(limit=5):
        print(line)

    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
