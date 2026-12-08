"""PLECS 元器件自动放置（V5.0 第一步：只放置元件，不连线）。

职责边界：
    - 结构模板来自**真实 .plecs 文件**：优先取同类元件的 `Component` 块作模板，
      字段顺序、`Parameter { Variable / Value / Show }` 变量列表与默认值全部照抄；
      模板里没有出现的类型退化为「基础字段 + 调用方显式给出的参数」，
      不凭空编造 XML 字段。
    - 只写新文件：默认输出 `<stem>_placed.plecs`；绝不写回 model_path，
      不调用 plecs.set / plecs.save，也不碰 PLECS 里当前打开的实验模型。
    - 生成的副本会改写根节点 `Name`（base64(UTF-8)）：PLECS 用根 `Name` 作为模型
      标识，不改名会与模板模型同名，打开时冲突（已实测确认该字段是 base64 名字）。
    - 旋转：rotation 0/90/180/270 → Direction right/down/left/up（PLECS 顺时针
      约定，Flipped 保持 off）。`.plecs` 文件只存 Direction/Flipped，读不到角度，
      因此「角度 ↔ Direction」是本模块唯一的约定性映射，视觉方向以 PLECS 显示为准。
    - 端口：文件里没有端子坐标，只有 `Connection / Branch` 的连线端点与折点，
      所以 connection_map() 提供的是**真实存在的连线几何与端子连接关系**，
      供下一步自动连线使用，不推算并不存在的端子坐标。
"""

from __future__ import annotations

import base64
import codecs
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# 常量（写法全部对齐真实 .plecs 文件）
# ---------------------------------------------------------------------------

ROTATION_DIRECTIONS = {0: "right", 90: "down", 180: "left", 270: "up"}
DIRECTION_ROTATIONS = {value: key for key, value in ROTATION_DIRECTIONS.items()}
ROTATIONS = tuple(sorted(ROTATION_DIRECTIONS))

COMPONENT_BLOCK = "Component"
CONNECTION_BLOCK = "Connection"
PARAMETER_BLOCK = "Parameter"

COMPONENT_INDENT = 4          # `    Component {`
FIELD_WIDTH = 14              # `      Type          Resistor`：键名左对齐宽度
PARAMETER_INDENT = 6          # `      Parameter {`
PARAMETER_FIELD_WIDTH = 14    # `        Variable      "R"`

DEFAULT_SHOW = "on"
DEFAULT_FLIPPED = "off"
DEFAULT_LABEL_POSITION = "east"

# 一个元件块里本模块会覆盖的字段（其余字段原样保留）
BASE_FIELDS = ("Type", "Name", "Show", "Position", "Direction",
               "Flipped", "LabelPosition")

ENCODING = "utf-8"

_BLOCK_OPEN_RE = re.compile(r"^(\s*)([A-Za-z][A-Za-z0-9_ ]*?)\s*\{\s*$")
_FIELD_RE = re.compile(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)\s+(.*?)\s*$")
_QUOTED_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
_POINT_RE = re.compile(r"^\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]$")
_ROOT_NAME_RE = re.compile(r'^(\s*)Name\s+(base64\s+)?"')


class PlacementError(RuntimeError):
    """放置失败：模板缺失 / 名称重复 / 参数名不存在 / 输出路径不合法。"""


# ---------------------------------------------------------------------------
# 文本格式化
# ---------------------------------------------------------------------------

def _strip_quotes(value: str) -> str:
    """去掉值两端的引号（PLECS 里字符串值一律带引号）。"""

    text = (value or "").strip()
    match = _QUOTED_RE.fullmatch(text)

    return match.group(1) if match else text


def _quote(value) -> str:
    return '"%s"' % value


def _format_field(key: str, value: str, indent: int,
                  width: int = FIELD_WIDTH) -> str:
    return "%s%s%s" % (" " * indent, key.ljust(width), value)


def _block_header(key: str, indent: int) -> str:
    return "%s%s {" % (" " * indent, key)


def _brace_delta(line: str) -> int:
    """统计一行里未被引号包住的 `{` `}` 数量差（避免长字符串干扰）。"""

    cleaned = _QUOTED_RE.sub('""', line)

    return cleaned.count("{") - cleaned.count("}")


def _block_end(lines: list[str], start: int, end: int) -> int:
    """start 行是 `key {`，返回与之配对的 `}` 行序号。"""

    depth = 0

    for index in range(start, end):
        depth += _brace_delta(lines[index])

        if depth <= 0:
            return index

    raise PlacementError("第 %d 行开始的块没有闭合" % (start + 1))


def _parse_point(text: str):
    match = _POINT_RE.match((text or "").strip())

    if not match:
        return None

    return (int(round(float(match.group(1)))), int(round(float(match.group(2)))))


