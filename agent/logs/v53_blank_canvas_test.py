"""V5.3 `blank_canvas` 实测：清空画布 → 新电路落在左上角（打开即见）。

检查项
------
    ① 对照组（blank_canvas=False）：原有 35 个元件/20 条连线原样保留，
       新电路排在原有内容下方（y 明显更大），视口扩到新电路外
    ② blank 组（blank_canvas=True）：自证全过，自证项换成「画布已清空」
    ③ 输出里原模型元件/连线一个不剩，只留新电路
    ④ 新电路本身完整：10 个元件、4 个电气网络、2 条信号线、根级 Output 端口
    ⑤ 新电路落在画布左上角（坐标在打开时的首屏范围内）
    ⑥ 视口左上角 = (0, 0) 且覆盖全部新元件
    ⑦ 空画布（0 元件 0 连线）+ blank_canvas=False：视口自动对齐到新电路
       （results\\TEST\\agent_test1.plecs 的真实场景，打开即见）
    ⑧ PLECS 侧：载入 + 短仿真，Vout ≈ Vin×duty

运行：python -m agent.logs.v53_blank_canvas_test [--skip-rpc]
"""

from __future__ import annotations

import argparse
import hashlib
import re
import socket
import xmlrpc.client
from pathlib import Path

from agent.plecs.component_placer import PlecsDocument
from agent.plecs.component_wirer import (ELECTRICAL_WIRE_TYPE,
                                        SIGNAL_WIRE_TYPE, electrical_nets)
from agent.plecs.topology_builder import (BUCK_ELECTRICAL_NETS, build_buck)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# 测试产物统一落 results\TEST\_test（与用户电路隔离，可整目录删除后重跑重建）
TEST_DIR = PROJECT_ROOT / "results" / "TEST" / "_test"
TEST_DIR.mkdir(parents=True, exist_ok=True)
CANVAS = Path(r"D:\PLECS\projects\BUCK.plecs")
BLANK_OUT = TEST_DIR / "v53_blank_test.plecs"
CONTROL_OUT = TEST_DIR / "v53_blank_control.plecs"

# 空画布模型（0 元件 0 连线）：用户指定 results\TEST 为电路落点，这个空模型
# 就是「不想要旧内容」时最省事的画布，生成后打开即见。
EMPTY_CANVAS = PROJECT_ROOT / "results" / "TEST" / "agent_test1.plecs"

RPC_URL = "http://localhost:1080"

VIN = 24.0
INDUCTANCE = 200e-6
CAPACITANCE = 100e-6
R_LOAD = 4.0
FSW = 20000.0
DUTY = 0.5

# 打开模型时首屏大致能看到多大范围（实测窗口 2106×1100，画布坐标随 ZoomFactor
# 变化，这里取保守上界）
FIRST_SCREEN = (2100, 1100)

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


def viewport(path: Path):
    """根级 Schematic 的 `Location`（4 空格缩进那一行）。"""

    match = re.search(r"^    Location\s+\[(-?\d+), (-?\d+); (-?\d+), (-?\d+)\]",
                      path.read_text(encoding="utf-8-sig"), re.M)

    if match is None:
        return None

    return tuple(int(match.group(index)) for index in range(1, 5))


def build_both():
    """同一张画布各生成一次（保留原有内容 / 清空画布）。"""

    section("① 对照组：blank_canvas=False（保留原有内容）")

    canvas_document = PlecsDocument.load(CANVAS)
    canvas_hash = digest(CANVAS)
    originals = {block.name: block.position
                 for block in canvas_document.components}
    print("画布：%s（%d 个元件 / %d 条连线）"
          % (CANVAS.name, len(canvas_document.components),
             len(canvas_document.connections)))

    control = build_buck(CANVAS, CONTROL_OUT, VIN, INDUCTANCE, CAPACITANCE,
                         R_LOAD, FSW, DUTY, blank_canvas=False, overwrite=True)
    check("对照组自证全过（11 项）", control.ok() and len(control.checks) == 11,
          str([item[0] for item in control.checks]) if not control.ok() else "")
    check("对照组保留原有元件（%d 个）" % len(originals),
          all(name in PlecsDocument.load(CONTROL_OUT).by_name
              for name in originals))
    control_document = PlecsDocument.load(CONTROL_OUT)
    shifted = [document for document in (control_document,)
               if min(part.y for part in control.design.parts)
               > max(position[1] for position in originals.values())]
    check("对照组新电路排在原有内容下方",
          bool(shifted),
          "新电路 y 从 %d 起；原有内容最大 y = %d"
          % (min(part.y for part in control.design.parts),
             max(position[1] for position in originals.values())))

    section("② blank_canvas=True：清空画布，只留新电路")

    blank = build_buck(CANVAS, BLANK_OUT, VIN, INDUCTANCE, CAPACITANCE,
                       R_LOAD, FSW, DUTY, blank_canvas=True, overwrite=True)
    check("blank 组自证全过（10 项，原内容两项合并成「画布已清空」）",
          blank.ok() and len(blank.checks) == 10,
          "%d 项：%s" % (len(blank.checks),
                         [item[0] for item in blank.checks]))
    check("自证里出现了「画布已清空」",
          any(item[0] == "画布已清空" for item in blank.checks))

    return control, blank, canvas_document, originals, canvas_hash


