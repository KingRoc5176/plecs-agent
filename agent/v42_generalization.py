"""V4.2 多工况泛化验证运行器（不重构 V1~V4.1，只编排既有能力）。

每个工况严格按下面顺序执行，任何一步失败就停下来并尽可能恢复基准：

    1. 记录基准快照（PI + 电路 + 工况开关），并确认与 V4.1 基准一致；
    2. 写入新工况（set_component_parameters）→ **逐个回读校验**；
    3. 用真实仿真建立新工作点（拿到 run_id，供理论计算读 Vin/Vout）；
    4. 调用 V4.1 引擎：读电路 → 理论 PI → 写入回读 → 分阶段安全检查 →
       基准仿真 → DeepSeek 按真实波形迭代（≤5 次候选）→ 最终复现；
    5. 恢复基准工况（写回快照值）→ **逐个回读校验**；
    6. 落盘 case_meta.json（模型 SHA256、工况改动、回读、工作点、恢复结果）。

用法：
    python -m agent.v42_generalization --case A
    python -m agent.v42_generalization --case C --dry-run   # 只做结构/工况核实

本模块**不会** save / 覆盖 .plecs 文件，也不删除任何历史 run 与 V4.1 结果。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from pathlib import Path

from .agent_loop import TranscriptLogger
from .config import PROJECT_ROOT, AgentConfig, ConfigError
from .llm_client import LLMClient
from .mcp_client import MCPToolError
from .optimizer import ExperimentMemory, parse_goal
from .optimizer.model_reader import read_operating_point
from .plecs.install_paths import install_dirs
from .tuning.bridge import BridgeError, PlecsBridge
from .tuning.engine import AutoTuner, TunerError, TunerSettings
from .tuning.metrics import Goals
from .tuning.params import ParamSet

MODEL = "双向DCDC_agent_v3_test"

# 模型文件路径不再写死盘符：PLECS_INSTALL_DIR 有值时用它的第一个目录，
# 否则沿用老路径 D:\PLECS4.7.5（与原来逐字一致）
_DEFAULT_INSTALL = (install_dirs() or (Path(r"D:\PLECS4.7.5"),))[0]
MODEL_FILE = str(
    _DEFAULT_INSTALL / "projects" / "双向DCDC_agent_v3_test.plecs")
CTRL_V = "%s/Continuous PID\nController1" % MODEL
CTRL_I = "%s/Continuous PID\nController" % MODEL
BATTERY = "%s/Li-ion\nRC Model" % MODEL

V42_DIR = PROJECT_ROOT / "results" / "v42_generalization"

# 基准实验状态 = V4.1 结束时的内存状态（PI 取 V4.1 final，电路取原始模型值）
# 注意：Li-ion RC Model 的参数是**表达式文本**（引用模型初始化命令里的变量），
# 所以快照/恢复按字符串比较，不能按数值比较。
BASELINE = {
    "%s/R4" % MODEL: {"R": 30.0},
    BATTERY: {"n_series": "n_series"},
    CTRL_V: {"kp": 0.664448, "ki": 31.416, "kd": 0.0},
    CTRL_I: {"kp": 0.0627708, "ki": 5.70644, "kd": 0.0},
}

# 每个工况只记录/恢复这些“工况相关”参数（PI 另算）
WATCH = [
    ("%s/R4" % MODEL, ("R",)),
    ("%s/R5" % MODEL, ("R",)),
    ("%s/R1" % MODEL, ("R",)),
    ("%s/R2" % MODEL, ("R",)),
    ("%s/R3" % MODEL, ("R",)),
    ("%s/L1" % MODEL, ("L",)),
    ("%s/C1" % MODEL, ("C",)),
    ("%s/C2" % MODEL, ("C",)),
    (BATTERY, ("n_series", "soc_init", "pack_cap", "n_parallel", "R_contact")),
    ("%s/Step" % MODEL, ("Time", "Before", "After")),
    ("%s/Constant" % MODEL, ("Value",)),
    ("%s/Constant1" % MODEL, ("Value",)),
    ("%s/Manual Switch" % MODEL, ("SwitchState",)),
    ("%s/S2" % MODEL, ("s",)),
    ("%s/S3" % MODEL, ("s",)),
    ("%s/S4" % MODEL, ("s",)),
    ("%s/S5" % MODEL, ("s",)),
    ("%s/Gain" % MODEL, ("K",)),
    ("%s/Triangular Wave" % MODEL, ("f",)),
]

CASES = {
    "A": {
        "task_id": "v42_A_load20",
        "label": "A 负载变化：母线负载 R4 30Ω → 20Ω",
        "goal": "请将当前双向DCDC的高压母线稳定在60V，超调不超过2%，"
                "稳态误差不超过1%，尽可能缩短调节时间",
        "changes": [
            {"path": "%s/R4" % MODEL, "params": {"R": 20.0}},
        ],
        "plant": "vin",
        "expect": "负载电流增大约 1.5 倍，母线仍应为 60V（升压电流增大）",
    },
    "B": {
        "task_id": "v42_B_vin18",
        "label": "B 输入电压变化：低压侧电池串数 6.4 → 5.49（目标 Vl≈18V）",
        "goal": "请将当前双向DCDC的高压母线稳定在60V，超调不超过2%，"
                "稳态误差不超过1%，尽可能缩短调节时间",
        "changes": [
            {"path": "%s/R4" % MODEL, "params": {"R": 30.0}},
            {  # 低压侧唯一能量源是 Li-ion RC Model，只能通过串数改变其端电压；
               # 5.49 由 (6.4, 21.549V) 与 (5.23, 17.001V) 两点线性插值反解得到
                "path": BATTERY, "params": {"n_series": 5.49},
            },
        ],
        "plant": "vin",
        "expect": "低压侧稳态电压由 ~21.5V 降到 ~18V，母线仍为 60V（升压比增大）",
    },
    "C": {
        "task_id": "v42_C_buck_charge",
        "label": "C 降压/反向功率：抬高母线外部源，令电池转为充电（buck）",
        "goal": "请将当前双向DCDC的高压母线稳定在60V，超调不超过2%，"
                "稳态误差不超过1%，尽可能缩短调节时间",
        "changes": [
            {"path": "%s/R4" % MODEL, "params": {"R": 30.0}},
            {"path": BATTERY, "params": {"n_series": 6.4}},
            {"path": "%s/Step" % MODEL, "params": {"Time": 3, "Before": 80,
                                                   "After": 80}},
        ],
        "plant": "vout",
        "expect": "外部源抬高后外环输出变负，iL 由负转正（电池充电、功率反向）",
    },
}


def model_sha256(path: str = MODEL_FILE) -> str:
    digest = hashlib.sha256()

    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)

    return digest.hexdigest().upper()


async def snapshot(bridge: PlecsBridge, log) -> dict:
    """读取当前内存中的电路参数 / 工况开关 / PI（只读）。"""

    data = {}

    for path, keys in WATCH:
        values = await bridge.get_component(path)
        data[path] = {k: values.get(k) for k in keys}

    for path in (CTRL_V, CTRL_I):
        values = await bridge.get_component(path)
        data[path] = {k: values.get(k) for k in ("kp", "ki", "kd")}

    log.info("  快照（%d 个元件）：" % len(data))

    for path, values in data.items():
        log.info("    %-26s %s" % (path.split("/")[-1].replace("\n", " "),
                                   json.dumps(values, ensure_ascii=False)))
    return data


def diff_snapshot(before: dict, after: dict) -> dict:
    """只比较 after 里出现的键；返回 {path.key: [旧, 新]}。"""

    out = {}

    for path, values in after.items():
        base = before.get(path) or {}

        for key, value in values.items():
            old = base.get(key)

            if isinstance(old, (int, float)) and isinstance(value, (int, float)):
                if abs(float(old) - float(value)) > 1e-9 * max(1.0, abs(float(old))):
                    out["%s.%s" % (path, key)] = [old, value]
            elif old != value:
                out["%s.%s" % (path, key)] = [old, value]

    return out


def _matches(want, got) -> bool:
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return abs(float(got) - float(want)) <= 1e-9 * max(1.0, abs(float(want)))

    return str(got) == str(want)


async def apply_changes(bridge: PlecsBridge, changes: list, log) -> dict:
    """写入工况改动，逐个回读校验；任一项不一致就抛异常停止。"""

    report = []

    for change in changes:
        path, params = change["path"], change["params"]
        text = await bridge.call("set_component_parameters", {
            "component_path": path, "parameters": params})
        readback = await bridge.get_component(path)
        problems = []

        for key, want in params.items():
            got = readback.get(key)

            if not _matches(want, got):
                problems.append("%s 期望 %r 实际 %r" % (key, want, got))

        report.append({"path": path, "requested": params,
                       "readback": {k: readback.get(k) for k in params},
                       "verified": not problems, "problems": problems,
                       "raw": text[:300]})
        log.info("  写入 %-24s %s → 回读 %s（%s）"
                 % (path.split("/")[-1].replace("\n", " "),
                    json.dumps(params, ensure_ascii=False),
                    json.dumps(report[-1]["readback"], ensure_ascii=False),
                    "通过" if not problems else "失败：" + "；".join(problems)))

        if problems:
            raise BridgeError("工况写入回读不一致：%s" % "；".join(problems))

    return report


async def restore(bridge: PlecsBridge, target: dict, log) -> dict:
    """把 target 里的参数写回，并逐个回读核对。"""

    log.rule("[恢复] 写回基准工况并回读核对")
    written = []

    for path, values in target.items():
        if not values:
            continue

        text = await bridge.call("set_component_parameters", {
            "component_path": path, "parameters": values})
        written.append({"path": path, "written": values, "raw": text[:200]})

    now = await snapshot(bridge, log)
    diff = diff_snapshot(target, now)

    for path, values in target.items():
        log.info("  %-26s 目标 %s 实际 %s"
                 % (path.split("/")[-1].replace("\n", " "),
                    json.dumps(values, ensure_ascii=False),
                    json.dumps(now.get(path), ensure_ascii=False)))

    if diff:
        log.info("  [恢复失败] 仍有 %d 项不一致：%s"
                 % (len(diff), json.dumps(diff, ensure_ascii=False)))
    else:
        log.info("  恢复完成：全部 %d 项与基准一致" % len(target))

    return {"ok": not diff, "diff": diff, "written": written, "readback": now}


def build_goals(goal_text: str) -> Goals:
    spec = parse_goal(goal_text)

    def pick(value, default):
        return default if value is None else value

    return Goals(
        v_ref=pick(spec.v_ref, 60.0),
        band=pick(spec.band_pct, 2.0) / 100.0,
        overshoot_pct_max=pick(spec.overshoot_pct_max, 2.0),
        ss_err_pct_max=pick(spec.ss_err_pct_max, 1.0),
        settle_max_s=spec.settle_max_s,
        i_peak_max_a=spec.i_peak_max_a,
    )


async def run_case(name: str, max_candidates: int, min_rounds: int,
                   op_stop_s: float, dry_run: bool,
                   fc_i_hz: float, fc_v_hz: float) -> int:
    case = CASES[name]
    task_id = case["task_id"]
    case_dir = V42_DIR / task_id
    case_dir.mkdir(parents=True, exist_ok=True)

    log = TranscriptLogger(file_path=PROJECT_ROOT / "agent" / "logs"
                           / ("v42_%s.log" % task_id))
    config = AgentConfig.from_env()
    bridge = PlecsBridge(config, MODEL, PROJECT_ROOT / "results" / "runs", log)

    meta = {
        "case": name,
        "task_id": task_id,
        "label": case["label"],
        "goal_text": case["goal"],
        "plant": case["plant"],
        "expectation": case["expect"],
        "model": MODEL,
        "model_file": MODEL_FILE,
        "model_sha256": model_sha256(),
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "requested_changes": case["changes"],
        "design": {"fc_i_hz": fc_i_hz, "fc_v_hz": fc_v_hz},
        "passed": False,
    }

    base = None
    code = 0

    try:
        log.rule("V4.2 %s：%s" % (name, case["label"]))
        log.info("模型 SHA256 : %s" % meta["model_sha256"])
        log.info(config.describe())
        await bridge.connect()

        log.rule("[1] 基准快照（当前内存状态，只读）")
        base = await snapshot(bridge, log)
        meta["baseline_snapshot"] = base

        subset = {path: {k: (base.get(path) or {}).get(k) for k in want}
                  for path, want in BASELINE.items()}
        diff0 = diff_snapshot(BASELINE, subset)
        meta["baseline_matches_v41"] = not diff0
        log.info("  与 V4.1 基准一致：%s%s"
                 % (not diff0,
                    "" if not diff0 else " 差异=%s"
                    % json.dumps(diff0, ensure_ascii=False)))

        log.rule("[2] 写入工况（含逐项回读校验）")
        meta["condition"] = await apply_changes(bridge, case["changes"], log)
        meta["case_snapshot"] = await snapshot(bridge, log)
        meta["condition_diff"] = diff_snapshot(base, meta["case_snapshot"])

        runs_dir = PROJECT_ROOT / "results" / "runs"
        log.rule("[3] 真实仿真建立新工作点（%.2f s）" % op_stop_s)
        sim = await bridge.simulate(stop_time_s=op_stop_s)
        op = read_operating_point(runs_dir, sim["run_id"])

        if op is None:
            raise BridgeError("无法从 run %s 读取工作点" % sim["run_id"])

        meta["operating_point"] = {
            "run_id": sim["run_id"],
            "v_in": op.v_in, "v_out": op.v_out, "i_l": op.i_l,
            "r_equivalent": op.r_equivalent,
        }
        log.info("  工作点 run_id=%s  Vin=%.4f V  Vout=%.4f V  iL=%.4f A  "
                 "实测等效 R=%s"
                 % (sim["run_id"], op.v_in, op.v_out, op.i_l,
                    "n/a" if op.r_equivalent is None
                    else "%.3f Ω" % op.r_equivalent))

        if dry_run:
            log.info("  --dry-run：只做工况核实，不进入整定。")
            return 0

        memory = ExperimentMemory(V42_DIR / "experiment_memory.jsonl")
        log.info("  实验记忆（本工况独立）：%s（已有 %d 条）"
                 % (memory.path, len(memory.for_model(MODEL))))

        settings = TunerSettings(
            project_root=PROJECT_ROOT,
            model_name=MODEL,
            model_file=MODEL_FILE,
            ctrl_voltage=CTRL_V,
            ctrl_current=CTRL_I,
            runs_dir=runs_dir,
            base_dir=V42_DIR,
            task_id=task_id,
            goals=build_goals(case["goal"]),
            initial=ParamSet(1.0, 1.0, 1.0, 1.0),
            full_stop_s=1.0,
            max_candidates=max_candidates,
            min_rounds=min_rounds,
            reload_model=False,      # 关键：不重载，保留内存中的工况改动
            use_theory=True,
            fc_i_hz=fc_i_hz,
            fc_v_hz=fc_v_hz,
            vin_v=None,              # 用新工况的真实工作点
            theory_components={"load": "R4"},
            op_run_id=sim["run_id"],
            plant=case["plant"],
            memory_path=memory.path,
            goal_text=case["goal"],
        )

        log.rule("[4] 复用 V4.1 引擎做本工况自主整定")
        with LLMClient(api_key=config.api_key, base_url=config.base_url,
                       model=config.model, temperature=config.temperature,
                       timeout_s=config.llm_timeout_s) as llm:
            tuner = AutoTuner(settings, config, llm, log)
            summary = await tuner.run()

        meta["verdict"] = summary["verdict"]
        meta["stop_reason"] = summary["stop_reason"]
        meta["initial_source"] = summary["initial_source"]
        meta["initial_params_text"] = summary["initial_params_text"]
        meta["final_params_text"] = summary["final_params_text"]
        meta["candidate_sims"] = summary["candidate_sims"]
        meta["safety_sims"] = summary["safety_sims"]
        meta["theory"] = summary.get("theory")
        meta["topology"] = summary.get("topology")
        meta["theory_plant"] = summary.get("theory_plant")
        meta["final_metrics"] = summary.get("final_metrics")
        meta["final_objectives"] = summary.get("final_objectives")
        meta["final_checks"] = summary.get("final_checks")
        meta["summary_path"] = str(case_dir / "summary.json")
        meta["passed"] = bool(summary["final_checks"]) and all(
            summary["final_checks"].values())

    except (TunerError, BridgeError, MCPToolError, ConfigError) as exc:
        log.info("[中止] %s" % exc)
        meta["aborted"] = str(exc)
        meta["passed"] = False
        code = 5

    finally:
        try:
            if base is not None:
                report = await restore(bridge, base, log)
                meta["restore"] = report

                if not report["ok"]:
                    meta["passed"] = False
                    code = code or 5

        except Exception as exc:                                 # noqa: BLE001
            log.info("[恢复异常] %r" % (exc,))
            meta["restore"] = {"ok": False, "error": repr(exc)}
            meta["passed"] = False
            code = code or 5

        await bridge.close()
        meta["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (case_dir / "case_meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info("\n[case_meta] %s" % (case_dir / "case_meta.json"))
        log.info("[日志文件] %s" % log.file_path)
        log.close()

    return code


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                        # noqa: BLE001
            pass

    parser = argparse.ArgumentParser(prog="python -m agent.v42_generalization")
    parser.add_argument("--case", choices=sorted(CASES), required=True)
    parser.add_argument("--max-candidates", type=int, default=5)
    parser.add_argument("--min-rounds", type=int, default=1)
    parser.add_argument("--op-stop", type=float, default=0.4)
    parser.add_argument("--dry-run", action="store_true",
                        help="只做工况写入/回读/工作点核实，不进入整定")
    parser.add_argument("--fc-i", type=float, default=700.0,
                        help="电流环设计穿越频率（Hz）。V4.2 工况下 RHP 零点下移，"
                             "fc_i 必须满足 2*fc_i < f_RHP，故从 V4.1 的 1000 Hz "
                             "下调到 700 Hz")
    parser.add_argument("--fc-v", type=float, default=100.0,
                        help="电压环设计穿越频率（Hz）")
    args = parser.parse_args()

    return asyncio.run(run_case(args.case, args.max_candidates,
                                args.min_rounds, args.op_stop, args.dry_run,
                                args.fc_i, args.fc_v))


if __name__ == "__main__":
    raise SystemExit(main())