def _parse_point_list(text: str) -> list[tuple[int, int]]:
    """`Points [595, 595]` → [(595, 595)]；多折点 `[735, 145; 735, 95]` → 两个点。

    文件里一条线的折点写在同一行、用 `;` 分隔（实测样例
    `[510, 135; 465, 135; 465, 155]`），这里按真实写法切分。
    """

    raw = (text or "").strip()

    if not raw:
        return []

    point = _parse_point(raw)

    if point:
        return [point]

    points = []

    for chunk in raw.strip("[]").split(";"):
        pair = _parse_point("[" + chunk.strip() + "]")

        if pair:
            points.append(pair)

    return points


def _to_int(value, default=None):
    try:
        return int(round(float(_strip_quotes(str(value)))))

    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# 块结构（保留文件原始顺序，只替换需要改的字段）
# ---------------------------------------------------------------------------

@dataclass
class FieldItem:
    """元件块里的一行 `Key   value`。"""

    key: str
    value: str


@dataclass
class BlockItem:
    """元件块里的子块（Parameter / Terminal / Axis ...），保留原始文本行。"""

    key: str
    lines: list[str]
    fields: dict[str, str]

    @property
    def variable(self) -> str:
        return _strip_quotes(self.fields.get("Variable", ""))

    @property
    def value(self) -> str:
        return _strip_quotes(self.fields.get("Value", ""))

    def children(self) -> list:
        return _parse_items(self.lines, 1, len(self.lines) - 1)


def _direct_fields(block_lines: list[str]) -> dict[str, str]:
    """子块内部的直接字段（depth==1 的 `Key value` 行）。"""

    fields: dict[str, str] = {}
    depth = 0

    for line in block_lines:
        depth += _brace_delta(line)

        if depth == 1:
            match = _FIELD_RE.match(line)

            if match:
                fields[match.group(2)] = match.group(3)

    return fields


def _parse_items(lines: list[str], start: int, end: int) -> list:
    """把 [start, end) 区间切成 FieldItem / BlockItem 序列（保持原顺序）。"""

    items: list = []
    index = start

    while index < end:
        line = lines[index]

        if not line.strip():
            index += 1
            continue

        match = _BLOCK_OPEN_RE.match(line)

        if match:
            stop = _block_end(lines, index, end)
            child = list(lines[index:stop + 1])
            items.append(BlockItem(match.group(2).strip(), child,
                                   _direct_fields(child)))
            index = stop + 1
            continue

        match = _FIELD_RE.match(line)

        if match:
            key, value = match.group(2), match.group(3)

            # 跨行引号值（例如 base64 长串）
            while value.count('"') % 2 == 1 and index + 1 < end:
                index += 1
                value = value + "\n" + lines[index].strip()

            items.append(FieldItem(key, value))

        index += 1

    return items


def _new_parameter_block(variable: str, value,
                         indent: int = PARAMETER_INDENT) -> BlockItem:
    """按文件里的真实写法新建一个 `Parameter { Variable / Value / Show }`。"""

    lines = [
        _block_header(PARAMETER_BLOCK, indent),
        _format_field("Variable", _quote(variable), indent + 2,
                      PARAMETER_FIELD_WIDTH),
        _format_field("Value", _quote(value), indent + 2, PARAMETER_FIELD_WIDTH),
        _format_field("Show", "off", indent + 2, PARAMETER_FIELD_WIDTH),
        " " * indent + "}",
    ]
    fields = {"Variable": _quote(variable), "Value": _quote(value),
              "Show": "off"}

    return BlockItem(PARAMETER_BLOCK, lines, fields)