def verify_blank(blank, canvas_document, originals, canvas_hash) -> None:
    section("③ 输出里原有内容一个不剩")

    document = PlecsDocument.load(BLANK_OUT)
    survivors = [name for name in originals if name in document.by_name]
    check("原模型的 %d 个元件全部清空" % len(originals), not survivors,
          "残留：%s" % "、".join(survivors[:5]))
    check("原模型的 %d 条连线全部清空" % len(canvas_document.connections),
          len(document.connections) == len(blank.wires),
          "现有 %d 条，新电路写入 %d 条"
          % (len(document.connections), len(blank.wires)))

    section("④ 新电路本身完整")

    names = blank.design.names()
    expected_types = {
        "V_dc": "DCVoltageSource", "S1": "Mosfet", "D1": "Diode",
        "L1": "Inductor", "C1": "Capacitor", "R1": "Resistor",
        "PWM": "PulseGenerator", "GND": "Ground", "Vm1": "Voltmeter",
        "OUT": "Output"}

    wrong = [key for key, component_type in expected_types.items()
             if document.by_name.get(names[key]) is None
             or document.by_name[names[key]].component_type != component_type]
    check("10 个元件类型全部正确", not wrong, "不符：%s" % wrong)

    ours = set(names.values())
    groups = [frozenset(node for node in net["terminals"] if node[0] in ours)
              for net in electrical_nets(document, wire_type=ELECTRICAL_WIRE_TYPE)]
    groups = [group for group in groups if len(group) > 1]
    check("BUCK 部分恰好 4 个电气网络", len(groups) == 4,
          str([sorted(group) for group in groups]))

    for net_name, terminals in BUCK_ELECTRICAL_NETS.items():
        expected = frozenset((names[key], port) for key, port in terminals)
        check("网络 %-5s 端子集合正确" % net_name, expected in groups,
              str(sorted(expected)))

    signals = [(connection["src"], connection["src_terminal"], link["to"],
                link["to_terminal"])
               for connection in document.connections
               if connection["type"] == SIGNAL_WIRE_TYPE
               for link in connection["links"]]
    check("PWM → 栅极 的信号线在", (names["PWM"], 1, names["S1"], 3) in signals,
          str(signals))
    check("电压表 → Output 的信号线在",
          (names["Vm1"], 3, names["OUT"], 1) in signals, str(signals))
    check("根级已声明 Output 端口（仿真取波形的必要条件）",
          re.search(r'^  Terminal \{\n    Type\s+Output\n    Index\s+"1"\n  \}$',
                    BLANK_OUT.read_text(encoding="utf-8-sig"), re.M) is not None)

    section("⑤ 新电路落在左上角（打开即见）")

    parts = blank.design.parts
    min_x, max_x = min(part.x for part in parts), max(part.x for part in parts)
    min_y, max_y = min(part.y for part in parts), max(part.y for part in parts)
    width, height = FIRST_SCREEN
    check("全部元件坐标非负（x %d~%d, y %d~%d）"
          % (min_x, max_x, min_y, max_y), min_x >= 0 and min_y >= 0)
    check("全部元件落在首屏范围内（≤ %d×%d）" % (width, height),
          max_x <= width and max_y <= height,
          "x 到 %d，y 到 %d" % (max_x, max_y))

    view = viewport(BLANK_OUT)
    check("视口存在且左上角 = (0, 0)", view is not None
          and view[0] == 0 and view[1] == 0, str(view))

    if view is not None:
        left, top, right, bottom = view
        outside = [part.name for part in parts
                   if not (left <= part.x <= right and top <= part.y <= bottom)]
        check("视口 [%d, %d; %d, %d] 覆盖全部新元件" % view, not outside,
              "视口外：%s" % "、".join(outside))

    section("⑥ 输入画布未被改写")

    check("画布 SHA256 不变", digest(CANVAS) == canvas_hash)
    check("输出不是画布本身", BLANK_OUT.resolve() != CANVAS.resolve())


