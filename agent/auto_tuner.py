"""V4.x 自主整定 CLI：python -m agent.auto_tuner

流程与验收对齐：
    0. 解析控制目标（--goal，agent/optimizer/goal_parser.py，确定性、不调 LLM）；
    1. 检查 MCP / LLM / 环境 + 读取实验记忆（agent/optimizer/memory.py）；
    2. 重载模型（close → load → get）；
    3. 理论 PI 计算：读取模型真实电路参数（L/r/C/R/Vin/fsw），按公式
       Kp=2πfc·X、Ki=Kp·X 算出两组 PI，写入并回读确认
       （公式与检查在 agent/optimizer/pi_calculator.py，--no-theory 时回到 1/1/1/1）；
    4. 静态安全检查 + 分阶段试运行；
    5. 自主整定（LLM 决策 + 控制知识 context.knowledge + 数值约束）；
    6. 写入历史最优 → 完整复现；
    7. summary.json / summary.md / ledger.json 落盘 + 实验记忆追加。

一句话用法：
    python -m agent.auto_tuner --goal "请将当前双向DCDC的高压母线稳定在60V，自动完成双闭环PI整定"

默认不保存模型文件（本 CLI 没有 save 路径）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from .agent_loop import TranscriptLogger
from .config import AgentConfig, ConfigError, PROJECT_ROOT
from .llm_client import LLMClient, LLMError
from .mcp_client import MCPToolError
from .optimizer import ExperimentMemory, parse_goal
from .plecs.install_paths import install_dirs
from .tuning.bridge import BridgeError
from .tuning.engine import AutoTuner, TunerError, TunerSettings
from .tuning.metrics import Goals
from .tuning.params import GuardError, ParamSet
from .tuning.records import new_task_id

DEFAULT_MODEL = "双向DCDC_agent_v3_test"

# 模型文件路径不再写死盘符：PLECS_INSTALL_DIR 有值时用它的第一个目录，
# 否则沿用老路径 D:\PLECS4.7.5（与原来逐字一致）
_DEFAULT_INSTALL = (install_dirs() or (Path(r"D:\PLECS4.7.5"),))[0]
DEFAULT_MODEL_FILE = str(
    _DEFAULT_INSTALL / "projects" / "双向DCDC_agent_v3_test.plecs")

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_TOOL = 3
EXIT_ABORTED = 5


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent.auto_tuner",
        description="V4.0 双闭环 PI 自主整定（真实 PLECS：理论公式给初值，"
                    "DeepSeek 按真实波形迭代）",
    )
    parser.add_argument("--task-id", default=None,
                        help="任务 ID（默认 v40_<时间戳>）")
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help="PLECS 内部模型名")
    parser.add_argument("--model-file", default=DEFAULT_MODEL_FILE,
                        help="磁盘模型文件（仅用于 close→load 重载）")
    parser.add_argument("--max-candidates", type=int, default=20,
                        help="候选仿真次数上限（不含基准与最终复现）")
    parser.add_argument("--full-stop", type=float, default=1.0,
                        help="完整仿真时长（s）")
    parser.add_argument("--min-rounds", type=int, default=3,
                        help="判定达标后至少完成的候选轮数")
    parser.add_argument("--no-reload", action="store_true",
                        help="跳过 close→load 重载（不推荐）")
    parser.add_argument("--max-step", type=float, default=None,
                        help="覆盖仿真 MaxStep（s），默认用模型自身设置")
    parser.add_argument("--safety-only", action="store_true",
                        help="只做重载 + 1/1/0 写入回读 + 静态检查 + 分阶段试运行")
    parser.add_argument("--settle-max", type=float, default=None,
                        help="调节时间硬目标（ms）；不填则只作为软目标")
    parser.add_argument("--i-peak-max", type=float, default=None,
                        help="启动电流峰值硬目标（A）；不填则只作为软目标")
    parser.add_argument("--overshoot-max", type=float, default=None,
                        help="低频超调上限（%%）；不填时由 --goal 解析或默认 2")
    parser.add_argument("--ss-err-max", type=float, default=None,
                        help="稳态误差上限（%%）；不填时由 --goal 解析或默认 1")
    parser.add_argument("--v-ref", type=float, default=None,
                        help="母线电压参考（V）；不填时由 --goal 解析或默认 60")
    parser.add_argument("--band", type=float, default=None,
                        help="稳定判定带（%%，默认 2）")
    parser.add_argument("--start-kp-ki", default=None,
                        help="起始参数 \"vkp,vki,ikp,iki\"；省略则用理论计算值"
                             "（--no-theory 时为 1,1,1,1）")
    parser.add_argument("--no-theory", action="store_true",
                        help="关闭理论 PI 计算阶段（回到 1/1/0 起点）")
    parser.add_argument("--fc-i", type=float, default=1000.0,
                        help="电流环设计穿越频率（Hz，默认 1000）")
    parser.add_argument("--fc-v", type=float, default=100.0,
                        help="电压环设计穿越频率（Hz，默认 100）")
    parser.add_argument("--vin", type=float, default=None,
                        help="电流环输入侧电压（V）；省略则取最近一次真实仿真的"
                             "低压侧稳态均值")
    parser.add_argument("--load-comp", default="R4",
                        help="负载电阻元件名（默认 R4，用于理论计算中的 R）")
    parser.add_argument("--op-run", default=None,
                        help="指定取工作点用的仿真 run_id（默认最新一条记录）")
    parser.add_argument("--plant", choices=("vin", "vout"), default="vin",
                        help="电流环公式的参考电压：vin（默认，任务书形式）/ "
                             "vout（升压 CCM，∂iL/∂d=Vout/L）")
    parser.add_argument("--goal", default=None,
                        help="一句话控制目标，例如 \"请将当前双向DCDC的高压母线"
                             "稳定在60V，自动完成双闭环PI整定\"；"
                             "由 agent/optimizer/goal_parser.py 确定性解析")
    parser.add_argument("--memory", default=None,
                        help="实验记忆文件（默认 results/auto_tuning/"
                             "experiment_memory.jsonl）")
    parser.add_argument("--show-memory", action="store_true",
                        help="只打印该模型的历史实验记忆后退出（不连 PLECS / LLM）")
    parser.add_argument("--memory-limit", type=int, default=20,
                        help="--show-memory 显示的条数（默认 20）")
    return parser


async def async_main(argv: list | None = None) -> int:
    args = build_parser().parse_args(argv)

    task_id = args.task_id or new_task_id("v40")
    log_path = PROJECT_ROOT / "agent" / "logs" / ("auto_tuner_%s.log" % task_id)
    log = TranscriptLogger(file_path=log_path)

    try:
        log.rule("V4.0 双闭环 PI 自主整定启动")
        log.info("任务 ID  : %s" % task_id)
        log.info("模型     : %s" % args.model)
        log.info("模型文件 : %s" % args.model_file)
        log.info("候选上限 : %d 次（基准与最终复现不计入）" % args.max_candidates)
        log.info("完整时长 : %.3f s" % args.full_stop)

        memory = ExperimentMemory(Path(args.memory) if args.memory else None)

        if args.show_memory:
            log.rule("历史实验记忆（%s）" % memory.path)
            for line in memory.render_table(args.model, args.memory_limit):
                log.info(line)
            return EXIT_OK

        goal_spec = None

        if args.goal:
            goal_spec = parse_goal(args.goal)
            log.rule("控制目标（由 agent/optimizer/goal_parser.py 解析）")
            log.info("原始描述 : %s" % args.goal)
            log.info("解析结果 : %s" % goal_spec.summary())

            for note in goal_spec.notes:
                log.info("  [说明] %s" % note)

        def _pick(cli_value, spec_value, default):
            """命令行显式值 > 目标文本解析值 > 默认值。"""

            if cli_value is not None:
                return cli_value
            if spec_value is not None:
                return spec_value
            return default

        goals = Goals(
            v_ref=_pick(args.v_ref,
                        None if goal_spec is None else goal_spec.v_ref, 60.0),
            band=_pick(args.band,
                       None if goal_spec is None else goal_spec.band_pct,
                       2.0) / 100.0,
            overshoot_pct_max=_pick(
                args.overshoot_max,
                None if goal_spec is None else goal_spec.overshoot_pct_max, 2.0),
            ss_err_pct_max=_pick(
                args.ss_err_max,
                None if goal_spec is None else goal_spec.ss_err_pct_max, 1.0),
            settle_max_s=_pick(
                None if args.settle_max is None else args.settle_max / 1000.0,
                None if goal_spec is None else goal_spec.settle_max_s, None),
            i_peak_max_a=_pick(
                args.i_peak_max,
                None if goal_spec is None else goal_spec.i_peak_max_a, None),
        )

        if not (0.0 < goals.band < 0.5):
            log.info("[配置错误] 稳定判定带必须在 (0, 50)%%，当前 %.3f V"
                     % (goals.band * 100.0))

        try:
            config = AgentConfig.from_env()

        except ConfigError as exc:
            log.info("[配置错误] %s" % exc)
            return EXIT_CONFIG

        log.info(config.describe())
        log.info("实验记忆 : %s（已有 %d 条）"
                 % (memory.path, len(memory.for_model(args.model))))

        initial = ParamSet(1.0, 1.0, 1.0, 1.0)
        use_theory = not args.no_theory

        if args.start_kp_ki:
            try:
                values = [float(x) for x in args.start_kp_ki.split(",")]

            except ValueError:
                log.info("[配置错误] --start-kp-ki 需要 4 个逗号分隔数值")
                return EXIT_CONFIG

            if len(values) != 4 or any(v <= 0 for v in values):
                log.info("[配置错误] --start-kp-ki 需要 4 个正数")
                return EXIT_CONFIG

            initial = ParamSet(*values)

            if use_theory:
                use_theory = False
                log.info("[提示] 已指定 --start-kp-ki，本任务跳过理论 PI 计算阶段")

        if use_theory and (args.fc_i <= 0 or args.fc_v <= 0 or args.fc_v >= args.fc_i):
            log.info("[配置错误] 需要 0 < --fc-v < --fc-i（穿越频率必须为正值）")
            return EXIT_CONFIG

        log.info("控制目标 : Vref=%.4g V, 判定带±%.2g%%, 超调≤%.2g%%, "
                 "稳态误差≤%.2g%%, 调节时间≤%s, |iL|峰值≤%s"
                 % (goals.v_ref, goals.band * 100.0,
                    goals.overshoot_pct_max, goals.ss_err_pct_max,
                    "软目标" if goals.settle_max_s is None
                    else "%.1f ms" % (goals.settle_max_s * 1000.0),
                    "软目标" if goals.i_peak_max_a is None
                    else "%.1f A" % goals.i_peak_max_a))

        if use_theory:
            log.info("起始参数 : 理论计算（电流环 fc_i=%.6g Hz，电压环 fc_v=%.6g Hz，"
                     "电流环参考电压 plant=%s，负载元件 %s）"
                     % (args.fc_i, args.fc_v, args.plant, args.load_comp))
        else:
            log.info("起始参数 : %s" % initial.describe())

        settings = TunerSettings(
            project_root=PROJECT_ROOT,
            model_name=args.model,
            model_file=args.model_file,
            ctrl_voltage="%s/Continuous PID\nController1" % args.model,
            ctrl_current="%s/Continuous PID\nController" % args.model,
            runs_dir=PROJECT_ROOT / "results" / "runs",
            base_dir=PROJECT_ROOT / "results" / "auto_tuning",
            task_id=task_id,
            goals=goals,
            initial=initial,
            full_stop_s=args.full_stop,
            max_candidates=args.max_candidates,
            min_rounds=args.min_rounds,
            max_step_s=args.max_step,
            reload_model=not args.no_reload,
            use_theory=use_theory,
            fc_i_hz=args.fc_i,
            fc_v_hz=args.fc_v,
            vin_v=args.vin,
            theory_components={"load": args.load_comp},
            op_run_id=args.op_run,
            plant=args.plant,
            memory_path=memory.path,
            goal_text=(args.goal or ""),
        )

        started = time.time()

        with LLMClient(
            api_key=config.api_key,
            base_url=config.base_url,
            model=config.model,
            temperature=config.temperature,
            timeout_s=config.llm_timeout_s,
        ) as llm:

            tuner = AutoTuner(settings, config, llm, log)

            if args.safety_only:
                result = await tuner.safety_only()
                log.rule("安全检查结果")
                log.info("检查参数（回读）：%s"
                         % json.dumps(result["params"], ensure_ascii=False))
                log.info("安全检查通过：%s" % result["ok"])
                log.info("结论：%s"
                         % result["safety_report"].get("conclusion"))
                log.info("运行记录：%s" % ", ".join(str(r) for r in result["records"]))
                return EXIT_OK if result["ok"] else EXIT_ABORTED

            try:
                summary = await tuner.run()

            except (TunerError, BridgeError, GuardError) as exc:
                log.info("[中止] %s" % exc)
                return EXIT_ABORTED

            except (MCPToolError, LLMError) as exc:
                log.info("[工具/模型错误] %s" % exc)
                return EXIT_TOOL

        log.rule("整定结束")
        log.info("耗时     : %.1f s" % (time.time() - started))
        log.info("结论     : %s" % summary["verdict"])
        log.info("最终参数 : %s" % summary["final_params_text"])
        log.info("停止原因 : %s" % summary["stop_reason"])

        return EXIT_OK

    finally:
        if log.file_path is not None:
            log.info("\n[日志文件] %s" % log.file_path)
        log.close()


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                          # noqa: BLE001
            pass

    try:
        return asyncio.run(async_main())

    except KeyboardInterrupt:
        print("\n[中止] 用户中断。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