@dataclass
class ComponentBlock:
    """一个元件（`Component { ... }`）的解析结果，同时可作为渲染副本。

    设计要点：`raw_lines` 保存**原始文本行**，放置时只在原文上打补丁
    （改 Type/Name/Show/Position/Direction/Flipped/LabelPosition 与指定
    Parameter 的 Value），其余内容——包括 Scope 这类带多行 base64 的子块——
    逐字节保留，避免“重新渲染”破坏不认识的字段。
    """

    component_type: str
    name: str
    position: tuple[int, int]
    direction: str
    flipped: str
    show: str
    label_position: str
    parameters: list[tuple[str, str]]      # [(Variable, Value)]，顺序同文件
    source: str = ""                       # 引用型元件（Type Reference）的 SrcComponent
    raw_lines: list[str] = field(repr=False, default_factory=list)

    start_line: int = 0
    end_line: int = 0

    # -- 查询 ---------------------------------------------------------

    @property
    def rotation(self):
        return DIRECTION_ROTATIONS.get(self.direction)

    def parameter(self, variable: str):
        for name, value in self.parameters:
            if name == variable:
                return value

        return None

    def parameter_names(self) -> list[str]:
        return [name for name, _ in self.parameters]

    def parameters_dict(self) -> dict:
        return {name: value for name, value in self.parameters}

    def render(self, indent: int = COMPONENT_INDENT) -> list[str]:
        """输出块文本：原文（已打补丁）优先，新建块则按 indent 缩进。"""

        if self.raw_lines:
            return list(self.raw_lines)

        return _render_new_block(self, indent)

    def as_dict(self) -> dict:
        return {
            "type": self.component_type,
            "name": self.name,
            "position": [self.position[0], self.position[1]],
            "rotation": self.rotation,
            "direction": self.direction,
            "flipped": self.flipped,
            "label_position": self.label_position,
            "parameters": self.parameters_dict(),
            "line_range": [self.start_line + 1, self.end_line + 1],
        }

    def describe(self) -> str:
        params = ", ".join("%s=%s" % (name, value)
                           for name, value in self.parameters) or "无参数"

        return "%s(%s) @(%d, %d) rotation=%s %s" % (
            self.name, self.component_type, self.position[0], self.position[1],
            self.rotation, params)


@dataclass
class Placement:
    """一次放置的结果（写入磁盘之后才有意义）。"""

    output_path: Path
    model_name: str
    component: ComponentBlock
    template: str | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "output_path": str(self.output_path),
            "model_name": self.model_name,
            "template": self.template,
            "component": self.component.as_dict(),
            "notes": list(self.notes),
        }

    def describe(self) -> str:
        origin = ("模板 %s" % self.template) if self.template else "通用块（无同类模板）"

        return "%s → %s（%s）" % (self.component.describe(),
                                  self.output_path.name, origin)


# ---------------------------------------------------------------------------
# .plecs 文档：解析（只读）+ 插入新元件 + 另存为
# ---------------------------------------------------------------------------

def _render_new_block(block: "ComponentBlock", indent: int) -> list[str]:
    """没有原文可打补丁时（模板里不存在的类型），按真实字段顺序新建块。"""

    out = [_block_header(COMPONENT_BLOCK, indent)]
    inner = indent + 2
    out.append(_format_field("Type", block.component_type, inner))
    out.append(_format_field("Name", _quote(block.name), inner))
    out.append(_format_field("Show", block.show, inner))
    out.append(_format_field("Position", "[%d, %d]" % block.position, inner))
    out.append(_format_field("Direction", block.direction, inner))
    out.append(_format_field("Flipped", block.flipped, inner))
    out.append(_format_field("LabelPosition", block.label_position, inner))

    for variable, value in block.parameters:
        out.extend(_new_parameter_block(variable, value, inner).lines)

    out.append(" " * indent + "}")

    return out


def _patch_direct_field(lines: list[str], key: str, value: str) -> bool:
    """把块内**直接层**的 `key value` 行改值（保持缩进与对齐列）。"""

    depth = 0

    for index, line in enumerate(lines):
        if index == 0:
            depth = _brace_delta(line)
            continue

        if depth == 1:
            match = _FIELD_RE.match(line)

            if match and match.group(2) == key:
                indent = len(line) - len(line.lstrip(" "))
                lines[index] = _format_field(key, value, indent)

                return True

        depth += _brace_delta(line)

    return False


def _direct_field_insert_index(lines: list[str]) -> int:
    """直接层最后一个字段之后、第一个子块之前的位置。"""

    depth = 0
    insert_at = len(lines) - 1

    for index, line in enumerate(lines):
        if index == 0:
            depth = _brace_delta(line)
            continue

        if depth == 1 and line.strip().endswith("{"):
            return index

        depth += _brace_delta(line)

    return insert_at


def _ensure_direct_field(lines: list[str], key: str, value: str) -> None:
    """字段存在则改值，不存在则按同样对齐补一行（不猜测值格式）。"""

    if _patch_direct_field(lines, key, value):
        return

    position = _direct_field_insert_index(lines)
    sample = lines[position - 1] if position > 1 else ""
    indent = len(sample) - len(sample.lstrip(" ")) or COMPONENT_INDENT + 2
    lines.insert(position, _format_field(key, value, indent))


def _patch_parameter_value(lines: list[str], variable: str, value: str) -> bool:
    """把 `Parameter { Variable "X" ... Value ".." }` 的 Value 改成新值。"""

    index = 1

    while index < len(lines) - 1:
        if lines[index].strip() == "%s {" % PARAMETER_BLOCK:
            stop = _block_end(lines, index, len(lines))
            block = list(lines[index:stop + 1])
            fields = _direct_fields(block)

            if _strip_quotes(fields.get("Variable", "")) == variable:
                _patch_direct_field(block, "Value", _quote(value))
                lines[index:stop + 1] = block

                return True

            index = stop + 1
            continue

        index += 1

    return False


