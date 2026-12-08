"""实验记忆（V4.1）：每次整定的关键信息持久化，重启后仍可读。

为什么需要它：任务要求 Agent 脱离对话上下文独立运行，因此「做过什么、结果如何、
为什么那样调」必须落在磁盘上，而不是留在聊天记录里。

存储形式：一行一条实验的 JSONL（追加写，便于人工检查与增量读取）
    results/auto_tuning/experiment_memory.jsonl

一条记录包含（任务第四节的字段全覆盖）：
    model_name / topology            模型名与拓扑判定
    circuit                          L/r/C/R/Vin/Vout/fsw + 每个参数的来源
    theory                           理论计算参数 + 穿越频率 + 电流环参考电压
    initial_params                   本轮起始参数（= 理论值）
    rounds[]                         每轮：参数、指标、Agent 分析/策略/决策来源
    final_params                     最终写入并回读确认的参数
    success / verdict                是否达标与结论文本

读取入口：
    ExperimentMemory(path).load()                       全部历史
    ExperimentMemory(path).for_model("双层...")          同一模型的历史
    ExperimentMemory(path).prior_context("模型名")        给 LLM 的精简记忆
    ExperimentMemory(path).warm_start(circuit, ...)     按电路指纹找可复用的初值（V8.1）

V8.1 新增「电路指纹」：为什么不能用 model_name 做 warm start 的依据——
同一模型改个 L 或换个负载，名字不变但 PI 已不适用；反过来同一电路存成
两个文件名，PI 其实通用。所以指纹只由「决定 PI 是否还适用」的电路量算：
L / r / C / R / Vin / Vout / fsw + 拓扑模式，七项缺一项就不给指纹。

命令行：
    python -m agent.optimizer.memory --model 双向DCDC_agent_v3_test
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
import time
from pathlib import Path

SCHEMA = 1

DEFAULT_MEMORY_PATH = (Path(__file__).resolve().parent.parent.parent
                       / "results" / "auto_tuning" / "experiment_memory.jsonl")

# 参与指纹计算的电路量：这七项决定小信号模型，也就决定 PI 是否还适用
FINGERPRINT_FIELDS = ("L_h", "r_ohm", "C_f", "R_ohm", "v_in_v", "v_out_v",
                      "f_sw_hz")


def topology_mode(topology) -> str:
    """兼容 topology 的两种存法（dict 带 mode / 纯字符串）。"""

    if isinstance(topology, dict):
        mode = topology.get("mode")

    elif isinstance(topology, str):
        mode = topology

    else:
        mode = None

    return str(mode) if mode else "unknown"


def circuit_fingerprint(circuit, topology=None) -> str | None:
    """把「决定 PI 是否还适用」的电路量压成稳定指纹。

    返回 None 表示证据不足（电路参数缺失/非有限值），调用方**必须**把 None
    当作「不可 warm start」，而不是按模型名猜一个。数值用 %.9g 归一化，
    避免浮点末位抖动把同一电路算成两个指纹。
    """

    if not isinstance(circuit, dict):
        return None

    parts = []

    for key in FINGERPRINT_FIELDS:
        value = circuit.get(key)

        if value is None:
            return None

        try:
            number = float(value)

        except (TypeError, ValueError):
            return None

        if not math.isfinite(number):
            return None

        parts.append("%s=%.9g" % (key, number))

    parts.append("mode=%s" % topology_mode(topology))

    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]


def entry_fingerprint(entry: dict) -> str | None:
    """取一条记忆的指纹；V8.1 之前的老条目按当时记录的电路现场算。"""

    if not isinstance(entry, dict):
        return None

    stored = entry.get("circuit_fingerprint")

    if isinstance(stored, str) and stored:
        return stored

    return circuit_fingerprint(entry.get("circuit"), entry.get("topology"))


def _quad_params(params) -> dict | None:
    """从记忆里的 final_params 读回四元组；缺项/非正数/非有限一律返回 None。"""

    if not isinstance(params, dict):
        return None

    try:
        values = {
            "voltage": {"kp": float(params["voltage"]["kp"]),
                        "ki": float(params["voltage"]["ki"])},
            "current": {"kp": float(params["current"]["kp"]),
                        "ki": float(params["current"]["ki"])},
        }

    except (KeyError, TypeError, ValueError):
        return None

    for group in values.values():
        for value in group.values():
            if not math.isfinite(value) or value <= 0.0:
                return None

    return values


def _round_entry(record: dict) -> dict:
    """把台账里的一轮记录压成记忆需要的字段（保留 Agent 的理由）。"""

    params = record.get("params_after") or {}
    return {
        "round_index": record.get("round_index"),
        "kind": record.get("kind"),
        "timestamp": record.get("timestamp"),
        "params": {
            "voltage": (params.get("voltage") or {}),
            "current": (params.get("current") or {}),
        },
        "feasible": record.get("feasible"),
        "violations": record.get("violations") or [],
        "aborts": record.get("aborts") or [],
        "objectives": record.get("objectives") or {},
        "run_id": record.get("run_id"),
        "decision_source": record.get("decision_source"),
        "agent_analysis": record.get("agent_analysis") or "",
        "agent_strategy": record.get("agent_strategy") or "",
        "agent_expected": record.get("agent_expected") or "",
        "note": record.get("note") or "",
    }


def entry_from_summary(summary: dict, *, task_dir=None) -> dict:
    """把一次整定的 summary.json 转成一条记忆（字段固定、便于长期比对）。"""

    theory = summary.get("theory") or {}
    goals = summary.get("goals") or {}
    final_obj = summary.get("final_objectives") or {}
    final_metrics = summary.get("final_metrics") or {}
    circuit = theory.get("circuit") or {}
    checks = summary.get("final_checks") or {}
    topology = (summary.get("topology") or circuit.get("topology")
                or {"mode": "unknown", "basis": "未做理论计算"})

    return {
        "schema": SCHEMA,
        "task_id": summary.get("task_id"),
        "timestamp": summary.get("finished_at") or time.strftime(
            "%Y-%m-%d %H:%M:%S"),
        "started_at": summary.get("started_at"),
        "model_name": summary.get("model_name"),
        "model_file": summary.get("model_file"),
        "topology": topology,
        # V8.1：warm start 的唯一依据。电路参数不全时为 None（明确表示
        # 「这条记录不能用于复用」，比按模型名复用安全得多）。
        "circuit_fingerprint": circuit_fingerprint(circuit, topology),
        "goals": goals,
        "circuit": {
            "L_h": circuit.get("L_h"),
            "r_ohm": circuit.get("r_ohm"),
            "C_f": circuit.get("C_f"),
            "R_ohm": circuit.get("R_ohm"),
            "v_in_v": circuit.get("v_in_v"),
            "v_out_v": circuit.get("v_out_v"),
            "f_sw_hz": circuit.get("f_sw_hz"),
            "sources": circuit.get("sources") or {},
        },
        "theory": {
            "params": theory.get("design_params"),
            "crossover_hz": theory.get("crossover_hz"),
            "plant": theory.get("plant"),
            "drive_voltage_v": theory.get("drive_voltage_v"),
            "critical_ok": theory.get("critical_ok"),
        },
        "initial_params": summary.get("initial_params"),
        "initial_source": summary.get("initial_source"),
        "rounds": [_round_entry(r) for r in (summary.get("rounds") or [])],
        "final_params": summary.get("final_params"),
        "final_objectives": final_obj,
        "final_metrics_core": {
            "V_tail_mean": final_metrics.get("V_tail_mean"),
            "V_tail_error_pct": final_metrics.get("V_tail_error_pct"),
            "i_abs_max": final_metrics.get("i_abs_max"),
            "V_ripple_20k_mean": final_metrics.get("V_ripple_20k_mean"),
            "oscillating": (final_metrics.get("oscillation") or {})
            .get("oscillating"),
        },
        "success": bool(checks) and all(bool(v) for v in checks.values()),
        "final_checks": checks,
        "verdict": summary.get("verdict"),
        "stop_reason": summary.get("stop_reason"),
        "candidate_sims": summary.get("candidate_sims"),
        "task_dir": None if task_dir is None else str(task_dir),
    }



class ExperimentMemory:
    """JSONL 形式的实验记忆：追加写、可重读、按任务 ID 去重更新。"""

    def __init__(self, path=None) -> None:
        self.path = Path(path or DEFAULT_MEMORY_PATH)

    # ---- 读 ----

    def load(self) -> list:
        """读取全部记忆（坏行跳过，不抛异常）。"""

        if not self.path.is_file():
            return []

        entries: list = []

        with self.path.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()

                if not line:
                    continue

                try:
                    item = json.loads(line)

                except ValueError:
                    continue

                if isinstance(item, dict):
                    entries.append(item)

        return entries

    def for_model(self, model_name: str | None, limit: int | None = None) -> list:
        """同一模型的历史实验（按时间倒序，最新在前）。"""

        items = [e for e in self.load()
                 if model_name is None or e.get("model_name") == model_name]
        items.sort(key=lambda e: (e.get("timestamp") or ""), reverse=True)

        return items[:limit] if limit else items

    def for_circuit(self, fingerprint: str | None,
                    limit: int | None = None) -> list:
        """同一电路指纹的历史实验（按时间倒序，最新在前）。

        指纹为空时返回空列表 —— 没有证据就不给候选，绝不退化成「按模型名
        找一份凑合用」。
        """

        if not fingerprint:
            return []

        items = [e for e in self.load()
                 if entry_fingerprint(e) == fingerprint]
        items.sort(key=lambda e: (e.get("timestamp") or ""), reverse=True)

        return items[:limit] if limit else items

    def stats(self) -> dict:
        items = self.load()

        return {
            "file": str(self.path),
            "exists": self.path.is_file(),
            "count": len(items),
            "success": sum(1 for e in items if e.get("success")),
            "models": sorted({e.get("model_name") for e in items
                              if e.get("model_name")}),
        }

    # ---- 写 ----

    def remember(self, summary: dict, *, task_dir=None) -> dict:
        """由一次整定的 summary 生成记忆并落盘（同 task_id 则覆盖旧条目）。"""

        entry = entry_from_summary(summary, task_dir=task_dir)
        self.append(entry)

        return entry

    def append(self, entry: dict) -> Path:
        """追加一条记忆；已存在相同 task_id 时用新条目替换（避免重复）。"""

        entry.setdefault("schema", SCHEMA)
        entry.setdefault("timestamp", time.strftime("%Y-%m-%d %H:%M:%S"))

        items = [e for e in self.load()
                 if e.get("task_id") != entry.get("task_id")]
        items.append(entry)

        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".jsonl.tmp")

        with tmp.open("w", encoding="utf-8") as handle:
            for item in items:
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")

        tmp.replace(self.path)

        return self.path

    # ---- 给 Agent 的记忆上下文 ----

    def prior_context(self, model_name: str | None, limit: int = 3) -> dict:
        """把同一模型的历史实验压缩成 Prompt 可用的上下文（含 Agent 历史理由）。"""

        items = self.for_model(model_name, limit)

        if not items:
            return {"available": False,
                    "note": "该模型还没有历史实验记忆，本轮是首次整定"}

        rows = []

        for entry in items:
            rounds = entry.get("rounds") or []
            notes = [(r.get("agent_strategy") or r.get("agent_analysis") or "")
                     for r in rounds if r.get("kind") == "candidate"]
            rows.append({
                "task_id": entry.get("task_id"),
                "finished_at": entry.get("timestamp"),
                "topology": (entry.get("topology") or {}).get("mode"),
                "theory_params": (entry.get("theory") or {}).get("params"),
                "final_params": entry.get("final_params"),
                "objectives": entry.get("final_objectives"),
                "success": entry.get("success"),
                "candidate_rounds": len([r for r in rounds
                                         if r.get("kind") == "candidate"]),
                "agent_reasons": [n for n in notes if n][:3],
                "verdict": entry.get("verdict"),
            })

        return {
            "available": True,
            "count": len(rows),
            "note": "同一模型的历史整定结果（仅供方向参考，不能直接照抄参数："
                    "电路或负载可能已变）",
            "entries": rows,
        }

    def warm_start(self, circuit, topology=None, *, goals=None,
                   model_name: str | None = None, limit: int = 5) -> dict:
        """按电路指纹找可直接作为起始参数的历史最优 PI（V8.1）。

        硬约束（任一不满足就不给候选）：
          1. 指纹必须算得出来（七项电路量齐全）且与历史条目一致；
          2. 历史条目必须是 success=True（达标过才值得复用）；
          3. final_params 必须是四个有限正数。

        排序：同 model_name 优先 → 组内按最终调节时间升序（都达标时，
        调节时间最短的那组最可能是个好起点）。

        本方法只返回**事实与候选**，不替调用方做决定。指纹相同只说明
        「电路没变」，不说明「这次的控制目标没变」，所以调用方必须再用
        完整窗口仿真复核，才能把候选当结论。
        """

        fp = circuit_fingerprint(circuit, topology)

        if fp is None:
            return {"available": False, "fingerprint": None, "matched": 0,
                    "candidates": [],
                    "reason": ("电路参数不完整（%s 至少一项缺失或非有限值），"
                               "算不出指纹，不做 warm start"
                               % "/".join(FINGERPRINT_FIELDS))}

        entries = self.for_circuit(fp)
        v_ref = None

        if isinstance(goals, dict) and goals.get("v_ref") is not None:
            try:
                v_ref = float(goals["v_ref"])

            except (TypeError, ValueError):
                v_ref = None

        candidates: list = []
        skipped = {"not_success": 0, "bad_params": 0}

        for entry in entries:
            params = _quad_params(entry.get("final_params"))

            if params is None:
                skipped["bad_params"] += 1
                continue

            if not entry.get("success"):
                skipped["not_success"] += 1
                continue

            old_goals = entry.get("goals") or {}
            old_ref = old_goals.get("v_ref")
            delta_pct = None

            if v_ref and isinstance(old_ref, (int, float)) and old_ref:
                delta_pct = (abs(v_ref - float(old_ref))
                             / abs(float(old_ref)) * 100.0)

            candidates.append({
                "task_id": entry.get("task_id"),
                "timestamp": entry.get("timestamp"),
                "model_name": entry.get("model_name"),
                "same_model": (bool(model_name)
                               and entry.get("model_name") == model_name),
                "params": params,
                "objectives": entry.get("final_objectives") or {},
                "goals": old_goals,
                "v_ref_delta_pct": (None if delta_pct is None
                                    else round(delta_pct, 4)),
                "candidate_rounds": len([r for r in (entry.get("rounds") or [])
                                         if r.get("kind") == "candidate"]),
                "verdict": entry.get("verdict"),
            })

        if not candidates:

            if not entries:
                return {"available": False, "fingerprint": fp, "matched": 0,
                        "candidates": [],
                        "reason": ("指纹 %s 没有任何历史记录（该电路首次整定）"
                                   % fp)}

            return {"available": False, "fingerprint": fp,
                    "matched": len(entries), "candidates": [],
                    "reason": ("指纹 %s 命中 %d 条历史记录，但没有一条同时满足"
                               "「已达标 + 参数可读」（未达标 %d 条、参数不可读"
                               " %d 条）"
                               % (fp, len(entries), skipped["not_success"],
                                  skipped["bad_params"]))}

        def _settle(row) -> float:
            value = (row["objectives"] or {}).get("settle_s")

            return float("inf") if value is None else float(value)

        candidates.sort(key=_settle)                       # 组内：调节时间升序
        candidates.sort(key=lambda r: 0 if r["same_model"] else 1)
        chosen = candidates[0]
        settle = _settle(chosen)

        return {
            "available": True,
            "fingerprint": fp,
            "matched": len(entries),
            "candidates": candidates[:limit],
            "chosen_task_id": chosen["task_id"],
            "reason": ("指纹 %s 命中 %d 条已达标记录，首选 task %s（%s，"
                       "历史调节时间 %s ms）"
                       % (fp, len(candidates), chosen["task_id"],
                          "同模型" if chosen["same_model"] else "同电路异名",
                          "不可用" if not math.isfinite(settle)
                          else "%.3f" % (settle * 1000.0))),
            "note": ("候选只是起始参数：指纹相同只说明电路没变，不说明控制目标"
                     "没变，必须用完整窗口仿真复核后才能采用"),
        }


    # ---- 渲染 ----

    def render_table(self, model_name: str | None = None, limit: int = 20) -> list:
        """人读表格（命令行 / 日志）。"""

        items = self.for_model(model_name, limit)

        if not items:
            return ["（%s 里没有历史实验记录）" % self.path]

        lines = ["%s（共 %d 条）" % (self.path, len(items))]

        for entry in items:
            final = entry.get("final_params") or {}
            volt = final.get("voltage") or {}
            cur = final.get("current") or {}
            obj = entry.get("final_objectives") or {}
            lines.append(
                "- %s ｜ %s ｜ %s ｜ %s\n    电压 Kp=%s Ki=%s ｜ 电流 Kp=%s Ki=%s\n"
                "    调节时间=%s ms ｜ 超调=%s%% ｜ 稳态误差=%s%% ｜ 结论=%s"
                % (entry.get("timestamp"), entry.get("task_id"),
                   entry.get("model_name"),
                   (entry.get("topology") or {}).get("mode", "?"),
                   volt.get("kp"), volt.get("ki"), cur.get("kp"), cur.get("ki"),
                   _fmt(obj.get("settle_s"), 1000.0),
                   _fmt(obj.get("overshoot_pct")), _fmt(obj.get("ss_err_pct")),
                   "成功" if entry.get("success") else "未达标"))

        return lines


def _fmt(value, scale: float = 1.0) -> str:
    if value is None:
        return "-"

    try:
        return "%.3f" % (float(value) * scale)

    except (TypeError, ValueError):
        return "-"


def _main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m agent.optimizer.memory",
        description="查看历史整定记忆（重启后仍可读）")
    parser.add_argument("--model", default=None, help="只看某个模型")
    parser.add_argument("--limit", type=int, default=20, help="最多显示条数")
    parser.add_argument("--path", default=None, help="记忆文件路径")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    memory = ExperimentMemory(args.path)

    if args.json:
        print(json.dumps({"stats": memory.stats(),
                          "entries": memory.for_model(args.model, args.limit)},
                         ensure_ascii=False, indent=1))
        return 0

    for line in memory.render_table(args.model, args.limit):
        print(line)

    print("")
    print(json.dumps(memory.stats(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                       # noqa: BLE001
            pass

    raise SystemExit(_main())

