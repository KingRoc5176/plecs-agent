"""V5.1 元件自动连线的实测（只读源模型 + 只写新副本 + PLECS 实际打开）。

验证链：
    1. 源模型 = V5.0 放置结果 results\\TEST\\v50_place_test.plecs
       （53 个元件 / 33 条连线 / 13 个电气网络；Rtest1、Ctest1 未连线）
    2. 端子证据：Resistor/Capacitor 可用端子来自同类型元件的真实连线，
       子系统元件（Continuous PID Controller）用自带的 Terminal 子块——证明
       端子数不是一律 2 个
    3. 单条接口 connect_components 先写临时副本，回读确认后删除
    4. 批量接口 connect_components_batch 生成 results\\TEST\\v51_wire_test.plecs：
       Rtest1:2 — Ctest1:1（带 3 个折点）+ Ctest1:2 — Rtest1:1（无折点，PLECS 直连）
    5. 回读校验：原有 33 条连线一字不改、只多出 2 个 Connection 块、
       两端子在同一个电气网络、串联而不是短路、折点与写入一致
    6. 负向用例：元件不存在 / 非法端子 / 重复连线 / 错误坐标 / 自连 /
       类型不存在 / 覆盖源模型 / 覆盖已有输出——全部拒绝且不落盘
    7. 用 PLECS（XML-RPC plecs.load）实际打开生成的模型，读回两个元件，
       并核对实验模型参数在打开前后完全未变

运行：python -m agent.logs.v51_wire_test [--skip-rpc]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import socket
import xmlrpc.client
from pathlib import Path

from agent.plecs.component_placer import PlecsDocument, describe_model
from agent.plecs.component_wirer import (WireError, component_terminals,
                                        connect_components,
                                        connect_components_batch,
                                        coordinate_grid, describe_wiring,
                                        electrical_nets, list_connections,
                                        same_net, terminal_info)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# 测试产物统一落 results\TEST\_test（与用户电路隔离，可整目录删除后重跑重建）
TEST_DIR = PROJECT_ROOT / "results" / "TEST" / "_test"
TEST_DIR.mkdir(parents=True, exist_ok=True)
SOURCE = TEST_DIR / "v50_place_test.plecs"
OUTPUT = TEST_DIR / "v51_wire_test.plecs"
SINGLE = TEST_DIR / "tmp_v51_single.plecs"
SCRATCH = TEST_DIR / "tmp_v51_negative.plecs"

RPC_URL = "http://localhost:1080"
EXPERIMENT_MODEL = "双向DCDC_agent_v3_test"
OUTPUT_MODEL = OUTPUT.stem

# Rtest1 @ (250, 900) 朝右、Ctest1 @ (450, 900) 朝下；折点全部落在模型网格（5）上
WAYPOINTS = [(350, 900), (350, 850), (450, 850)]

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


def read_lines(path: Path) -> list:
    return path.read_text(encoding="utf-8").split("\n")


def _root_name(path: Path) -> str:
    """解出模型根 Name（文件里是 base64(UTF-8)）。"""

    for line in read_lines(path):
        if line.strip().startswith("Name base64"):
            return base64.b64decode(line.split('"')[1]).decode("utf-8")

    return ""


def drop_ranges(lines: list, ranges) -> list:
    """去掉被插入的行区间（1-based，含两端）。"""

    skip = set()

    for start, stop in ranges:
        skip.update(range(start - 1, stop))

    return [line for index, line in enumerate(lines) if index not in skip]


# ---------------------------------------------------------------------------
# 1) 源模型（V5.0 放置结果）
# ---------------------------------------------------------------------------

def verify_source():
    section("① 源模型（V5.0 放置结果，只读）")

    source_hash = digest(SOURCE)
    document = PlecsDocument.load(SOURCE)
    names = {block.name for block in document.components}
    nets = electrical_nets(SOURCE)

    print(describe_model(SOURCE))
    print(describe_wiring(document))
    print("坐标网格：%d" % coordinate_grid(SOURCE))

    check("源模型里 Rtest1 存在", "Rtest1" in names)
    check("源模型里 Ctest1 存在", "Ctest1" in names)
    check("源模型元件数 = 53", len(document.components) == 53,
          str(len(document.components)))
    check("源模型连线数 = 33（占位基线）", len(document.connections) == 33,
          str(len(document.connections)))
    check("源模型电气网络数 = 13", len(nets) == 13, str(len(nets)))
    check("Rtest1:2 与 Ctest1:1 在连线前不属于同一电气网络",
          not same_net(SOURCE, "Rtest1", 2, "Ctest1", 1))
    check("Rtest1:1 与 Ctest1:2 在连线前不属于同一电气网络",
          not same_net(SOURCE, "Rtest1", 1, "Ctest1", 2))
    check("源模型读取过程没有改动文件", digest(SOURCE) == source_hash)

    return source_hash


# ---------------------------------------------------------------------------
# 2) 端子证据（不能假定所有元件都只有两个端子）
# ---------------------------------------------------------------------------

def verify_terminals():
    section("② 端子编号的证据（来自真实连线与 Terminal 子块）")

    resistor = terminal_info(SOURCE, "Rtest1")
    capacitor = terminal_info(SOURCE, "Ctest1")
    ammeter = terminal_info(SOURCE, "Am1")
    pid = terminal_info(SOURCE, "Continuous PID\nController")

    print("Rtest1  → %s" % resistor.describe())
    print("Ctest1  → %s" % capacitor.describe())
    print("Am1     → %s" % ammeter.describe())
    print("PID     → %s" % pid.describe())

    check("Rtest1(Resistor) 可用端子 = [1, 2]",
          list(resistor.allowed) == [1, 2], str(list(resistor.allowed)))
    check("Ctest1(Capacitor) 可用端子 = [1, 2]",
          list(capacitor.allowed) == [1, 2], str(list(capacitor.allowed)))
    check("Rtest1 的端子证据来自同类型元件的真实连线",
          "Resistor" in resistor.source and "1, 2" in resistor.source,
          resistor.source)
    check("Am1(Ammeter) 观测到 3 个端子（说明不是都只有 2 个）",
          list(ammeter.allowed) == [1, 2, 3], str(list(ammeter.allowed)))
    check("子系统元件 PID 的端子来自自带 Terminal 子块（12 个端口）",
          len(pid.declared) == 12 and "Terminal" in pid.source,
          pid.source)

    all_terminals = component_terminals(SOURCE)
    check("component_terminals() 覆盖全部 53 个元件",
          len(all_terminals) == 53, str(len(all_terminals)))


# ---------------------------------------------------------------------------
# 3) 单条接口
# ---------------------------------------------------------------------------

def verify_single():
    section("③ 单条接口 connect_components（写临时副本后删除）")

    if SINGLE.exists():
        SINGLE.unlink()

    wire = connect_components(SOURCE, "Rtest1", 2, "Ctest1", 1,
                              WAYPOINTS, output_path=SINGLE)
    print(wire.describe())

    for note in wire.notes:
        print("  注：%s" % note)

    written = PlecsDocument.load(SINGLE)

    check("单条接口写出了文件", SINGLE.is_file())
    check("单条接口回读：连线数 33 → 34",
          len(written.connections) == 34, str(len(written.connections)))
    check("单条接口回读：Rtest1:2 与 Ctest1:1 同一电气网络",
          same_net(SINGLE, "Rtest1", 2, "Ctest1", 1))
    check("单条接口回读：折点与写入一致",
          _points_of(SINGLE, "Rtest1", 2, "Ctest1", 1) == [tuple(point)
                                                           for point in WAYPOINTS],
          str(_points_of(SINGLE, "Rtest1", 2, "Ctest1", 1)))
    check("单条接口生成的文件根 Name = 输出文件主名（避免与源模型重名）",
          _root_name(SINGLE) == SINGLE.stem, _root_name(SINGLE))

    SINGLE.unlink()
    check("临时副本已删除", not SINGLE.exists())


# ---------------------------------------------------------------------------
# 4) 批量接口 → 最终交付文件
# ---------------------------------------------------------------------------

def verify_batch():
    section("④ 批量接口 connect_components_batch → v51_wire_test.plecs")

    if OUTPUT.exists():
        OUTPUT.unlink()

    wires = connect_components_batch(SOURCE, [
        {"component_a": "Rtest1", "port_a": 2,
         "component_b": "Ctest1", "port_b": 1, "waypoints": WAYPOINTS},
        {"component_a": "Ctest1", "port_a": 2,
         "component_b": "Rtest1", "port_b": 1},
    ], output_path=OUTPUT)

    for wire in wires:
        print(wire.describe())

        for note in wire.notes:
            print("  注：%s" % note)

    check("批量接口写好 2 条连线", len(wires) == 2, str(len(wires)))
    check("第 1 条带 3 个折点", len(wires[0].points) == 3,
          str(wires[0].points))
    check("第 2 条不带折点（交给 PLECS 直连）", not wires[1].points,
          str(wires[1].points))

    return wires


def _points_of(model_path, component_a, port_a, component_b, port_b) -> list:
    """读回某对端子之间的折点（无向）。"""

    wanted = {(component_a, port_a), (component_b, port_b)}

    for connection in list_connections(model_path):
        for target in connection["targets"]:
            pair = {(connection["src"], connection["src_terminal"]),
                    (target["component"], target["terminal"])}

            if pair == wanted:
                return [tuple(point) for point in target["points"]]

    return []


# ---------------------------------------------------------------------------
# 5) 回读校验：电气网络 + 原有内容保留
# ---------------------------------------------------------------------------

def verify_output(source_hash: str, wires) -> None:
    section("⑤ 回读校验：是否真的连成同一个电气网络 / 原有内容是否保留")

    before = PlecsDocument.load(SOURCE)
    after = PlecsDocument.load(OUTPUT)
    before_names = {block.name for block in before.components}
    after_names = {block.name for block in after.components}
    nets = electrical_nets(OUTPUT)

    print(describe_wiring(OUTPUT))
    print("电气网络（共 %d 个）：" % len(nets))

    for index, net in enumerate(nets, start=1):
        print("  网络 %-2d（%d 个端子）：%s"
              % (index, net["size"],
                 ", ".join("%s:%d" % tuple(item) for item in net["terminals"])))

    check("生成的模型里 Rtest1 仍在", "Rtest1" in after_names)
    check("生成的模型里 Ctest1 仍在", "Ctest1" in after_names)
    check("原有 53 个元件一个不少", after_names == before_names,
          str(sorted(before_names ^ after_names)))
    check("连线数 33 → 35", len(after.connections) == 35,
          str(len(after.connections)))
    check("电气网络数 13 → 15", len(nets) == 15, str(len(nets)))

    check("Rtest1:2 与 Ctest1:1 处于同一个电气网络",
          same_net(OUTPUT, "Rtest1", 2, "Ctest1", 1))
    check("Ctest1:2 与 Rtest1:1 处于同一个电气网络",
          same_net(OUTPUT, "Ctest1", 2, "Rtest1", 1))
    check("Rtest1:1 与 Rtest1:2 不在同一个网络（是串联，不是短路）",
          not same_net(OUTPUT, "Rtest1", 1, "Rtest1", 2))
    check("Ctest1:1 与 Ctest1:2 不在同一个网络（是串联，不是短路）",
          not same_net(OUTPUT, "Ctest1", 1, "Ctest1", 2))

    pair = [net for net in nets if ("Rtest1", 2) in net["terminals"]]

    check("含 Rtest1:2 的网络正好是 {Rtest1:2, Ctest1:1}",
          len(pair) == 1 and pair[0]["size"] == 2
          and pair[0]["terminals"] == [("Ctest1", 1), ("Rtest1", 2)],
          str(pair))

    check("折点回读一致（第 1 条）",
          _points_of(OUTPUT, "Rtest1", 2, "Ctest1", 1)
          == [tuple(point) for point in WAYPOINTS],
          str(_points_of(OUTPUT, "Rtest1", 2, "Ctest1", 1)))
    check("折点回读一致（第 2 条无折点）",
          _points_of(OUTPUT, "Ctest1", 2, "Rtest1", 1) == [])

    check("原有 33 条连线逐条一致（类型/起点/端子/终点/折点/行号）",
          list_connections(SOURCE) == list_connections(OUTPUT)[:33])

    after_lines = drop_ranges(read_lines(OUTPUT), [wire.line_range
                                                   for wire in wires])
    before_lines = read_lines(SOURCE)

    check("去掉新增的 2 个 Connection 块后，行数与源文件相同",
          len(after_lines) == len(before_lines),
          "%d vs %d" % (len(after_lines), len(before_lines)))

    diffs = [(index + 1, old, new) for index, (old, new)
             in enumerate(zip(before_lines, after_lines)) if old != new]

    check("除根 Name 行外，其余内容与源文件逐行一致（没有夹带修改）",
          len(diffs) == 1 and diffs[0][1].strip().startswith("Name"),
          str([(item[0], item[1][:24]) for item in diffs[:3]]))

    name_ok = False

    if len(diffs) == 1:
        name_ok = _root_name(OUTPUT) == OUTPUT_MODEL

    check("被改写的根 Name 解码后 = 输出文件主名（避免与源模型重名）", name_ok)

    print("新增的 Connection 块：")
    output_lines = read_lines(OUTPUT)

    for wire in wires:
        start, stop = wire.line_range
        print("  —— %s:%d — %s:%d" % (wire.src, wire.src_terminal,
                                       wire.dst, wire.dst_terminal))

        for offset, line in enumerate(output_lines[start - 1:stop], start=start):
            print("  %4d| %s" % (offset, line))

    check("源模型文件在整个过程中没有被改动", digest(SOURCE) == source_hash)


# ---------------------------------------------------------------------------
# 6) 负向用例：必须拒绝且不落盘
# ---------------------------------------------------------------------------

def _expect_reject(label: str, fragment: str, func) -> None:
    if SCRATCH.exists():
        SCRATCH.unlink()

    try:
        func()

    except WireError as exc:
        message = str(exc)
        check(label, fragment in message and not SCRATCH.exists(),
              "拒绝：%s" % message.replace("\n", " "))

    except Exception as exc:                                        # noqa: BLE001
        check(label, False, "抛出的是 %s 而不是 WireError：%s"
              % (type(exc).__name__, exc))

    else:
        check(label, False, "没有拒绝（应当抛 WireError）")


def verify_negative() -> None:
    section("⑥ 负向用例：不存在的元件 / 非法端子 / 重复连线 / 错误坐标")

    output_hash = digest(OUTPUT)
    source_hash = digest(SOURCE)

    if SCRATCH.exists():
        SCRATCH.unlink()

    _expect_reject("拒绝：元件不存在", "元件不存在",
                   lambda: connect_components(SOURCE, "Rnotexist", 1,
                                              "Ctest1", 1, output_path=SCRATCH))
    _expect_reject("拒绝：Resistor 没有端子 9（证据来自模型）", "没有端子 9",
                   lambda: connect_components(SOURCE, "Rtest1", 9, "Ctest1", 1,
                                              output_path=SCRATCH))
    _expect_reject("拒绝：端子号 0", "必须 ≥ 1",
                   lambda: connect_components(SOURCE, "Rtest1", 0, "Ctest1", 1,
                                              output_path=SCRATCH))
    _expect_reject("拒绝：端子号不是整数", "必须是整数",
                   lambda: connect_components(SOURCE, "Rtest1", "1.5",
                                              "Ctest1", 1, output_path=SCRATCH))
    _expect_reject("拒绝：已有同一端子对（同向）", "已经存在连线",
                   lambda: connect_components(OUTPUT, "Rtest1", 2, "Ctest1", 1,
                                              output_path=SCRATCH))
    _expect_reject("拒绝：已有同一端子对（反向）", "已经存在连线",
                   lambda: connect_components(OUTPUT, "Ctest1", 1, "Rtest1", 2,
                                              output_path=SCRATCH))
    _expect_reject("拒绝：同一元件的同一端子自连", "自连",
                   lambda: connect_components(SOURCE, "Rtest1", 1, "Rtest1", 1,
                                              output_path=SCRATCH))
    _expect_reject("拒绝：折点不在模型坐标网格上", "网格",
                   lambda: connect_components(SOURCE, "Rtest1", 2, "Ctest1", 1,
                                              [(351, 900)], output_path=SCRATCH))
    _expect_reject("拒绝：折点不是整数", "必须是整数",
                   lambda: connect_components(SOURCE, "Rtest1", 2, "Ctest1", 1,
                                              [(350.5, 900)],
                                              output_path=SCRATCH))
    _expect_reject("拒绝：折点不是数字", "不是数字",
                   lambda: connect_components(SOURCE, "Rtest1", 2, "Ctest1", 1,
                                              [("x", 900)], output_path=SCRATCH))
    _expect_reject("拒绝：折点重复", "折点重复",
                   lambda: connect_components(SOURCE, "Rtest1", 2, "Ctest1", 1,
                                              [(350, 900), (350, 900)],
                                              output_path=SCRATCH))
    _expect_reject("拒绝：模型里不存在的连线类型 Cable", "Type Cable",
                   lambda: connect_components(SOURCE, "Rtest1", 2, "Ctest1", 1,
                                              wire_type="Cable",
                                              output_path=SCRATCH))
    _expect_reject("拒绝：输出路径 = 源模型（不覆盖原模型）", "拒绝覆盖",
                   lambda: connect_components(SOURCE, "Rtest1", 2, "Ctest1", 1,
                                              output_path=SOURCE))
    _expect_reject("拒绝：批量请求内部重复端子对", "重复端子对",
                   lambda: connect_components_batch(
                       SOURCE,
                       [{"component_a": "Rtest1", "port_a": 2,
                         "component_b": "Ctest1", "port_b": 1},
                        {"component_a": "Ctest1", "port_a": 1,
                         "component_b": "Rtest1", "port_b": 2}],
                       output_path=SCRATCH))

    connect_components(SOURCE, "Rtest1", 2, "Ctest1", 1, output_path=SCRATCH)

    try:
        connect_components(SOURCE, "Rtest1", 2, "Ctest1", 1,
                           output_path=SCRATCH)

    except WireError as exc:
        check("拒绝：输出文件已存在且未 overwrite", "已存在" in str(exc),
              "拒绝：%s" % exc)

    else:
        check("拒绝：输出文件已存在且未 overwrite", False, "没有拒绝")

    if SCRATCH.exists():
        SCRATCH.unlink()

    check("负向用例全部未落盘（临时输出不存在）", not SCRATCH.exists())
    check("负向用例没有改动交付文件", digest(OUTPUT) == output_hash)
    check("负向用例没有改动源模型（含「输出=源模型」用例）",
          digest(SOURCE) == source_hash)


# ---------------------------------------------------------------------------
# 7) PLECS 侧验证（XML-RPC）
# ---------------------------------------------------------------------------

def _proxy():
    socket.setdefaulttimeout(120)

    return xmlrpc.client.ServerProxy(RPC_URL, allow_none=True)


def _get(proxy, path: str) -> dict:
    return {str(item[0]): str(item[1]) for item in proxy.plecs.get(path)}


def _snapshot(proxy, model_name: str, names: list) -> dict:
    snapshot = {}

    for name in names:
        try:
            snapshot[name] = _get(proxy, "%s/%s" % (model_name, name))

        except Exception as exc:                                    # noqa: BLE001
            snapshot[name] = {"__error__": str(exc)}

    return snapshot


def verify_plecs() -> None:
    section("⑦ 用 PLECS 实际打开生成的模型（XML-RPC）")

    proxy = _proxy()
    # 实验模型里没有 Rtest1 / Ctest1（它们是 V5.0 在副本里新放置的元件），
    # 所以快照只取两模型共有的元件
    names = [block.name for block in PlecsDocument.load(SOURCE).components
             if block.name not in ("Rtest1", "Ctest1")]

    try:
        before = _snapshot(proxy, EXPERIMENT_MODEL, names)

    except Exception as exc:                                        # noqa: BLE001
        before = {}
        print("实验模型 %s 快照失败（跳过该项）：%s" % (EXPERIMENT_MODEL, exc))

    broken = [name for name, data in before.items()
              if isinstance(data, dict) and "__error__" in data]
    print("实验模型快照：%d 个元件（打开前）" % len(before))

    if before:
        check("实验模型当前在 PLECS 中可读", not broken, str(broken[:3]))

    output_hash = digest(OUTPUT)

    try:
        rc = proxy.plecs.load(str(OUTPUT))

    except xmlrpc.client.Fault as exc:
        check("plecs.load 生成模型", False, "Fault：%s" % exc.faultString)

        return

    except Exception as exc:                                        # noqa: BLE001
        check("plecs.load 生成模型", False, "%r" % (exc,))

        return

    print("plecs.load(%s) 返回 %r" % (OUTPUT.name, rc))
    check("PLECS 接受并打开了生成的模型（load 无异常）", True)

    rtest = _get(proxy, "%s/Rtest1" % OUTPUT_MODEL)
    ctest = _get(proxy, "%s/Ctest1" % OUTPUT_MODEL)
    r4 = _get(proxy, "%s/R4" % OUTPUT_MODEL)

    print("PLECS 读回 Rtest1 → %s" % rtest)
    print("PLECS 读回 Ctest1 → %s" % ctest)
    print("PLECS 读回 R4（原有元件）→ %s" % r4)

    check("PLECS 中 Rtest1 类型 = Resistor", rtest.get("Type") == "Resistor")
    check("PLECS 中 Rtest1 的 R = 12.5", rtest.get("R") == "12.5",
          str(rtest.get("R")))
    check("PLECS 中 Ctest1 类型 = Capacitor", ctest.get("Type") == "Capacitor")
    check("PLECS 中 Ctest1 的 C = 100e-6",
          abs(float(ctest.get("C", "nan")) - 100e-6) < 1e-12,
          str(ctest.get("C")))
    check("PLECS 中新模型里原有元件 R4 仍在且 R = 30", r4.get("R") == "30",
          str(r4))

    models = proxy.plecs.statistics().get("models", [])
    entry = [item for item in models if item.get("id") == OUTPUT_MODEL]
    print("PLECS 打开的模型里与本文件对应的条目：%s" % (entry or "未找到"))

    check("PLECS 的模型列表里出现 %s 且指向我们的文件" % OUTPUT_MODEL,
          bool(entry) and OUTPUT.name in entry[0].get("filename", ""),
          str(entry[:1]))
    check("PLECS 报告该模型状态正常（未处于 error 状态）",
          bool(entry) and "error" not in entry[0].get("state", ""),
          str(entry[:1]))
    check("PLECS 打开模型后没有回写我们的文件（哈希不变）",
          digest(OUTPUT) == output_hash)

    try:
        proxy.plecs.close(OUTPUT_MODEL)
        print("已关闭生成的模型：%s" % OUTPUT_MODEL)

    except Exception as exc:                                        # noqa: BLE001
        print("关闭模型失败（不影响结论）：%s" % exc)

    if before:
        during = _snapshot(proxy, EXPERIMENT_MODEL, names)
        changed = [name for name in names if during.get(name) != before.get(name)]
        check("新模型打开期间，实验模型参数完全未变", during == before,
              str(changed[:5]))

    print("")
    print("说明：PLECS 的 XML-RPC 没有网表/保存接口（实测 plecs.save 不可用，"
          "且对非法端子也不报错），")
    print("      因此「是否同一电气网络」由 ⑤ 的结构证据给出："
          "Src/Dst 端子字段的并查集 + 与源文件逐行 diff。")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="V5.1 连线功能实测")
    parser.add_argument("--skip-rpc", action="store_true",
                        help="跳过 PLECS 侧验证")
    args = parser.parse_args(argv)

    if not SOURCE.is_file():
        print("源模型不存在：%s（先跑 agent/logs/v50_place_test.py）" % SOURCE)

        return 2

    source_hash = verify_source()
    verify_terminals()
    verify_single()
    wires = verify_batch()
    verify_output(source_hash, wires)
    verify_negative()

    if not args.skip_rpc:
        verify_plecs()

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