def _component_fields(block_lines: list[str]) -> dict[str, str]:
    """元件块直接层字段（跳过子块与多行字符串续行）。"""

    fields: dict[str, str] = {}
    depth = 0

    for index, line in enumerate(block_lines):
        if index == 0:
            depth = _brace_delta(line)
            continue

        if depth == 1:
            match = _FIELD_RE.match(line)

            if match and not match.group(3).strip().endswith("{"):
                fields[match.group(2)] = match.group(3)

        depth += _brace_delta(line)

    return fields


def _component_parameters(block_lines: list[str]) -> list[tuple[str, str]]:
    parameters: list[tuple[str, str]] = []
    index = 1

    while index < len(block_lines) - 1:
        if block_lines[index].strip() == "%s {" % PARAMETER_BLOCK:
            stop = _block_end(block_lines, index, len(block_lines))
            fields = _direct_fields(block_lines[index:stop + 1])
            parameters.append((_strip_quotes(fields.get("Variable", "")),
                               _strip_quotes(fields.get("Value", ""))))
            index = stop + 1
            continue

        index += 1

    return parameters


def _make_component(lines: list[str], start: int, stop: int) -> ComponentBlock:
    raw = list(lines[start:stop + 1])
    fields = _component_fields(raw)
    position = _parse_point(fields.get("Position", ""))

    if position is None:
        raise PlacementError("第 %d 行的元件没有可解析的 Position：%r"
                             % (start + 1, fields.get("Position")))

    return ComponentBlock(
        component_type=_strip_quotes(fields.get("Type", "")),
        name=_strip_quotes(fields.get("Name", "")),
        position=position,
        direction=_strip_quotes(fields.get("Direction", "")),
        flipped=_strip_quotes(fields.get("Flipped", "")),
        show=_strip_quotes(fields.get("Show", "")),
        label_position=_strip_quotes(fields.get("LabelPosition", "")),
        parameters=_component_parameters(raw),
        source=_strip_quotes(fields.get("SrcComponent", "")),
        raw_lines=raw,
        start_line=start,
        end_line=stop,
    )


def _walk_branch(branch: BlockItem, points: list, links: list) -> None:
    """展开 Connection 里的 Branch 树 → [{to, to_terminal, points}]。"""

    children = branch.children()
    fields = {item.key: item.value for item in children
              if isinstance(item, FieldItem)}
    own_points = _parse_point_list(fields.get("Points", ""))
    seq = points + own_points
    dst = _strip_quotes(fields.get("DstComponent", ""))
    dst_terminal = _to_int(fields.get("DstTerminal"))

    if dst:
        links.append({"to": dst, "to_terminal": dst_terminal,
                      "points": list(seq)})

    for child in children:
        if isinstance(child, BlockItem) and child.key == "Branch":
            _walk_branch(child, seq, links)


def _parse_branch_tree(branch: BlockItem) -> dict:
    """把 `Branch { ... }` 解析成嵌套节点（**保留纯分叉节点**）。

    为什么不能复用 `_walk_branch`：那个函数只保留「带 DstComponent 的叶子」，
    把 `Points` 只用于拼接祖先路径。而真实模型
    `three_phase_inverter_delta_emi.plecs` 的 `V_dc1:1` 网是

        Branch { Points [400,100]        ← 纯分叉节点，没有 DstComponent
          Branch { Points [700,100]      ← 纯分叉节点
            Branch { Points [1100,100] Dst Q3:1 }
            Branch { Dst Q1:1 }          ← 挂在 700 上
          }
          Branch { Dst Vm_dc:1 }         ← 挂在 400 上
        }
        Branch { Dst Q5:1 }              ← 挂在顶层线段上

    「哪个元件挂在哪一层」正是 PLECS 判定图线的依据，纯分叉节点一旦丢失，
    重建出来的线就会挂在错误的点上，PLECS 报
    `Fault -32500: Unconnected terminals overlapped by other elements`
    （实测：把连接段换回原样后立即仿真通过，见 `_rtC`）。
    """

    children = branch.children()
    fields = {item.key: item.value for item in children
              if isinstance(item, FieldItem)}

    node = {
        "points": _parse_point_list(fields.get("Points", "")),
        "to": _strip_quotes(fields.get("DstComponent", "")),
        "to_terminal": _to_int(fields.get("DstTerminal")),
        "children": [],
    }

    for child in children:
        if isinstance(child, BlockItem) and child.key == "Branch":
            node["children"].append(_parse_branch_tree(child))

    return node


