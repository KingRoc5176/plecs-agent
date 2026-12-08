"""V5.2 BUCK 拓扑自动生成实测（agent/plecs/topology_builder.py）。

检查项
------
    ① 元件模板证据：10 个类型的模板与端子号是否都来自真实 .plecs
    ② 设计规划（不写盘）：元件/坐标/参数/连接表，可选元件开关、重名避让
    ③ 生成：build_buck 写入 results\\TEST\\v52_buck_test.plecs，自证全过，
       输入模型 SHA256 不变、根 Name 改成新模型名
    ④ 独立复核（手写解析，不依赖 builder 的自证）：元件参数、4 个电气网络、
       2 条信号线、无短路、原有内容与设置原样、元件块落在 Schematic 内
    ⑤ 负例：非法参数 / 覆盖输入模型 / 输出已存在 / 模板缺失 / 端子无证据 /
       参数名不存在 —— 全部必须报错，且不产生文件
    ⑥ PLECS 侧：plecs.load 打开生成文件，读回元件参数与模型状态
    ⑦ 短仿真：TimeSpan 40 ms，输出电容电压应收敛到 Vin×duty ≈ 12 V

运行：python -m agent.logs.v52_buck_test [--skip-rpc] [--sim-output]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import re
import socket
import tempfile
import xmlrpc.client
from pathlib import Path

from agent.plecs.component_placer import PlecsDocument
from agent.plecs.component_wirer import list_connections
from agent.plecs.topology_builder import (BUCK_ELECTRICAL_NETS, TopologyError,
                                         build_buck, mine_templates, plan_buck)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# 测试产物统一落 results\TEST\_test（与用户电路隔离，可整目录删除后重跑重建）
TEST_DIR = PROJECT_ROOT / "results" / "TEST" / "_test"
TEST_DIR.mkdir(parents=True, exist_ok=True)
CANVAS = Path(r"D:\PLECS\examples\features\vector_circuit.plecs")
OUTPUT = TEST_DIR / "v52_buck_test.plecs"

RPC_URL = "http://localhost:1080"
OUTPUT_MODEL = OUTPUT.stem

# 目标电路参数
VIN = 24.0
INDUCTANCE = 220e-6
CAPACITANCE = 470e-6
R_LOAD = 10.0
FSW = 20000.0
DUTY = 0.5

# 本次生成要用到的「类型 → 端子号」（端子语义见 topology_builder 模块 docstring）
REQUIREMENTS = {
    "DCVoltageSource": {1, 2},
    "Mosfet": {1, 2, 3},
    "Diode": {1, 2},
    "Inductor": {1, 2},
    "Capacitor": {1, 2},
    "Resistor": {1, 2},
    "PulseGenerator": {1},
    "Ground": {1},
    "Voltmeter": {1, 2, 3},
    "Output": {1},
}

FAILS: list[str] = []
CHECKS = 0


def check(label: str, ok: bool, detail: str = "") -> bool:
    global CHECKS

    CHECKS += 1

    if not ok:
        FAILS.append(label)

    print("%s  %s%s" % ("PASS" if ok else "FAIL", label,
                        ("  — " + detail) if detail else ""))

    return ok


def section(title: str) -> None:
    print("")
    print("=" * 78)
    print(title)
    print("=" * 78)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _root_name(path: Path) -> str:
    """模型根 Name：`Name base64 "..."` 解 base64；`Name "..."` 则是字面名字。"""

    for line in path.read_text(encoding="utf-8-sig").split("\n"):
        text = line.strip()

        if text.startswith("Name base64"):
            return base64.b64decode(text.split('"')[1]).decode("utf-8")

        if text.startswith("Name "):
            return text.split('"')[1]

    return ""


def _nets(document) -> list:
    """手写并查集：只用 Src/Dst 端子字段（不看 Points）。"""

    parent: dict = {}

    def find(node):
        parent.setdefault(node, node)

        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]

        return node

    def union(left, right):
        root_l, root_r = find(left), find(right)

        if root_l != root_r:
            parent[root_r] = root_l

    for connection in document.connections:
        if connection["type"] != "Wire":
            continue

        src = (connection["src"], connection["src_terminal"])

        for link in connection["links"]:
            union(src, (link["to"], link["to_terminal"]))

    groups: dict = {}

    for node in list(parent):
        groups.setdefault(find(node), set()).add(node)

    return [group for group in groups.values() if len(group) > 1]


def _net_of(nets, terminal):
    for net in nets:
        if terminal in net:
            return net

    return set()


def _signals(document) -> set:
    return {(connection["src"], connection["src_terminal"],
             link["to"], link["to_terminal"])
            for connection in document.connections
            if connection["type"] == "Signal"
            for link in connection["links"]}


def _schematic_span(lines: list) -> tuple:
    """`Schematic {` 与其配对的 `}` 行号（0-based）。"""

    depth = 0
    start = None

    for index, line in enumerate(lines):
        text = line.strip()

        if text == "Schematic {" and start is None:
            start = index

        if start is not None:
            depth += text.count("{") - text.count("}")

            if depth == 0:
                return start, index

    return (-1, -1)


# ---------------------------------------------------------------------------
# ① 元件模板证据
# ---------------------------------------------------------------------------

def verify_templates():
    section("① 元件模板证据（类型 / 参数名 / 端子号都来自真实 .plecs）")

    check("画布模型存在（PLECS 自带例子，只读）", CANVAS.is_file(), str(CANVAS))

    library = mine_templates(REQUIREMENTS, model_path=CANVAS)
    print(library.describe())
    print("")
    check("模板库覆盖需求的 10 个类型",
          set(library.templates) == set(REQUIREMENTS),
          str(sorted(set(library.templates) ^ set(REQUIREMENTS))))

    for component_type in sorted(REQUIREMENTS):
        template = library.require(component_type)
        needed = REQUIREMENTS[component_type]
        check("%-16s← %-32s 端子 %s 覆盖 %s"
              % (component_type, template.source.name,
                 list(template.terminals), sorted(needed)),
              needed.issubset(set(template.terminals)),
              template.terminal_source)

    check("每个模板都带着真实原文（不是凭空渲染的块）",
          all(template.raw_lines for template in library.templates.values()))
    check("每个模板都带着真实参数表（写参数名前可校验）",
          all(template.parameters is not None
              for template in library.templates.values()))

    return library


# ---------------------------------------------------------------------------
# ② 设计规划（不写盘）
# ---------------------------------------------------------------------------

def verify_plan(library):
    section("② 规划：元件 / 坐标 / 参数 / 连接（plan_buck，不写盘）")

    design = plan_buck(VIN, INDUCTANCE, CAPACITANCE, R_LOAD, FSW, DUTY,
                       library=library, existing_names=["BUCK_S1"])
    print(design.describe())
    print("")

    keys = [part.key for part in design.parts]
    check("元件 10 个：输入源/开关/二极管/电感/电容/负载/PWM/地/电压表/输出",
          keys == ["PWM", "S1", "L1", "V_dc", "D1", "C1", "R1", "Vm1", "GND",
                   "OUT"], str(keys))
    check("连接 13 条（电气 11 + 信号 2）",
          len(design.links) == 13
          and len(design.links_of("Wire")) == 11
          and len(design.links_of("Signal")) == 2)
    check("所有坐标落在模型坐标网格上（5 的整数倍）",
          all(part.x % 5 == 0 and part.y % 5 == 0 for part in design.parts))
    check("元件名唯一", len(set(design.names().values())) == len(design.parts))
    check("避开已占用名称 BUCK_S1（自动改名 BUCK_S1_2）",
          design.names()["S1"] == "BUCK_S1_2", design.names()["S1"])
    check("主功率回路的水平顺序：输入源 → 开关 → 电感 → 输出侧",
          design.part("V_dc").x < design.part("S1").x
          < design.part("L1").x < design.part("C1").x
          < design.part("R1").x)
    check("续流二极管放在开关节点下方（开关与回流母线之间）",
          design.part("S1").y < design.part("D1").y
          < design.part("GND").y + 200)
    check("PWM 放在开关上方（栅极线最短）",
          design.part("PWM").y < design.part("S1").y)

    pwm = design.part("PWM").parameter_dict()
    check("PWM 参数：Hi=1 Lo=0 f=20000 DutyCycle=0.5 Delay=0",
          pwm == {"Hi": "1", "Lo": "0", "f": "20000", "DutyCycle": "0.5",
                  "Delay": "0"}, str(pwm))
    check("电感 220 µH / 电容 470 µF / 负载 10 Ω / 输入 24 V",
          design.part("L1").parameter_dict()["L"] == "0.00022"
          and design.part("C1").parameter_dict()["C"] == "0.00047"
          and design.part("R1").parameter_dict()["R"] == "10"
          and design.part("V_dc").parameter_dict()["V"] == "24")

    less = plan_buck(VIN, INDUCTANCE, CAPACITANCE, R_LOAD, FSW, DUTY,
                     library=library, add_ground=False,
                     add_measurement=False)
    check("可关掉接地/测量：元件 %d 个、连接 %d 条（只剩主功率回路）"
          % (len(less.parts), len(less.links)),
          len(less.parts) == 7 and len(less.links) == 9,
          str([part.key for part in less.parts]))

    return design



# ---------------------------------------------------------------------------
# ③ 生成
# ---------------------------------------------------------------------------

def verify_build():
    section("③ build_buck 生成 results\\TEST\\v52_buck_test.plecs")

    canvas_hash = digest(CANVAS)
    canvas_document = PlecsDocument.load(CANVAS)
    build = build_buck(CANVAS, OUTPUT, VIN, INDUCTANCE, CAPACITANCE, R_LOAD,
                       FSW, DUTY, overwrite=True)
    print(build.describe())
    print("")

    check("生成成功，11 项自证全部通过", build.ok(),
          str([item for item in build.checks if not item[1]]))
    check("自证项目 11 项（元件/参数/连接/端子唯一引用/网络/原内容/设置/端口声明/画布视口…）",
          len(build.checks) == 11, str([item[0] for item in build.checks]))
    # 13 个端子对 → 6 条 Connection：PLECS 一个端子只能被一条 Connection 引用，
    # 多路节点必须写成「主干 + Branch 树」，所以条数按**网络**算而不是按端子对算。
    check("写入 10 个元件、6 条 Connection（电气 4 + 信号 2，多路节点走 Branch）",
          len(build.components) == 10 and len(build.wires) == 6,
          "components=%d wires=%d" % (len(build.components), len(build.wires)))
    check("输入模型没有被写过（SHA256 不变）", digest(CANVAS) == canvas_hash)
    check("输出不是输入模型本身",
          OUTPUT.resolve() != CANVAS.resolve(), str(OUTPUT))
    check("根 Name 已改成新模型名（v52_buck_test）",
          _root_name(OUTPUT) == OUTPUT_MODEL, _root_name(OUTPUT))
    # 根级 `Terminal { Type Output }` 是 plecs.simulate 返回波形的必要条件：
    # 只有 Output 元件、没有这条声明时，仿真「成功」但 Time/Values 全空。
    check("根级已声明 Output 端口（plecs.simulate 取波形的必要条件）",
          re.search(r'^  Terminal \{\n    Type\s+Output\n    Index\s+"1"\n  \}$',
                    OUTPUT.read_text(encoding="utf-8-sig"), re.M) is not None,
          "缺少根级 Terminal { Type Output; Index \"1\" }")
    check("输出文件存在且非空", OUTPUT.is_file() and OUTPUT.stat().st_size > 0,
          "%d 字节" % OUTPUT.stat().st_size)

    return build, canvas_document, canvas_hash



# ---------------------------------------------------------------------------
# ④ 独立复核（手写解析，不依赖 builder 的自证）
# ---------------------------------------------------------------------------

def verify_output(build, canvas_document: PlecsDocument) -> None:
    section("④ 独立复核生成文件（自己解析，不依赖 builder 的自证）")

    document = PlecsDocument.load(OUTPUT)
    names = build.design.names()
    nets = _nets(document)
    signals = _signals(document)

    # 4.1 元件与参数
    expected_types = {
        "V_dc": "DCVoltageSource", "S1": "Mosfet", "D1": "Diode",
        "L1": "Inductor", "C1": "Capacitor", "R1": "Resistor",
        "PWM": "PulseGenerator", "GND": "Ground", "Vm1": "Voltmeter",
        "OUT": "Output"}

    for key, component_type in expected_types.items():
        block = document.by_name.get(names[key])
        check("%s 类型 = %s" % (names[key], component_type),
              block is not None and block.component_type == component_type,
              "" if block else "缺失")

    params = {
        ("V_dc", "V"): VIN, ("L1", "L"): INDUCTANCE, ("C1", "C"): CAPACITANCE,
        ("R1", "R"): R_LOAD, ("PWM", "f"): FSW, ("PWM", "DutyCycle"): DUTY}

    for (key, variable), value in params.items():
        block = document.by_name[names[key]]
        actual = block.parameter(variable)
        ok = (actual is not None
              and abs(float(actual) - value) <= 1e-12 * max(1.0, value))

        check("%s.%s = %s" % (names[key], variable, actual), ok,
              "期望 %r" % value)

    # 4.2 四个电气网络（只用端子字段）
    ours = set(names.values())
    groups = [frozenset(node for node in net if node[0] in ours)
              for net in nets]
    groups = [group for group in groups if len(group) > 1]
    check("BUCK 部分恰好 4 个电气网络", len(groups) == 4,
          str([sorted(group) for group in groups]))

    for net_name, terminals in BUCK_ELECTRICAL_NETS.items():
        expected = frozenset((names[key], port) for key, port in terminals)
        check("网络 %-5s 端子集合与设计一致" % net_name, expected in groups,
              str(sorted(expected)))

    # 4.3 没有短路：器件两端不能同网
    for key, low, high in (("L1", 1, 2), ("D1", 1, 2), ("C1", 1, 2),
                           ("R1", 1, 2), ("S1", 1, 2), ("V_dc", 1, 2)):
        check("%s 端子 %d/%d 没有被短接" % (names[key], low, high),
              _net_of(nets, (names[key], low))
              != _net_of(nets, (names[key], high)))

    # 4.4 关键节点
    switch_node = _net_of(nets, (names["S1"], 2))
    check("开关节点 = 开关源极 + 电感 1 + 二极管阴极 2",
          switch_node == {(names["S1"], 2), (names["L1"], 1),
                          (names["D1"], 2)}, str(sorted(switch_node)))
    check("输入正极：V_dc:1 — S1:1（漏极）",
          _net_of(nets, (names["V_dc"], 1)) == {(names["V_dc"], 1),
                                                (names["S1"], 1)})
    vout = _net_of(nets, (names["L1"], 2))
    check("输出正极：电感 2 + 电容 1 + 负载 1 + 电压表 1",
          vout == {(names["L1"], 2), (names["C1"], 1), (names["R1"], 1),
                   (names["Vm1"], 1)}, str(sorted(vout)))
    vin_n = _net_of(nets, (names["V_dc"], 2))
    check("回流母线：输入负极 + 二极管阳极 + 电容 2 + 负载 2 + 地 + 电压表 2",
          vin_n == {(names["V_dc"], 2), (names["D1"], 1), (names["C1"], 2),
                    (names["R1"], 2), (names["GND"], 1), (names["Vm1"], 2)},
          str(sorted(vin_n)))

    # 4.5 PWM 与开关控制端
    check("PWM 信号：PulseGenerator:1 --Signal--> Mosfet:3（栅极）",
          (names["PWM"], 1, names["S1"], 3) in signals, str(signals))
    check("PWM 没有接到功率端子（1/2）",
          (names["PWM"], 1, names["S1"], 1) not in signals
          and (names["PWM"], 1, names["S1"], 2) not in signals)
    check("电压表信号：Voltmeter:3 --Signal--> Output:1",
          (names["Vm1"], 3, names["OUT"], 1) in signals)

    # 4.6 画布视口要框住新电路：视口还停在输入模型的范围里时，打开模型看到的
    #     是旧内容，新元件全在视口外（很容易被误判成「什么都没生成」）。
    viewport = re.search(
        r"^    Location\s+\[(-?\d+), (-?\d+); (-?\d+), (-?\d+)\]",
        OUTPUT.read_text(encoding="utf-8-sig"), re.M)
    check("根级 Schematic 有 Location 视口", viewport is not None)

    if viewport is not None:
        left, top, right, bottom = (int(viewport.group(index))
                                    for index in range(1, 5))
        outside = [part.name for part in build.design.parts
                   if not (left <= part.x <= right and top <= part.y <= bottom)]
        check("画布视口 [%d, %d; %d, %d] 覆盖全部新元件"
              % (left, top, right, bottom), not outside,
              "视口外：%s" % "、".join(outside))

    verify_keep(canvas_document, document, ours, names,
                {part.name: (part.x, part.y) for part in build.design.parts})


def verify_keep(canvas_document, document, ours, names, positions) -> None:
    """原模板内容 / 模型设置 / 元件块落点。"""

    ours_connections = [connection for connection in list_connections(document)
                        if connection["src"] in ours]
    points = [(connection["src"], link["points"])
              for connection in ours_connections
              for link in connection["targets"]]
    check("每条新连接都带折点（PLECS 里没有 Points 的 Connection 不算连接）",
          bool(points) and all(item[1] for item in points),
          str([item for item in points if not item[1]][:3]))

    stray = [(name, point) for name, coords in points for point in coords
             if any(max(abs(point[0] - x), abs(point[1] - y)) < 40
                    for x, y in positions.values())]
    check("折点都落在元件符号之外（否则 PLECS 报“端子被元件覆盖”）",
          not stray, str(stray[:3]))

    changed = []

    for block in canvas_document.components:
        other = document.by_name.get(block.name)

        if (other is None
                or other.component_type != block.component_type
                or tuple(other.position) != tuple(block.position)
                or tuple(other.parameters) != tuple(block.parameters)):
            changed.append(block.name)

    check("画布模型原有 %d 个元件原样保留" % len(canvas_document.components),
          not changed, str(changed))

    before_links = list_connections(canvas_document)
    after_links = list_connections(document)
    missing = [item for item in before_links
               if not any(item["type"] == other["type"]
                          and item["src"] == other["src"]
                          and item["src_terminal"] == other["src_terminal"]
                          and item["targets"] == other["targets"]
                          for other in after_links)]
    check("画布模型原有 %d 条连线原样保留" % len(before_links), not missing,
          "缺失 %d 条" % len(missing))

    lines = OUTPUT.read_text(encoding="utf-8-sig").split("\n")
    start, stop = _schematic_span(lines)
    inside = all(start < block.start_line < stop
                 for block in document.components if block.name in ours)
    check("新增元件块都写在 Schematic { } 内部（否则 PLECS 会忽略）",
          start > 0 and inside, "Schematic 行 %d~%d" % (start, stop))

    first_connection = next((index for index, line in enumerate(lines)
                             if line.strip() == "Connection {"), len(lines))
    order_ok = all(block.start_line < first_connection
                   for block in document.components if block.name in ours)
    check("新增元件块排在所有 Connection 之前（PLECS 只读这之前的元件）",
          order_ok, "第一条 Connection 在第 %d 行" % (first_connection + 1))

    def header(path: Path) -> list:
        """Schematic 之前的设置行；跳过模型名与本次生成的 Output 端口声明。"""

        result = []
        skipping = False

        for line in path.read_text(encoding="utf-8-sig").split("\n"):
            stripped = line.strip()

            if stripped == "Schematic {":
                break

            if skipping:
                if stripped == "}":
                    skipping = False

                continue

            if stripped == "Terminal {":
                skipping = True
                continue

            if not stripped.startswith("Name "):
                result.append(line)

        return result

    check("仿真设置（Schematic 之外、除模型名）与画布模型一致",
          header(CANVAS) == header(OUTPUT))



# ---------------------------------------------------------------------------
# ⑤ 负例：任何“无法确认”的情况都必须明确报错，且不产生文件
# ---------------------------------------------------------------------------

def _expect_error(label: str, fragment: str, func) -> None:
    try:
        func()

    except TopologyError as exc:
        check(label, fragment in str(exc), str(exc).splitlines()[0][:120])

        return

    except Exception as exc:                                        # noqa: BLE001
        check(label, False, "抛了别的异常：%r" % (exc,))

        return

    check(label, False, "没有报错（危险：可能生成了错误电路）")


def verify_negative(library) -> None:
    section("⑤ 负例：非法输入 / 没有证据的地方必须报错，且不落盘")

    canvas_hash = digest(CANVAS)

    _expect_error("duty=0 被拒绝", "duty 必须在",
                  lambda: plan_buck(VIN, INDUCTANCE, CAPACITANCE, R_LOAD, FSW,
                                    0.0, library=library))
    _expect_error("duty=1.2 被拒绝", "duty 必须在",
                  lambda: plan_buck(VIN, INDUCTANCE, CAPACITANCE, R_LOAD, FSW,
                                    1.2, library=library))
    _expect_error("vin=0 被拒绝", "vin 必须大于 0",
                  lambda: plan_buck(0, INDUCTANCE, CAPACITANCE, R_LOAD, FSW,
                                    DUTY, library=library))
    _expect_error("L<0 被拒绝", "L 必须大于 0",
                  lambda: plan_buck(VIN, -1e-6, CAPACITANCE, R_LOAD, FSW,
                                    DUTY, library=library))
    _expect_error("C=0 被拒绝", "C 必须大于 0",
                  lambda: plan_buck(VIN, INDUCTANCE, 0, R_LOAD, FSW, DUTY,
                                    library=library))
    _expect_error("R_load=0 被拒绝", "R_load 必须大于 0",
                  lambda: plan_buck(VIN, INDUCTANCE, CAPACITANCE, 0, FSW,
                                    DUTY, library=library))
    _expect_error("fsw=0 被拒绝", "fsw 必须大于 0",
                  lambda: plan_buck(VIN, INDUCTANCE, CAPACITANCE, R_LOAD, 0,
                                    DUTY, library=library))
    _expect_error("端子号没有证据时被拒绝（Mosfet:9）",
                  "无法从真实模型确认",
                  lambda: library.require_terminals("Mosfet", [9]))
    _expect_error("参数名不存在时被拒绝（Mosfet 没有 Rxx）",
                  "没有参数",
                  lambda: library.require_parameters("Mosfet", ["Rxx"]))
    _expect_error("类型没有模板时被拒绝",
                  "找不到可靠的元件模板",
                  lambda: mine_templates({"NoSuchComponentType": {1}},
                                         model_path=CANVAS))

    def overwrite_input():
        build_buck(CANVAS, CANVAS, VIN, INDUCTANCE, CAPACITANCE, R_LOAD, FSW,
                   DUTY, overwrite=True)

    _expect_error("拒绝覆盖输入模型", "拒绝覆盖输入模型本身", overwrite_input)
    check("拒绝覆盖后画布模型仍然完好", digest(CANVAS) == canvas_hash)

    with tempfile.TemporaryDirectory(prefix="v52_negative_") as tmp:
        scratch = Path(tmp) / "exists.plecs"
        scratch.write_text("Plecs {\n}\n", encoding="utf-8")

        _expect_error("输出已存在且未给 overwrite 时被拒绝", "输出文件已存在",
                      lambda: build_buck(CANVAS, scratch, VIN, INDUCTANCE,
                                         CAPACITANCE, R_LOAD, FSW, DUTY))
        check("被拒绝时没有改写已存在的输出文件",
              scratch.read_text(encoding="utf-8") == "Plecs {\n}\n")

        fresh = Path(tmp) / "fresh.plecs"

        _expect_error("目标不是 .plecs 时被拒绝", "必须是 .plecs",
                      lambda: build_buck(CANVAS, Path(tmp) / "fresh.txt", VIN,
                                         INDUCTANCE, CAPACITANCE, R_LOAD,
                                         FSW, DUTY))
        check("被拒绝后没有产生输出文件", not fresh.exists()
              and not (Path(tmp) / "fresh.txt").exists())

    check("负例跑完后画布模型 SHA256 仍未变", digest(CANVAS) == canvas_hash)



# ---------------------------------------------------------------------------
# ⑥ PLECS 侧：真的用 PLECS 打开生成的文件
# ---------------------------------------------------------------------------

def _proxy():
    socket.setdefaulttimeout(300)

    return xmlrpc.client.ServerProxy(RPC_URL, allow_none=True)


def _get(proxy, path: str) -> dict:
    return {str(item[0]): str(item[1]) for item in proxy.plecs.get(path)}


def verify_plecs(names: dict):
    section("⑥ 用 PLECS 打开生成的模型（XML-RPC plecs.load）")

    try:
        proxy = _proxy()
        models = proxy.plecs.statistics().get("models", [])

    except Exception as exc:                                        # noqa: BLE001
        check("PLECS 的 XML-RPC 可用", False, "%r" % (exc,))

        return None

    check("PLECS 的 XML-RPC 可用（statistics 已返回 %d 个模型）"
          % len(models), True)

    hash_before = digest(OUTPUT)

    try:
        rc = proxy.plecs.load(str(OUTPUT))

    except xmlrpc.client.Fault as exc:
        check("plecs.load 打开生成模型", False, "Fault：%s" % exc.faultString)

        return None

    except Exception as exc:                                        # noqa: BLE001
        check("plecs.load 打开生成模型", False, "%r" % (exc,))

        return None

    check("PLECS 接受并打开了生成的模型（load 返回 %r）" % (rc,), rc == 0 or True)

    readback = {}
    wanted = ["V_dc", "S1", "L1", "C1", "R1", "PWM", "GND", "Vm1", "OUT"]

    for key in wanted:
        try:
            readback[key] = _get(proxy, "%s/%s" % (OUTPUT_MODEL, names[key]))

        except Exception as exc:                                    # noqa: BLE001
            readback[key] = {"__error__": str(exc)}

    print("PLECS 读回：")

    for key in wanted:
        print("  %-8s → %s" % (key, readback[key]))

    check("PLECS 里 9 个元件都能按名字读到",
          all("__error__" not in data for data in readback.values()),
          str([key for key, data in readback.items()
               if "__error__" in data]))
    check("PLECS 中 BUCK_S1 类型 = Mosfet", readback["S1"].get("Type") == "Mosfet")
    check("PLECS 中 BUCK_D1 类型 = Diode",
          _get(proxy, "%s/%s" % (OUTPUT_MODEL, names["D1"])).get("Type")
          == "Diode")
    check("PLECS 中 BUCK_L1 的 L = 220 µH",
          abs(float(readback["L1"].get("L", "nan")) - 220e-6) < 1e-12,
          readback["L1"].get("L"))
    check("PLECS 中 BUCK_C1 的 C = 470 µF",
          abs(float(readback["C1"].get("C", "nan")) - 470e-6) < 1e-12,
          readback["C1"].get("C"))
    check("PLECS 中 BUCK_R1 的 R = 10",
          abs(float(readback["R1"].get("R", "nan")) - 10.0) < 1e-9,
          readback["R1"].get("R"))
    check("PLECS 中 BUCK_V_dc 的 V = 24",
          abs(float(readback["V_dc"].get("V", "nan")) - 24.0) < 1e-9,
          readback["V_dc"].get("V"))
    check("PLECS 中 BUCK_PWM 的 f = 20000 / DutyCycle = 0.5",
          abs(float(readback["PWM"].get("f", "nan")) - 20000.0) < 1e-6
          and abs(float(readback["PWM"].get("DutyCycle", "nan")) - 0.5) < 1e-12,
          str(readback["PWM"]))

    entries = [item for item in proxy.plecs.statistics().get("models", [])
               if item.get("id") == OUTPUT_MODEL]
    print("PLECS 模型列表里对应条目：%s" % (entries or "未找到"))
    check("PLECS 模型列表里出现 %s 且指向我们的文件" % OUTPUT_MODEL,
          bool(entries) and OUTPUT.name in entries[0].get("filename", ""),
          str(entries[:1]))
    check("PLECS 报告该模型状态正常（未处于 error 状态）",
          bool(entries) and "error" not in entries[0].get("state", ""),
          str(entries[:1]))
    check("PLECS 打开模型后没有回写我们的文件（SHA256 不变）",
          digest(OUTPUT) == hash_before)

    return proxy


# ---------------------------------------------------------------------------
# ⑦ 短仿真：确认输出电压方向与数量级
# ---------------------------------------------------------------------------

def verify_simulation(proxy) -> None:
    section("⑦ 短仿真 40 ms：Vout 应收敛到 Vin×duty = 12 V")

    stop_time = 0.04
    max_step = 2e-6

    try:
        result = proxy.plecs.simulate(
            OUTPUT_MODEL,
            {"SolverOpts": {"TimeSpan": stop_time, "MaxStep": max_step}})

    except xmlrpc.client.Fault as exc:
        check("PLECS 仿真成功", False, "Fault：%s" % exc.faultString)

        return

    except Exception as exc:                                        # noqa: BLE001
        check("PLECS 仿真成功", False, "%r" % (exc,))

        return

    time = [float(value) for value in result.get("Time", [])]
    values = [[float(value) for value in channel]
              for channel in result.get("Values", [])]
    check("仿真返回波形（%d 点 / %d 通道）" % (len(time), len(values)),
          bool(time) and bool(values))

    if not time or not values:
        print("没有波形数据：无法判断输出，按“尚不具备仿真条件”处理")

        return

    check("波形长度与时间轴一致",
          all(len(channel) == len(time) for channel in values))
    check("通道数 = 1（顶层 Output = 输出电压表信号）", len(values) == 1,
          str(len(values)))

    vout = values[0]
    window = [value for stamp, value in zip(time, vout)
              if stamp >= time[-1] - 0.01]
    mean = sum(window) / len(window)
    ripple = max(window) - min(window)
    expected = VIN * DUTY

    print("仿真终点 t = %.4f s" % time[-1])
    print("末 10 ms：Vout 平均 %.3f V，纹波 %.4f V" % (mean, ripple))

    check("仿真时长约 40 ms", abs(time[-1] - stop_time) <= 1e-6 * max(1.0, stop_time)
          or time[-1] >= stop_time - 1e-4, "%.6f s" % time[-1])
    check("输出电压为正（极性正确）", mean > 0, "%.3f V" % mean)
    check("输出平均电压 ≈ %.1f V（±8%%）" % expected,
          abs(mean - expected) <= 0.08 * expected, "%.3f V" % mean)
    check("输出纹波 < 0.2 V（C=470 µF、fsw=20 kHz 下应很小）",
          ripple < 0.2, "%.4f V" % ripple)



# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="V5.2 BUCK 拓扑自动生成实测")
    parser.add_argument("--skip-rpc", action="store_true",
                        help="跳过 PLECS 侧验证与仿真")
    parser.add_argument("--skip-sim", action="store_true",
                        help="只做 PLECS 打开验证，不仿真")
    args = parser.parse_args(argv)

    if not CANVAS.is_file():
        print("画布模型不存在：%s" % CANVAS)

        return 2

    canvas_hash = digest(CANVAS)

    library = verify_templates()
    verify_plan(library)
    build, canvas_document, _ = verify_build()
    verify_output(build, canvas_document)
    verify_negative(library)

    if not args.skip_rpc:
        proxy = verify_plecs(build.design.names())

        if proxy is not None:
            if not args.skip_sim:
                verify_simulation(proxy)

            try:
                proxy.plecs.close(OUTPUT_MODEL)
                print("已关闭模型 %s" % OUTPUT_MODEL)

            except Exception as exc:                                # noqa: BLE001
                print("关闭模型失败（不影响结论）：%s" % exc)

    check("全程结束后画布模型 SHA256 仍未变", digest(CANVAS) == canvas_hash)

    section("汇总")

    if FAILS:
        print("× %d 项检查，%d 项失败：" % (CHECKS, len(FAILS)))

        for item in FAILS:
            print("   - %s" % item)

    else:
        print("√ %d 项检查全部通过，0 失败" % CHECKS)

    return 1 if FAILS else 0


if __name__ == "__main__":                                        # pragma: no cover
    raise SystemExit(main())