def verify_empty_canvas() -> None:
    """空画布（0 元件 0 连线）+ blank_canvas=False：视口必须自动对齐到新电路。

    这是 results\\TEST\\agent_test1.plecs 的真实场景——画布本来就是空的，
    既没有内容要保留、也没有内容可清空；此时若照抄画布自带 Location，
    新电路顶部元件会落到视口上边界之外（打开看到空白），所以 builder
    会自动把视口对齐到新电路，等价于「打开即见」。
    """

    section("⑦ 空画布（blank_canvas=False）自动对齐视口")

    empty = EMPTY_CANVAS

    if not empty.exists():
        check("空画布模型存在（%s）" % empty.name, False, "文件缺失，跳过本组")

        return

    document = PlecsDocument.load(empty)
    check("画布确实为空（0 元件 / 0 连线）",
          not document.components and not document.connections,
          "%d 元件 / %d 连线" % (len(document.components),
                                 len(document.connections)))

    empty_out = TEST_DIR / "v53_empty_canvas.plecs"
    canvas_hash = digest(empty)
    build = build_buck(empty, empty_out, VIN, INDUCTANCE, CAPACITANCE, R_LOAD,
                       FSW, DUTY, blank_canvas=False, overwrite=True)

    check("自证全过（空画布仍走 11 项校验）",
          build.ok() and len(build.checks) == 11,
          "%d 项：%s" % (len(build.checks), [item[0] for item in build.checks]))
    check("说明里写明「视口已对齐到新电路」",
          any("视口已对齐" in note for note in build.notes), str(build.notes))

    parts = build.design.parts
    view = viewport(empty_out)
    check("视口存在", view is not None, str(view))

    if view is not None:
        left, top, right, bottom = view
        outside = [part.name for part in parts
                   if not (left <= part.x <= right and top <= part.y <= bottom)]
        check("视口 [%d, %d; %d, %d] 覆盖全部 %d 个元件"
              % (*view, len(parts)), not outside,
              "视口外：%s" % "、".join(outside))
        check("视口上边界不切新电路（top ≤ 最小 y）",
              top <= min(part.y for part in parts),
              "top = %d，最小 y = %d" % (top, min(part.y for part in parts)))

    check("空画布文件未被改写（SHA256 不变）", digest(empty) == canvas_hash)
    check("输出不是空画布本身", empty_out.resolve() != empty.resolve())


def verify_rpc() -> None:
    section("⑧ PLECS 侧：载入 + 短仿真")

    try:
        socket.create_connection(("localhost", 1080), timeout=3).close()
        proxy = xmlrpc.client.ServerProxy(RPC_URL, allow_none=True)

    except OSError as exc:
        print("SKIP  PLECS XML-RPC 连不上（%s），跳过实机检查" % exc)

        return

    model = BLANK_OUT.stem

    try:
        proxy.plecs.close(model)

    except xmlrpc.client.Fault:
        pass

    code = proxy.plecs.load(str(BLANK_OUT))
    check("plecs.load 载入成功", code == 0, "返回 %r" % (code,))

    result = proxy.plecs.simulate(model, {"SolverOpts": {"TimeSpan": 0.04,
                                                         "MaxStep": 1e-6}})
    times = result.get("Time") or []
    values = result.get("Values") or []
    check("仿真返回波形（根级 Output 端口声明生效）",
          bool(times) and bool(values),
          "采样 %d / 通道 %d" % (len(times), len(values)))

    if values:
        vout = float(values[0][-1])
        expected = VIN * DUTY
        check("输出电压 ≈ Vin×duty = %.1f V" % expected,
              abs(vout - expected) <= 0.05 * expected, "实测 %.3f V" % vout)

    proxy.plecs.close(model)
    print("已关闭模型 %s" % model)


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description="V5.3 blank_canvas 实测")
    parser.add_argument("--skip-rpc", action="store_true",
                        help="跳过 PLECS XML-RPC 实机检查")
    args = parser.parse_args(argv)

    control, blank, canvas_document, originals, canvas_hash = build_both()
    verify_blank(blank, canvas_document, originals, canvas_hash)
    verify_empty_canvas()

    if not args.skip_rpc:
        verify_rpc()

    print("")
    print("=" * 78)
    print("汇总")
    print("=" * 78)

    if FAILS:
        print("× %d 项检查，%d 项失败：" % (CHECKS, len(FAILS)))

        for label in FAILS:
            print("   - %s" % label)

        return 1

    print("√ %d 项检查全部通过，0 失败" % CHECKS)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