def _parse_connections(lines: list[str]) -> list[dict]:
    connections = []
    index = 0

    while index < len(lines):
        line = lines[index]

        if line.strip() == "%s {" % CONNECTION_BLOCK:
            stop = _block_end(lines, index, len(lines))
            items = _parse_items(lines, index + 1, stop + 1)
            fields = {item.key: item.value for item in items
                      if isinstance(item, FieldItem)}
            links: list[dict] = []
            start_points = _parse_point_list(fields.get("Points", ""))
            dst = _strip_quotes(fields.get("DstComponent", ""))
            branch_tree = []

            if dst:
                links.append({"to": dst,
                              "to_terminal": _to_int(fields.get("DstTerminal")),
                              "points": list(start_points)})

            for item in items:
                if isinstance(item, BlockItem) and item.key == "Branch":
                    _walk_branch(item, start_points, links)
                    branch_tree.append(_parse_branch_tree(item))

            connections.append({
                "type": _strip_quotes(fields.get("Type", "")),
                "src": _strip_quotes(fields.get("SrcComponent", "")),
                "src_terminal": _to_int(fields.get("SrcTerminal")),
                "links": links,
                # 原始几何的忠实副本：顶层 Points + 完整 Branch 树。
                # `links` 是「展开成一条条到终点的路径」，用在 connection_map()
                # 这类拓扑查询里；`top_points`/`branch_tree` 是给
                # 「原样写回」用的，二者用途不同，所以都留着。
                "top_points": list(start_points),
                "branch_tree": branch_tree,
                "line_range": [index + 1, stop + 1],
            })
            index = stop + 1
            continue

        index += 1

    return connections


