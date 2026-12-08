"""V4.1 优化器包：把「PI 理论计算 + 控制知识 + 目标解析 + 实验记忆」固化进项目。

模块分工（每个都可以单独运行 / 单独测试，不依赖对话上下文）：

    pi_calculator.py  纯公式：SI 电路数值 → 两组 PI 初值（含单位、来源、适用条件）
                      CLI: python -m agent.optimizer.pi_calculator --L ... --vin ...
    model_reader.py   只读：MCP get_component + 真实仿真记录 → Circuit（带来源）
    knowledge.py      电力电子控制知识条目（按 tag 筛选后注入 Prompt / 日志）
    goal_parser.py    一句话目标 → 结构化目标（Vref/超调/稳态误差/调节时间/电流峰值）
                      CLI: python -m agent.optimizer.goal_parser "请将母线稳定在60V..."
    memory.py         实验记忆持久化（JSONL，重启后可读）
                      CLI: python -m agent.optimizer.memory --model <模型名>

整定引擎（agent/tuning/engine.py）只负责编排这四块能力 + 真实仿真闭环，
不再内嵌公式，也不内嵌控制知识长文本。
"""

from . import knowledge
from .model_reader import (CH_BUS, CH_INDUCTOR, CH_INPUT, AuxSourceBranch,
                           Circuit, OperatingPoint, TheoryError, read_aux_branch,
                           read_circuit, read_operating_point, render_circuit)
from .pi_calculator import (APPLY_CONDITIONS, CURRENT_LOOP_PLANTS, CircuitParams,
                            PIFormulaError, PIResult, compute_pi,
                            design_from_numbers, render_result)


def __getattr__(name):
    """延迟导入带 CLI 的子模块：避免 `python -m agent.optimizer.<mod>`
    时 runpy 报 RuntimeWarning（包初始化时已把该模块导入）。"""

    if name == "ExperimentMemory":
        from .memory import ExperimentMemory
        return ExperimentMemory

    if name == "entry_from_summary":
        from .memory import entry_from_summary
        return entry_from_summary

    if name == "parse_goal":
        from .goal_parser import parse_goal
        return parse_goal

    if name == "GoalSpec":
        from .goal_parser import GoalSpec
        return GoalSpec

    raise AttributeError("module %r has no attribute %r" % (__name__, name))

__all__ = [
    "GoalSpec", "parse_goal", "knowledge", "ExperimentMemory",
    "entry_from_summary", "Circuit", "OperatingPoint", "TheoryError",
    "read_circuit", "read_operating_point", "render_circuit",
    "AuxSourceBranch", "read_aux_branch",
    "CircuitParams", "PIFormulaError", "PIResult", "compute_pi",
    "design_from_numbers", "render_result", "CURRENT_LOOP_PLANTS",
    "APPLY_CONDITIONS", "CH_INDUCTOR", "CH_BUS", "CH_INPUT",
]
