"""只读验证：model_reader 能否识别「母线外部电源支路」。

只调用 MCP get_component（读参数）与两个已有产物文件（网表还原、V4.2 对照实验记录）：
不写参数、不仿真、不保存模型。

运行：python -m agent.logs.v42_aux_branch_read
"""

from __future__ import annotations

import asyncio
import json
import sys

from agent.config import PROJECT_ROOT, AgentConfig
from agent.optimizer.model_reader import read_aux_branch, read_circuit, render_circuit
from agent.tuning.bridge import PlecsBridge

MODEL = "双向DCDC_agent_v3_test"
MODEL_FILE = "D:/PLECS/projects/双向DCDC_agent_v3_test.plecs"


def check(label: str, got, expected) -> bool:
    ok = got == expected
    print("  [%s] %-26s 读到 %r（期望 %r）"
          % ("PASS" if ok else "FAIL", label, got, expected))
    return ok


async def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                       # noqa: BLE001
            pass

    config = AgentConfig.from_env()
    bridge = PlecsBridge(config, MODEL, PROJECT_ROOT / "results" / "runs")
    await bridge.connect()

    try:
        print("=" * 78)
        print("1) read_aux_branch 直接读取（模型：%s）" % MODEL)
        branch = await read_aux_branch(bridge, MODEL, model_file=MODEL_FILE)

        if branch is None:
            print("  FAIL：没有识别出外部电源支路")
            return 1

        for line in branch.render():
            print("  " + line)

        print("=" * 78)
        print("2) as_dict() 结构")
        print(json.dumps(branch.as_dict(), ensure_ascii=False, indent=2))

        print("=" * 78)
        print("3) read_circuit 集成（vin_override，不读仿真记录）")
        circuit = await read_circuit(bridge, MODEL, vin_override=21.549,
                                     runs_dir=None, model_file=MODEL_FILE)

        for line in render_circuit(circuit):
            print("  " + line)

        print("=" * 78)
        print("4) 断言")
        results = [
            check("外部电源元件", branch.source, "Step"),
            check("外部电源类型", branch.source_type, "Step"),
            check("阶跃前电压 Before", branch.v_before, 60.0),
            check("阶跃后电压 After", branch.v_dc, 60.0),
            check("阶跃时刻 Time", branch.t_step, 3.0),
            check("串联电阻元件", branch.series_resistor, "R5"),
            check("串联电阻值", branch.series_resistance, 5.0),
            check("所连母线节点", branch.bus_node, "net2"),
            check("母线节点含 C1", "C1:1" in branch.bus_members, True),
            check("母线节点含 R4", "R4:1" in branch.bus_members, True),
            check("电阻另一侧节点", branch.far_node, "net6"),
            check("支路状态", branch.state, "connected"),
            check("开关 s（内存）", branch.switches, {"S2": 1.0, "S4": 1.0}),
            check("证据字段齐全",
                  set(branch.evidence), {"参数", "连接", "开关", "状态"}),
            check("read_circuit 带上该字段",
                  circuit.aux_branch is not None
                  and circuit.aux_branch.bus_node == branch.bus_node, True),
            check("read_circuit 警告含外部支路",
                  any("外部电源支路" in w for w in circuit.warnings), True),
        ]

        print("=" * 78)
        print("结果：%d/%d 通过" % (sum(results), len(results)))
        return 0 if all(results) else 1

    finally:
        await bridge.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