class PlecsDocument:
    """一个 .plecs 文件的只读视图：解析元件/连线，并在另存时插入新块。"""

    def __init__(self, path: Path, text: str) -> None:

        self.path = Path(path)
        self.bom = text.startswith("\ufeff")
        body = text[1:] if self.bom else text
        self.newline = "\r\n" if "\r\n" in body else "\n"
        self.trailing_newline = body.endswith(("\n", "\r"))
        self.lines = body.replace("\r\n", "\n").split("\n")

        if self.lines and self.lines[-1] == "":
            self.lines.pop()

        self.components: list[ComponentBlock] = self._parse_components()
        self.by_name = {c.name: c for c in self.components}
        self._connections: list[dict] | None = None

    # -- 加载 ---------------------------------------------------------

    @classmethod
    def load(cls, model_path) -> "PlecsDocument":
        path = Path(model_path)

        if not path.is_file():
            raise PlacementError("模型文件不存在：%s" % path)

        raw = path.read_bytes()

        try:
            text = (codecs.decode(raw, "utf-8-sig") if raw.startswith(codecs.BOM_UTF8)
                    else raw.decode(ENCODING))

        except UnicodeDecodeError as exc:
            raise PlacementError("无法按 UTF-8 解码模型文件 %s：%s"
                                 % (path, exc)) from exc

        return cls(path, text)

    # -- 解析 ---------------------------------------------------------

    def _parse_components(self) -> list[ComponentBlock]:
        blocks = []
        index = 0

        while index < len(self.lines):
            line = self.lines[index]
            indent = len(line) - len(line.lstrip(" "))

            if line.strip() == "%s {" % COMPONENT_BLOCK and indent == COMPONENT_INDENT:
                stop = _block_end(self.lines, index, len(self.lines))
                blocks.append(_make_component(self.lines, index, stop))
                index = stop + 1
                continue

            index += 1

        return blocks

    @property
    def connections(self) -> list[dict]:
        if self._connections is None:
            self._connections = _parse_connections(self.lines)

        return self._connections

    def types(self) -> list[str]:
        return sorted({c.component_type for c in self.components})

    def template_for(self, component_type: str,
                     template_name: str | None = None) -> ComponentBlock | None:
        """取同类元件的真实结构作模板（可用 template_name 指定具体元件）。"""

        if template_name:
            block = self.by_name.get(template_name)

            if block is None:
                raise PlacementError("模板元件不存在：%s（可选：%s）"
                                     % (template_name, ", ".join(sorted(self.by_name))))

            if block.component_type != component_type:
                raise PlacementError("模板元件 %s 的类型是 %s，不是 %s"
                                     % (template_name, block.component_type,
                                        component_type))

            return block

        for block in self.components:
            if block.component_type == component_type:
                return block

        return None

    def require_unique_name(self, name: str) -> None:
        text = (name or "").strip()

        if not text:
            raise PlacementError("元件名不能为空")

        if '"' in text or any(ch in text for ch in "\r\n"):
            raise PlacementError("元件名不能包含引号或换行：%r" % name)

        if text in self.by_name:
            raise PlacementError("元件名已存在：%s（模型现有 %d 个元件）"
                                 % (text, len(self.components)))

    def connection_map(self) -> dict:
        """元件端子 → 文件里真实记录的连线（对端元件 / 端点 / 折点）。

        注意：`.plecs` 不保存“端子本体坐标”，这里给出的是**连线的真实几何**
        与端子之间的连接关系（下一步自动连线要用），不做任何坐标推算。
        """

        result: dict[str, dict] = {}

        for connection in self.connections:
            src = connection["src"]
            src_terminal = connection["src_terminal"]

            for link in connection["links"]:
                if src:
                    result.setdefault(src, {}).setdefault(
                        src_terminal, []).append({
                            "to": link["to"],
                            "to_terminal": link["to_terminal"],
                            "points": list(link["points"]),
                        })

                if link["to"]:
                    result.setdefault(link["to"], {}).setdefault(
                        link["to_terminal"], []).append({
                            "to": src,
                            "to_terminal": src_terminal,
                            "points": list(reversed(link["points"])),
                        })

        return result

    # -- 写入 ---------------------------------------------------------

    def name_line_index(self) -> int:
        """根节点 `Name base64 "..."` 所在行（PLECS 用该名字标识模型）。"""

        for index, line in enumerate(self.lines):
            if line.strip() == "%s {" % COMPONENT_BLOCK:
                break

            if _ROOT_NAME_RE.match(line):
                return index

        raise PlacementError("找不到模型根节点 Name 行：%s" % self.path)

    def insert_index(self) -> int:
        """插入位置：第一个 Connection 之前；没有连线则插在根块收尾 } 之前。"""

        for index, line in enumerate(self.lines):
            if line.strip() == "%s {" % CONNECTION_BLOCK:
                return index

        for index in range(len(self.lines) - 1, -1, -1):
            if self.lines[index].strip() == "}":
                return index

        raise PlacementError("模型结构异常：找不到根块收尾的 }")

    def build(self, blocks: list[ComponentBlock],
              model_name: str | None = None) -> str:
        """在内存里生成新模型文本（不写盘）。"""

        lines = list(self.lines)
        insert_at = self.insert_index()
        new_lines: list[str] = []

        for block in blocks:
            new_lines.extend(block.render())

        lines[insert_at:insert_at] = new_lines

        if model_name:
            index = self.name_line_index()
            match = _ROOT_NAME_RE.match(lines[index])
            indent = match.group(1)
            prefix = match.group(2) or ""
            payload = base64.b64encode(model_name.encode(ENCODING)).decode("ascii")
            lines[index] = "%sName %s%s" % (indent, prefix, _quote(payload))

        text = self.newline.join(lines)

        if self.trailing_newline:
            text += self.newline

        return ("\ufeff" if self.bom else "") + text

    def save(self, output_path, blocks: list[ComponentBlock],
             model_name: str | None = None, overwrite: bool = False) -> Path:
        """另存为新文件（默认拒绝覆盖已存在的文件）。"""

        target = Path(output_path)

        if target.resolve() == self.path.resolve():
            raise PlacementError("拒绝覆盖模板模型本身：%s" % target)

        if target.exists() and not overwrite:
            raise PlacementError("输出文件已存在：%s（需显式 overwrite=True）"
                                 % target)

        text = self.build(blocks, model_name=model_name)
        target.parent.mkdir(parents=True, exist_ok=True)

        handle = tempfile.NamedTemporaryFile("wb", delete=False,
                                             dir=str(target.parent),
                                             prefix=target.name + ".",
                                             suffix=".tmp")
        temp_path = Path(handle.name)

        try:
            handle.write(text.encode(ENCODING))
            handle.close()
            os.replace(temp_path, target)

        except OSError as exc:
            handle.close()

            if temp_path.exists():
                temp_path.unlink()

            raise PlacementError("写入 %s 失败：%s" % (target, exc)) from exc

        return target


# ---------------------------------------------------------------------------
# 放置：模板驱动的元件块构造
# ---------------------------------------------------------------------------

