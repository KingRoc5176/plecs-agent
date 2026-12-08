"""V4.0 实验台账：每轮独立落盘 + 任务汇总 + 全局台账（只追加，不覆盖）。

目录结构：
    results/auto_tuning/<task_id>/round_00.json ... round_NN.json
    results/auto_tuning/<task_id>/summary.json
    results/auto_tuning/<task_id>/summary.md
    results/auto_tuning/ledger.json      ← 所有任务的索引（追加，不删旧任务）
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


class TaskStore:
    """一次整定任务的落盘工具。"""

    def __init__(self, base_dir: Path, task_id: str) -> None:
        self.task_id = task_id
        self.dir = Path(base_dir) / task_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = Path(base_dir) / "ledger.json"

    # --------------------------------------------------
    # 单轮记录
    # --------------------------------------------------

    def round_path(self, index: int) -> Path:
        return self.dir / ("round_%02d.json" % index)

    def save_round(self, record: dict) -> Path:
        target = self.round_path(int(record["round_index"]))
        target.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                          encoding="utf-8")

        return target

    def load_rounds(self) -> list:
        rounds = []

        for path in sorted(self.dir.glob("round_*.json")):
            with path.open(encoding="utf-8") as handle:
                rounds.append(json.load(handle))

        return rounds

    # --------------------------------------------------
    # 任务汇总
    # --------------------------------------------------

    def save_summary(self, summary: dict) -> tuple:
        json_path = self.dir / "summary.json"
        json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                             encoding="utf-8")

        md_path = self.dir / "summary.md"
        md_path.write_text(render_markdown(summary), encoding="utf-8")

        return json_path, md_path

    def append_ledger(self, entry: dict) -> None:
        ledger = {"tasks": []}

        if self.ledger_path.is_file():
            try:
                with self.ledger_path.open(encoding="utf-8") as handle:
                    ledger = json.load(handle)

            except (OSError, ValueError):
                ledger = {"tasks": []}

        tasks = [t for t in ledger.get("tasks", [])
                 if t.get("task_id") != self.task_id]
        tasks.append(entry)
        ledger["tasks"] = tasks

        self.ledger_path.write_text(
            json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def new_task_id(prefix: str = "v40") -> str:
    return "%s_%s" % (prefix, datetime.now().strftime("%Y%m%d_%H%M%S"))


def num(value, digits: int = 4, unit: str = "") -> str:
    """表格用安全格式化。"""

    if value is None:
        return "–"

    try:
        return (("%%.%df" % digits) % float(value)) + unit

    except (TypeError, ValueError):
        return str(value)


def render_markdown(summary: dict) -> str:
    """把汇总 JSON 渲染成实验汇总 Markdown。"""

    goals = summary.get("goals", {})
    final = summary.get("final_metrics") or {}
    obj = summary.get("final_objectives") or {}
    checks = summary.get("final_checks") or {}

    lines = [
        "# V4.0 双闭环 PI 自主整定实验汇总",
        "",
        "- 任务 ID：`%s`" % summary.get("task_id"),
        "- 模型：`%s`" % summary.get("model_name"),
        "- 开始：%s ；结束：%s" % (summary.get("started_at"),
                                  summary.get("finished_at")),
        "- 初始参数（写入后回读确认，%s）：%s"
        % (summary.get("initial_source") or "未标注",
           summary.get("initial_params_text")),
        "- 最终参数（写入后回读确认）：%s" % summary.get("final_params_text"),
        "- 结论：**%s**" % summary.get("verdict"),
        "- 停止原因：%s" % summary.get("stop_reason"),
        "- 候选仿真次数：%s / %s（基准与最终复现不计入）"
        % (summary.get("candidate_sims"), summary.get("max_candidates")),
        "- 短时安全试运行次数：%s" % summary.get("safety_sims"),
        "",
        "## 1. 控制目标 vs 最终实测",
        "",
        "| 项 | 目标 | 最终实测 | 是否满足 |",
        "|---|---|---|---|",
        "| 高压母线 | %.2f V | %s V | %s |"
        % (goals.get("v_ref", 60.0), num(final.get("V_tail_mean"), 4),
           "是" if checks.get("voltage") else "否"),
        "| 低频超调（低通） | ≤ %.1f%% | %s%% | %s |"
        % (goals.get("overshoot_pct_max", 2.0),
           num(obj.get("overshoot_pct"), 4),
           "是" if checks.get("overshoot") else "否"),
        "| 稳态误差 | ≤ %.1f%% | %s%% | %s |"
        % (goals.get("ss_err_pct_max", 1.0), num(obj.get("ss_err_pct"), 4),
           "是" if checks.get("ss_error") else "否"),
        "| 调节时间（进 ±2%% 带并保持） | 尽可能短 | %s ms | – |"
        % num(None if not obj.get("settle_s") else obj["settle_s"] * 1000.0, 3),
        "| 启动电流峰值 | 尽可能低 | %s A | %s |"
        % (num(obj.get("i_peak_a"), 3),
           "是" if checks.get("current") else "否"),
        "| 持续振荡 | 不允许 | %s | %s |"
        % (final.get("oscillation_text", "–"),
           "是" if checks.get("no_oscillation") else "否"),
        "| 低压侧异常 | 不允许 | %s | %s |"
        % (final.get("ch2_text", "–"), "是" if checks.get("low_side") else "否"),
        "",
    ]

    theory = summary.get("theory")

    if theory:
        circuit = theory.get("circuit") or {}
        sources = circuit.get("sources") or {}
        design = theory.get("design_params") or {}
        dv = design.get("voltage") or {}
        di = design.get("current") or {}
        fc = theory.get("crossover_hz") or {}

        lines += [
            "## 1b. 理论 PI 计算（初值来源）",
            "",
            "- 设计穿越频率：电流环 %s Hz，电压环 %s Hz"
            % (num(fc.get("current"), 6), num(fc.get("voltage"), 6)),
            "- 电流内环公式：`%s` → Kp=%s，Ki=%s"
            % ((theory.get("formulas") or {}).get("current", ""),
               num(di.get("kp"), 6), num(di.get("ki"), 6)),
            "- 电压外环公式：`%s` → Kp=%s，Ki=%s"
            % ((theory.get("formulas") or {}).get("voltage", ""),
               num(dv.get("kp"), 6), num(dv.get("ki"), 6)),
            "",
            "| 参数 | 数值 | 来源 |",
            "|---|---|---|",
        ]

        for key, label in (("L", "电感 L (H)"), ("r", "电感 ESR r (Ω)"),
                           ("C", "母线电容 C (F)"), ("R", "负载等效 R (Ω)"),
                           ("v_in", "输入侧 Vin (V)"),
                           ("f_sw", "开关频率 fsw (Hz)")):
            lines.append("| %s | %s | %s |"
                         % (label, num(circuit.get(
                             {"L": "L_h", "r": "r_ohm", "C": "C_f", "R": "R_ohm",
                              "v_in": "v_in_v", "f_sw": "f_sw_hz"}[key]), 6),
                            str(sources.get(key, "–")).replace("|", "/")))

        failed = [c for c in (theory.get("checks") or []) if not c.get("ok")]

        lines += [
            "",
            "- 适用条件检查：%s"
            % ("全部通过" if not failed else
               "未通过 " + "；".join(c.get("name", "") for c in failed)),
            "- 电流环参考电压：plant=%s，V_drive=%s V（∂iL/∂d 的参考电压）"
            % (theory.get("plant", "–"), num(theory.get("drive_voltage_v"), 6)),
            "- 工作模式判定：%s"
            % ((theory.get("topology") or {}).get("mode", "–")),
        ]

        alternate = theory.get("alternate")

        if alternate:
            lines.append("- 对照（另一种参考电压下的电流环）：plant=%s → Kp=%s，Ki=%s"
                         % (alternate.get("plant"),
                            num((alternate.get("current") or {}).get("kp"), 6),
                            num((alternate.get("current") or {}).get("ki"), 6)))

        conditions = theory.get("apply_conditions") or {}

        if conditions:
            lines.append("- 公式适用条件（代码固化，见 "
                         "agent/optimizer/pi_calculator.py）：")

            for key in ("shared", "current", "voltage"):
                for item in conditions.get(key) or []:
                    lines.append("  - %s" % item)

            if conditions.get("plant"):
                lines.append("  - %s" % conditions["plant"])

        for note in theory.get("warnings") or []:
            lines.append("- 注意：%s" % note)

        lines.append("")

    lines += [
        "## 2. 每轮参数与性能",
        "",
        "| 轮次 | 类型 | 电压Kp | 电压Ki | 电流Kp | 电流Ki | 启动\\|iL\\|(A) | "
        "调节(ms) | 超调(%) | 稳态Err(%) | 可行 | 备注 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    for row in summary.get("rounds", []):
        settle = row.get("settle_s")
        lines.append(
            "| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |"
            % (row.get("round_index"), row.get("kind"),
               num(row.get("v_kp"), 6), num(row.get("v_ki"), 6),
               num(row.get("i_kp"), 6), num(row.get("i_ki"), 6),
               num(row.get("i_peak_a"), 3),
               num(None if settle is None else settle * 1000.0, 3),
               num(row.get("overshoot_pct"), 3),
               num(row.get("ss_err_pct"), 4),
               "是" if row.get("feasible") else "否",
               (row.get("note") or "–").replace("|", "/"))
        )

    lines += ["", "## 3. 决策链（每轮 Agent 分析 → 下一轮策略）", ""]

    for row in summary.get("rounds", []):

        if row.get("kind") == "safety":
            continue

        lines.append("### 第 %s 轮（%s）→ run `%s`"
                     % (row.get("round_index"), row.get("kind"),
                        row.get("run_id")))

        if row.get("agent_analysis"):
            lines.append("- **Agent 判断**：%s" % row["agent_analysis"])
        if row.get("agent_strategy"):
            lines.append("- **调整策略**：%s" % row["agent_strategy"])
        if row.get("numeric_hint"):
            lines.append("- 数值辅助建议：%s" % row["numeric_hint"])
        if row.get("guard_note"):
            lines.append("- 约束检查：%s" % row["guard_note"])
        if row.get("note"):
            lines.append("- 备注：%s" % row["note"])

        lines.append("")

    lines += ["## 4. 结论与限制", ""]
    lines += ["- " + item for item in summary.get("conclusions", [])]
    lines.append("")

    return "\n".join(lines)

