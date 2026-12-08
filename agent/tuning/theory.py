"""理论 PI 整定（V4.0 兼容层）。

V4.1 起，真正的实现搬到了 `agent/optimizer/`：
    - 公式与数值检查   → agent/optimizer/pi_calculator.py
    - 模型参数读取     → agent/optimizer/model_reader.py

本模块只保留旧名字（`Circuit` / `Design` / `compute_design` / `render_design` /
`read_circuit` …）的转发，保证 V4.0 的整定引擎与逻辑测试不必改动。
新代码请直接 `from agent.optimizer import ...`。

旧实现留档：agent/tuning/theory_v40_legacy.py.bak
"""

from __future__ import annotations

from ..optimizer.model_reader import (Circuit, OperatingPoint, TheoryError,
                                      read_circuit, read_operating_point,
                                      render_circuit)
from ..optimizer.pi_calculator import (PIFormulaError, PIResult, compute_pi,
                                       design_from_numbers, render_result)

# 旧名字：V4.0 里 Design 与 PIResult 是同一个对象
Design = PIResult

__all__ = [
    "Circuit", "OperatingPoint", "TheoryError", "PIFormulaError", "PIResult",
    "Design", "read_circuit", "read_operating_point", "render_circuit",
    "compute_design", "design_from_numbers", "render_design",
]


def compute_design(circuit: Circuit, fc_i: float, fc_v: float,
                   plant: str = "vin") -> PIResult:
    """由读到的电路参数计算理论 PI 参数（fc_i / fc_v 是设计参数）。"""

    result = compute_pi(
        circuit.to_params(), fc_i_hz=fc_i, fc_v_hz=fc_v, plant=plant,
        i_l_measured_a=(None if circuit.op is None else circuit.op.i_l),
        provenance=circuit.sources,
    )

    if circuit.warnings:
        result.warnings = list(circuit.warnings) + result.warnings

    return result


def render_design(design: PIResult) -> list:
    """计算过程 + 适用性检查（逐行）。"""

    return render_result(design)