@dataclass
class PlacementSpec:
    """一次放置请求（batch 与单件共用）。"""

    component_type: str
    name: str
    x: int
    y: int
    rotation: int = 0
    parameters: dict | None = None
    template_name: str | None = None
    label_position: str | None = None
    show: str = DEFAULT_SHOW
    flipped: str = DEFAULT_FLIPPED

    @classmethod
    def from_value(cls, value) -> "PlacementSpec":
        if isinstance(value, PlacementSpec):
            return value

        if isinstance(value, dict):
            data = dict(value)

        elif isinstance(value, (list, tuple)):
            # (component_type, name, x, y[, rotation[, parameters]])
            keys = ("component_type", "name", "x", "y", "rotation", "parameters")
            data = dict(zip(keys, value))

        else:
            raise PlacementError("无法识别的放置请求：%r" % (value,))

        for key in ("component_type", "name", "x", "y"):
            if key not in data:
                raise PlacementError("放置请求缺少字段 %s：%r" % (key, value))

        return cls(
            component_type=str(data["component_type"]),
            name=str(data["name"]),
            x=int(data["x"]),
            y=int(data["y"]),
            rotation=int(data.get("rotation") or 0),
            parameters=data.get("parameters") or None,
            template_name=data.get("template_name"),
            label_position=data.get("label_position"),
            show=str(data.get("show") or DEFAULT_SHOW),
            flipped=str(data.get("flipped") or DEFAULT_FLIPPED),
        )

    def validate(self) -> None:
        if not self.component_type.strip():
            raise PlacementError("元件类型不能为空")

        if self.rotation not in ROTATION_DIRECTIONS:
            raise PlacementError("旋转角度只支持 %s，收到 %r"
                                 % (list(ROTATIONS), self.rotation))

        if self.parameters is not None and not isinstance(self.parameters, dict):
            raise PlacementError("parameters 必须是 {参数名: 值} 字典")


def _derive_block(document: PlecsDocument, spec: PlacementSpec):
    """按模板构造新元件块 → (ComponentBlock, 模板元件名|None, notes)。"""

    template = document.template_for(spec.component_type, spec.template_name)
    notes: list[str] = []
    values = [(str(var), str(value).strip())
              for var, value in (spec.parameters or {}).items()]

    if template is None:
        notes.append("模板模型里没有 %s：退化为「基础字段 + 调用方参数」的通用块；"
                     "未给出的参数由 PLECS 自身默认值决定（本模块不猜测）"
                     % spec.component_type)
        block = ComponentBlock(
            component_type=spec.component_type,
            name=spec.name,
            position=(spec.x, spec.y),
            direction=ROTATION_DIRECTIONS[spec.rotation],
            flipped=spec.flipped,
            show=spec.show,
            label_position=spec.label_position or DEFAULT_LABEL_POSITION,
            parameters=list(values),
        )

        return block, None, notes

    known = template.parameter_names()
    unknown = [var for var, _ in values if var not in known]

    if unknown:
        raise PlacementError(
            "%s 没有参数 %s（可用：%s）"
            % (spec.component_type, ", ".join(unknown),
               ", ".join(known) or "无"))

    raw = list(template.raw_lines)
    _ensure_direct_field(raw, "Type", spec.component_type)
    _ensure_direct_field(raw, "Name", _quote(spec.name))
    _ensure_direct_field(raw, "Show", spec.show)
    _ensure_direct_field(raw, "Position", "[%d, %d]" % (spec.x, spec.y))
    _ensure_direct_field(raw, "Direction", ROTATION_DIRECTIONS[spec.rotation])
    _ensure_direct_field(raw, "Flipped", spec.flipped)

    if spec.label_position:
        _ensure_direct_field(raw, "LabelPosition", spec.label_position)

    for variable, value in values:
        if not _patch_parameter_value(raw, variable, value):
            raise PlacementError("模板元件 %s 里找不到参数 %s 的 Value 行"
                                 % (template.name, variable))

    override_values = dict(values)
    parameters = [(var, override_values.get(var, value))
                  for var, value in template.parameters]
    notes.append("结构模板取自同类元件 %s（字段与 Parameter 列表照抄原文，"
                 "只改目标字段/参数值）" % template.name)

    block = ComponentBlock(
        component_type=spec.component_type,
        name=spec.name,
        position=(spec.x, spec.y),
        direction=ROTATION_DIRECTIONS[spec.rotation],
        flipped=spec.flipped,
        show=spec.show,
        label_position=spec.label_position or template.label_position,
        parameters=parameters,
        raw_lines=raw,
    )

    return block, template.name, notes


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------

def _resolve_target(model_path: Path, output_path, model_name: str | None):
    if output_path is None:
        target = model_path.with_name("%s_placed%s" % (model_path.stem,
                                                       model_path.suffix))
    else:
        target = Path(output_path)

    return target, (model_name or target.stem)


