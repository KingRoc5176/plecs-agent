#!/usr/bin/env python3
"""check_connection_geometry.py

静态检查 .plecs 文件的连线几何：每个连接段必须严格水平或竖直。

为什么需要它
------------
PLECS 渲染连线时会**自动**把斜线段纠正成「先横后竖」或「先竖后横」，
所以模型看起来完全正常、仿真也照跑。但文件里保存的 `Points` 仍是斜的，
一旦用户拖动元件、PLECS 要重新计算连接几何，就会断言失败：

    Uncaught PLECS Exception: Implementation error:
    cannot determine the start point of connection segment 2.

而 XML-RPC 只提供 get/set/load/simulate/close/codegen/scope/analyze/statistics，
**没有任何几何读写接口**，也无法自证。于是只能在保存前做静态检查。

判据
----
把每条 Connection 展开成折线：Src 端子 → 各层 Points → Dst 端子。
相邻两点必须共享 x 或共享 y（即线段水平或竖直）。任一不满足即违规。

端子坐标由 TERMINAL_OFFSETS 表给出（相对元件 Position 的偏移）。
表里的数据来自对已收敛模型（sync_buck.plecs 三条主干 + BUCK.plecs 官方
样本）的实测校准；遇到未登记的类型/方向组合时只给 WARN，不静默通过。

用法
----
    python check_connection_geometry.py <model.plecs>

退出码 0 = 全部正交；1 = 存在违规；2 = 文件无法解析。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# --------------------------------------------------------------------------
# 端子偏移表：(Type, Direction, Flipped) -> {terminal: (dx, dy)}
# 偏移相对 Component 的 Position（元件中心）。
# --------------------------------------------------------------------------
TERMINAL_OFFSETS: dict[tuple[str, str, str], dict[int, tuple[int, int]]] = {
    ("DCVoltageSource", "up", "off"): {1: (0, -84), 2: (0, 4)},
    ("DCVoltageSource", "down", "on"): {1: (0, -110), 2: (0, 100)},
    ("DCVoltageSource", "down", "off"): {1: (0, 100), 2: (0, -110)},
    ("MosfetWithDiode", "up", "off"): {1: (0, -19), 2: (0, 21), 3: (-29, 0)},
    ("Inductor", "left", "off"): {1: (-27, 0), 2: (27, 0)},
    ("Inductor", "right", "off"): {1: (27, 0), 2: (-27, 0)},
    ("Capacitor", "down", "on"): {1: (0, -24), 2: (0, 11)},
    ("Resistor", "down", "on"): {1: (0, -19), 2: (0, 16)},
    ("Resistor", "left", "off"): {1: (-20, 0), 2: (20, 0)},
    ("Resistor", "right", "off"): {1: (20, 0), 2: (-20, 0)},
    ("Voltmeter", "up", "off"): {1: (0, -60), 2: (0, 60), 3: (40, 0)},
    ("Voltmeter", "down", "on"): {1: (0, 60), 2: (0, -60), 3: (-40, 0)},
    ("Ground", "right", "off"): {1: (0, 0)},
    ("Ground", "up", "off"): {1: (0, 0)},
    ("Ground", "down", "off"): {1: (0, 0)},
    ("PulseGenerator", "right", "off"): {1: (20, 0)},
    ("Function", "right", "off"): {1: (-25, 0), 2: (25, 0)},
    ("Output", "right", "off"): {1: (-10, 0)},
}

BLOCK_RE = re.compile(r"([A-Za-z_]\w*)\s*\{")


def iter_blocks(text: str):
    """按出现顺序 yield (keyword, body, span_start, span_end) 的块。

    body 是花括号内部文本。**外层块与内层块都会 yield**（文件根是
    `Plecs { ... }`，所有 Component/Connection 都在它内部），调用方按
    keyword 过滤即可。推进位置取 `{` 之后而非配对 `}`，否则根块会把
    全文吞掉、内部一块都取不到。
    """
    index = 0
    length = len(text)
    while index < length:
        match = BLOCK_RE.search(text, index)
        if not match:
            return
        keyword = match.group(1)
        start = match.end()
        depth = 1
        cursor = start
        while cursor < length and depth:
            char = text[cursor]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            cursor += 1
        yield keyword, text[start : cursor - 1], match.start(), cursor
        index = match.end()


def iter_direct_blocks(text: str):
    """只 yield **直接子**块（跳过嵌套），用于解析 Branch 树避免重复。"""
    index = 0
    length = len(text)
    while index < length:
        match = BLOCK_RE.search(text, index)
        if not match:
            return
        keyword = match.group(1)
        start = match.end()
        depth = 1
        cursor = start
        while cursor < length and depth:
            char = text[cursor]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            cursor += 1
        yield keyword, text[start : cursor - 1]
        index = cursor


def field(body: str, name: str):
    """取 body 里第一个 `name 值` 的值（值可带引号）。"""
    match = re.search(rf"^[ \t]*{name}[ \t]+(.+?)[ \t]*$", body, re.M)
    return match.group(1).strip() if match else None


def unquote(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def parse_points(raw: str | None) -> list[tuple[int, int]]:
    """解析 `[100, 161]` / `[130, 88; 165, 88]`（分号分隔多点）。"""
    if not raw:
        return []
    inner = raw.strip()
    if inner.startswith("["):
        inner = inner[1:]
    if inner.endswith("]"):
        inner = inner[:-1]
    points: list[tuple[int, int]] = []
    for chunk in inner.split(";"):
        piece = chunk.strip()
        if not piece:
            continue
        x_text, y_text = piece.split(",")
        points.append((int(x_text), int(y_text)))
    return points


def parse_components(text: str) -> dict[str, dict]:
    """返回 {元件名: {type, position, direction, flipped}}。"""
    components: dict[str, dict] = {}
    for keyword, body, _, _ in iter_blocks(text):
        if keyword != "Component":
            continue
        name = unquote(field(body, "Name"))
        pos_raw = field(body, "Position")
        if not name or not pos_raw:
            continue
        x_text, y_text = pos_raw.strip().strip("[]").split(",")
        components[name] = {
            "type": unquote(field(body, "Type")),
            "position": (int(x_text), int(y_text)),
            "direction": (field(body, "Direction") or "right").strip(),
            "flipped": (field(body, "Flipped") or "off").strip(),
        }
    return components


def parse_branch(body: str) -> dict:
    """递归解析一个 Branch 块（只取直接子分支，避免重复）。"""
    children = [
        parse_branch(child_body)
        for keyword, child_body in iter_direct_blocks(body)
        if keyword == "Branch"
    ]
    return {
        "points": parse_points(field(body, "Points")),
        "dst_component": unquote(field(body, "DstComponent")),
        "dst_terminal": field(body, "DstTerminal"),
        "children": children,
    }


def parse_connection(body: str) -> dict:
    src_component = unquote(field(body, "SrcComponent"))
    src_terminal = field(body, "SrcTerminal")
    return {
        "src_component": src_component,
        "src_terminal": int(src_terminal) if src_terminal else None,
        "points": parse_points(field(body, "Points")),
        "branches": [
            parse_branch(child_body)
            for keyword, child_body in iter_direct_blocks(body)
            if keyword == "Branch"
        ],
    }


def terminal_xy(components: dict[str, dict], name: str, terminal: int):
    """返回端子绝对坐标；元件或端子未登记时返回 (None, 原因)。"""
    component = components.get(name)
    if component is None:
        return None, f"元件 {name!r} 不在模型里"
    key = (component["type"], component["direction"], component["flipped"])
    offsets = TERMINAL_OFFSETS.get(key)
    if offsets is None:
        return None, f"未登记的类型组合 {key}"
    if terminal not in offsets:
        return None, f"{component['type']} 未登记端子 {terminal}"
    offset_x, offset_y = offsets[terminal]
    position_x, position_y = component["position"]
    return (position_x + offset_x, position_y + offset_y), ""


def expand_paths(connection: dict) -> list[dict]:
    """把一条 Connection 展开成若干条「完整折线」。

    每条折线 = Src 端子 + 顶层 Points + 逐层 Branch 的 Points + Dst 端子。
    同一层若有多个 Branch，则每个 Dst 各得一条折线（共享父级前缀）。
    """
    results: list[dict] = []

    def walk(points, branches, trail):
        current = list(points)
        for index, branch in enumerate(branches):
            label = f"{trail}[{index}]->{branch['dst_component']}.{branch['dst_terminal']}"
            # Branch 自带的 Points 是通往它自己 Dst 的那一段，必须先并入路径
            branch_path = current + list(branch["points"])
            if branch["dst_component"]:
                results.append(
                    {
                        "points": branch_path,
                        "dst": (branch["dst_component"], branch["dst_terminal"]),
                        "label": label,
                    }
                )
            if branch["children"]:
                walk(branch_path, branch["children"], label)

    walk(list(connection["points"]), connection["branches"], "src")
    return results


def check_file(path: Path) -> tuple[list[str], list[str]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    components = parse_components(text)
    violations: list[str] = []
    warnings: list[str] = []

    for index, (keyword, body, _, _) in enumerate(iter_blocks(text)):
        if keyword != "Connection":
            continue

        # 信号线允许 Simulink 风格斜直连（PLECS 信号线本来就是直线）；
        # 正交性只约束电气线（斜电气线拖动元件时会触发 PLECS 内部断言）。
        if (field(body, "Type") or "").strip() == "Signal":
            continue

        connection = parse_connection(body)
        src = connection["src_component"]
        src_terminal = connection["src_terminal"]
        src_xy, src_reason = terminal_xy(components, src, src_terminal)
        if src_xy is None:
            warnings.append(f"Connection#{index} 源端子跳过：{src}.{src_terminal} {src_reason}")
            continue

        for expanded in expand_paths(connection):
            dst_name, dst_terminal = expanded["dst"]
            dst_xy, dst_reason = terminal_xy(components, dst_name, int(dst_terminal))
            if dst_xy is None:
                warnings.append(
                    f"Connection#{index} 目标端子跳过：{dst_name}.{dst_terminal} {dst_reason}"
                )
                continue

            path = [src_xy]
            for point in expanded["points"]:
                path.append(point)
            path.append(dst_xy)

            for step, (a, b) in enumerate(zip(path, path[1:]), start=1):
                if a[0] != b[0] and a[1] != b[1]:
                    violations.append(
                        f"Connection#{index} {src}.{src_terminal} -> "
                        f"{dst_name}.{dst_terminal} 第 {step} 段斜线：{a} -> {b}"
                    )
            for point in expanded["points"]:
                if not isinstance(point, tuple):
                    violations.append(f"Connection#{index} 内部解析异常：{point!r}")

    return violations, warnings


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("用法：python check_connection_geometry.py <model.plecs>")
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"文件不存在：{path}")
        return 2

    violations, warnings = check_file(path)
    print(f"检查文件：{path}")

    for message in warnings:
        print(f"  WARN  {message}")
    for message in violations:
        print(f"  FAIL  {message}")

    if violations:
        print(f"\n结论：发现 {len(violations)} 处非正交线段 —— 拖动元件会触发 PLECS 内部断言。")
        return 1
    print(f"\n结论：全部线段正交（WARN {len(warnings)} 条）。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