def place_component(model_path, component_type: str, name: str, x: int, y: int,
                    rotation: int = 0, parameters: dict | None = None, *,
                    output_path=None, template_name: str | None = None,
                    label_position: str | None = None,
                    show: str = DEFAULT_SHOW,
                    flipped: str = DEFAULT_FLIPPED,
                    model_name: str | None = None,
                    overwrite: bool = False) -> Placement:
    """在 model_path 的**副本**里新增一个元件，返回 Placement。

    参数
    ----
    model_path      模板模型（只读，绝不写回）
    component_type  PLECS 元件类型，如 Resistor / Capacitor / Inductor / MosfetWithDiode
    name            新元件名（模型内必须唯一）
    x, y            原理图坐标（整数，单位与 PLECS 一致）
    rotation        0 / 90 / 180 / 270 → Direction right / down / left / up
    parameters      {参数名: 值}，参数名必须是模板里真实存在的（否则报错，避免拼错）
    output_path     输出文件；缺省为 `<stem>_placed.plecs`
    model_name      新模型根名称；缺省为输出文件的主文件名
    overwrite       输出文件已存在时是否覆盖（默认 False）
    """

    spec = PlacementSpec.from_value({
        "component_type": component_type, "name": name, "x": x, "y": y,
        "rotation": rotation, "parameters": parameters,
        "template_name": template_name, "label_position": label_position,
        "show": show, "flipped": flipped,
    })
    placements = place_components(model_path, [spec], output_path=output_path,
                                  model_name=model_name,
                                  overwrite=overwrite)

    return placements[0]


def place_components(model_path, specs, *, output_path=None,
                     model_name: str | None = None,
                     overwrite: bool = False) -> list[Placement]:
    """一次写入多个元件（同一次磁盘写入，任何一个不合法则整体不写）。"""

    document = PlecsDocument.load(model_path)
    target, resolved_name = _resolve_target(document.path, output_path,
                                            model_name)
    blocks: list[tuple[ComponentBlock, str | None, list[str]]] = []
    pending: set[str] = set()

    for value in specs:
        spec = PlacementSpec.from_value(value)
        spec.validate()
        document.require_unique_name(spec.name)

        if spec.name in pending:
            raise PlacementError("同一次放置里名称重复：%s" % spec.name)

        pending.add(spec.name)
        blocks.append(_derive_block(document, spec))

    document.save(target, [block for block, _, _ in blocks],
                  model_name=resolved_name, overwrite=overwrite)

    return [Placement(target, resolved_name, block, template, notes)
            for block, template, notes in blocks]


def list_components(model_path) -> list[ComponentBlock]:
    """只读：列出模型里全部元件（名称/类型/坐标/旋转/参数）。"""

    return list(PlecsDocument.load(model_path).components)


def component_types(model_path) -> list[str]:
    """只读：模型里出现过的元件类型（可作模板的类型集合）。"""

    return PlecsDocument.load(model_path).types()


def connection_map(model_path) -> dict:
    """只读：元件端子 → 文件里真实记录的连线（为下一步自动连线预留）。

    返回 {元件名: {端子号: [{"to": 对端元件, "to_terminal": 对端端子,
                            "points": [(x, y), ...]}]}}；
    `points` 是文件里该连线的端点/折点，不是 PLECS 端子本体坐标。
    """

    return PlecsDocument.load(model_path).connection_map()


def unique_name(taken, base: str) -> str:
    """在已占用名称集合里取一个不冲突的名字：base, base_2, base_3 ..."""

    names = set(taken)
    stem = base.strip() or "Comp"

    if stem not in names:
        return stem

    index = 2

    while "%s_%d" % (stem, index) in names:
        index += 1

    return "%s_%d" % (stem, index)


def is_position_free(model_path, x: int, y: int, min_gap: int = 60) -> dict:
    """只读：检查 (x, y) 附近是否已有元件（仅提示，不阻止放置）。"""

    document = PlecsDocument.load(model_path) if not isinstance(
        model_path, PlecsDocument) else model_path
    nearest = None

    for block in document.components:
        distance = abs(block.position[0] - x) + abs(block.position[1] - y)

        if nearest is None or distance < nearest[1]:
            nearest = (block.name, distance)

    return {
        "free": nearest is None or nearest[1] >= min_gap,
        "nearest": nearest[0] if nearest else None,
        "distance": nearest[1] if nearest else None,
        "min_gap": min_gap,
    }


def describe_model(model_path) -> str:
    """只读：一行摘要（元件数 / 类型 / 连线数），用于日志。"""

    document = PlecsDocument.load(model_path)

    return ("%s：%d 个元件、%d 条连线、%d 种类型（%s）"
            % (document.path.name, len(document.components),
               len(document.connections), len(document.types()),
               ", ".join(document.types())))


# ---------------------------------------------------------------------------
# CLI（只读检查用）
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="PLECS 元件放置工具（只读检查 / 生成新模型副本）")
    parser.add_argument("--model", required=True, help="模板 .plecs 文件")
    parser.add_argument("--list", action="store_true", help="列出元件与连线摘要")

    args = parser.parse_args(argv)
    document = PlecsDocument.load(args.model)
    print(describe_model(document.path))

    if args.list:
        print("")

        for block in document.components:
            print("  " + block.describe())

    return 0


if __name__ == "__main__":                                        # pragma: no cover
    raise SystemExit(main())
