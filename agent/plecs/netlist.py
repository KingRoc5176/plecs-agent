"""原理图 ⇄ 文本网表（V7.12）：把 `.plecs` 反解成可读网表，再原样生成回去。

为什么是这个模块
----------------
PLECS 的 `plecs.codegen` 产出的是**求解器**（离散化矩阵 + 换流回调），
元件类型、参数、端子、坐标全部不进代码，因而不可逆（实测见
`results/TEST/codegen_probe/`）。真正可逆的文本表示是 `.plecs` 自己的
元件表 + 连接表，本模块把它抽成一份紧凑、可读、可 diff 的网表：

    S1   MosfetWithDiode  @200,300  rot=0  R_on="10m"
    L1   Inductor         @200,400  rot=90 L="100u"

    net    S1:1 L1:2 Cdc:1
    signal G1  S1:3

元件行按 `名称 类型 @坐标 朝向 参数` 排；网络行以 `net`（电气 `Wire`）或
`signal`（控制信号 `Signal`）开头，后面是同一网络上全部 `元件:端子`。
因为 PLECS 一个端子只能被一条 `Connection` 使用，一个「网络」正好对应
「一条 Connection + N-1 个 Branch」，与 `circuit_builder.link_from_net`
的语义完全一致，可以直接喂回 `build_circuit`。

可逆性边界（本模块的 `compare` 就是用来量这件的）
--------------------------------------------------
电气语义（元件类型/参数/端子连通性）**不丢**；以下三项**会丢**，因为它们
根本不在 `.plecs` 的元件/连接字段里，只存在于几何层：

- 连线折点（`Points`）与分支树的嵌套顺序；
- `LabelPosition` / `Show` 等显示字段（`Show` 例外：本模块保留）；
- 子系统的内部结构（顶层之外的 `Component` 不在扫描范围）。

所以 `compare` 只判**电气等价**，并把几何差异如实列为「已知丢失」，不假装
能逐字节还原。

用法
----
    python -m agent.plecs.netlist --model 某模型.plecs              # 打印网表
    python -m agent.plecs.netlist --model a.plecs --roundtrip       # 往返自检
    python -m agent.plecs.netlist --netlist a.netlist \
        --template 空白画布.plecs --out 重建.plecs                   # 网表 → 原理图
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .circuit_builder import CircuitError, build_circuit, link_from_net
from .component_placer import (DEFAULT_FLIPPED, DIRECTION_ROTATIONS,
                               PlacementError, PlecsDocument)
from .component_wirer import (ELECTRICAL_WIRE_TYPE, SIGNAL_WIRE_TYPE,
                              electrical_nets)


NETLIST_VERSION = 1
NET_KEYWORD = "net"
SIGNAL_KEYWORD = "signal"

_FLIPPED_VALUES = ("on", "off")

# 元件行：<name> <Type> [src="..."] [@x,y] [rot=N] [flip=on] [key="value" ...]
# 名称/类型含空白或换行时用双引号包裹（内部 \n \r \t \\ \" 转义）。
_TOKEN_RE = re.compile(r'(@-?\d+,-?\d+|rot=\d+|flip=\w+|[^=\s]+=(?:"(?:[^"\\]|\\.)*"|\S+))')

# 元件行开头两个 token（名称、类型）：裸 token 或带引号 token
_HEAD_TOKEN_RE = re.compile(r'\s*("(?:[^"\\]|\\.)*"|[^\s]+)')

# 网络行：<关键字> <元件:端子> ...
_TERMINAL_RE = re.compile(r'^("(?:[^"\\]|\\.)*"|[^:]+):(\d+)$')
_TERMINAL_TOKEN_RE = re.compile(r'"(?:[^"\\]|\\.)*":[0-9]+|[^\s:]+:[0-9]+')

# 需要加引号才安全的名称字符
_NAME_NEEDS_QUOTE = (" ", "\t", "\r", "\n", '"')


class NetlistError(PlacementError):
    """网表解析/生成失败（语法错误、端子非法、缺少模板证据）。"""


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class NetPart:
    """网表里的一个元件：类型 + 名称 + 可选坐标朝向 + 参数。"""

    name: str
    component_type: str
    parameters: tuple = ()                 # ((参数名, 值文本), ...)
    x: int | None = None
    y: int | None = None
    rotation: int | None = None            # None = 网表未指定（交给自动布局）
    flipped: str = DEFAULT_FLIPPED
    source: str = ""                       # Reference 元件的引用目标（SrcComponent）

    def to_spec(self) -> dict:
        """转成 `build_circuit(parts=...)` 认识的一字典。"""

        spec = {"component_type": self.component_type, "name": self.name,
                "flipped": self.flipped,
                "parameters": dict(self.parameters)}

        if self.x is not None and self.y is not None:
            spec["x"], spec["y"] = self.x, self.y

        if self.rotation is not None:
            spec["rotation"] = self.rotation

        return spec


@dataclass(frozen=True)
class NetNode:
    """网表里的一张网：一组 `元件:端子` + 连线类型。"""

    terminals: tuple                       # ((元件名, 端子号), ...)
    wire_type: str = ELECTRICAL_WIRE_TYPE
    # 原始 `Connection` 几何：`(根元件, 根端子, 顶层折点, Branch 树)`。
    #
    # 只有「这张网恰好由一条原始 Connection 表达」时才非空，且 `terminals`
    # 已被排成「根端子在第一位」。重建时它让 `netlist_to_model` 能原样写回
    # 原始几何，而不是重新路由——多叉/纯分叉节点的层级位置只能这样保真，
    # 见 `component_wirer.WireSpec.tree`。
    geometry: tuple = ()
    # 原始 `Connection` 的源端子 `(元件名, 端子号)`，决定重建时的方向。
    #
    # 为什么需要它（实测）：PLECS 的 `Connection` 是**有向**的，`SrcComponent`
    # 是驱动端。网表只有「集合」语义，`_group_terminals` 又把端子排了序，
    # 于是 `OUT_VBUS:1 — Vm_dc:3` 这种信号线重建后可能变成「从顶层 Output
    # 出发」，另一端就成了悬空端子，仿真报
    # `Fault -32500: Unconnected terminals overlapped by other elements`。
    # `_rtC`（连接段逐字节取自原模型）能跑、`_rtD`（只差这一条线的方向）
    # 跑不了，就是这条差异。
    root: tuple = ()

    @property
    def is_signal(self) -> bool:
        return self.wire_type == SIGNAL_WIRE_TYPE

    def describe(self) -> str:
        return " ".join("%s:%d" % (_encode_name(pair[0]), pair[1])
                        for pair in self.terminals)

    def with_root_first(self) -> "NetNode":
        """把原始根端子排到 `terminals` 第一位（重建时根就是 Connection 的源）。"""

        root = self.root or (self.geometry[:2] if self.geometry else ())

        if not root:
            return self

        root = (root[0], root[1])

        if not self.terminals or self.terminals[0] == root:
            return self

        if root not in self.terminals:
            return self

        ordered = (root,) + tuple(pair for pair in self.terminals
                                  if pair != root)

        return NetNode(terminals=ordered, wire_type=self.wire_type,
                       geometry=self.geometry, root=self.root or root)


@dataclass
class Netlist:
    """一份网表：元件表 + 网络表。"""

    parts: tuple = ()
    nets: tuple = ()
    source: str = ""                       # 来源文件名（仅用于标题）
    notes: tuple = ()                      # 提取过程中的提醒（不进电气语义）

    # -- 查询 ---------------------------------------------------------

    def by_name(self) -> dict:
        return {part.name: part for part in self.parts}

    def stats(self) -> str:
        electrical = sum(1 for net in self.nets if not net.is_signal)
        signals = len(self.nets) - electrical
        return ("%d 个元件、%d 张网（电气 %d / 信号 %d）"
                % (len(self.parts), len(self.nets), electrical, signals))

    def terminal_count(self) -> int:
        return sum(len(net.terminals) for net in self.nets)

    # -- 渲染 ---------------------------------------------------------

    def to_text(self) -> str:
        """渲染成网表文本（可被 `from_text` 原样读回）。"""

        lines = ["# PLECS netlist v%d%s"
                 % (NETLIST_VERSION,
                    "  —— 源自 %s" % self.source if self.source else ""),
                 "# 元件：  <名称> <类型> [@x,y] [rot=N] [flip=on] [参数=\"值\" ...]",
                 "# 网络：  net|signal  <元件>:<端子> <元件>:<端子> ...",
                 ""]

        if self.parts:
            name_width = max(len(_encode_name(part.name)) for part in self.parts)
            type_width = max(len(_encode_name(part.component_type))
                             for part in self.parts)

            for part in self.parts:
                lines.append(_render_part_line(part, name_width, type_width))

            lines.append("")

        for net in self._ordered_nets():
            lines.append(_render_net_line(net))

        if self.notes:
            lines.append("")

            for note in self.notes:
                lines.append("# 注：%s" % note)

        text = "\n".join(lines).rstrip() + "\n"
        return text

    def _ordered_nets(self) -> list:
        """电气网在前、信号网在后；同类按端子数降序（大网更像"主干"）。"""

        electrical = [net for net in self.nets if not net.is_signal]
        signals = [net for net in self.nets if net.is_signal]
        electrical.sort(key=lambda net: (-len(net.terminals), net.terminals))
        signals.sort(key=lambda net: (-len(net.terminals), net.terminals))
        return electrical + signals


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------

def _quote(value: str) -> str:
    """把值渲染成带引号的 token，内部 `\\` `"` 与空白控制符一律转义。"""

    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    text = (text.replace("\r", "\\r").replace("\n", "\\n")
            .replace("\t", "\\t"))
    return '"%s"' % text


_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"'}


def _encode_name(name: str) -> str:
    """元件名/类型转 token：无空白就裸写，含空白或换行则加引号。"""

    text = str(name)

    if text and not any(char in text for char in _NAME_NEEDS_QUOTE):
        return text

    return _quote(text)


def _decode_name(token: str) -> str:
    return _unquote(token) if token.startswith('"') else token


def _render_part_line(part: NetPart, name_width: int, type_width: int) -> str:
    name_text = _encode_name(part.name)
    type_text = _encode_name(part.component_type)
    pieces = ["%s%s" % (name_text, " " * max(0, name_width - len(name_text))),
              "%s%s" % (type_text, " " * max(0, type_width - len(type_text)))]

    if part.source:
        pieces.append("src=%s" % _quote(part.source))

    if part.x is not None and part.y is not None:
        pieces.append("@%d,%d" % (part.x, part.y))

    if part.rotation is not None:
        pieces.append("rot=%d" % part.rotation)

    if part.flipped != DEFAULT_FLIPPED:
        pieces.append("flip=%s" % part.flipped)

    for name, value in part.parameters:
        pieces.append("%s=%s" % (name, _quote(value)))

    return "  ".join(pieces).rstrip()


def _render_net_line(net: NetNode) -> str:
    keyword = SIGNAL_KEYWORD if net.is_signal else NET_KEYWORD
    return "%s %s" % (keyword.ljust(6), net.describe())


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------

def _unquote(token: str) -> str:
    """去掉 `_quote` 加的双引号，按 `_ESCAPES` 反转义。"""

    if len(token) < 2 or not (token.startswith('"') and token.endswith('"')):
        return token

    text = token[1:-1]
    pieces: list = []
    index = 0

    while index < len(text):
        char = text[index]

        if char == "\\" and index + 1 < len(text):
            following = text[index + 1]
            pieces.append(_ESCAPES.get(following, following))
            index += 2
            continue

        pieces.append(char)
        index += 1

    return "".join(pieces)


def _split_tokens(rest: str, line_no: int) -> list:
    """把元件行剩余部分切成 token，并确保没有无法识别的残余。"""

    tokens = []
    consumed = 0

    for match in _TOKEN_RE.finditer(rest):
        gap = rest[consumed:match.start()]

        if gap.strip():
            raise NetlistError("第 %d 行：无法识别的片段 %r"
                               % (line_no, gap.strip()))

        tokens.append(match.group())
        consumed = match.end()

    tail = rest[consumed:]

    if tail.strip():
        raise NetlistError("第 %d 行：无法识别的片段 %r"
                           % (line_no, tail.strip()))

    return tokens


def _parse_terminal(token: str, line_no: int) -> tuple:
    match = _TERMINAL_RE.match(token)

    if match is None:
        raise NetlistError("第 %d 行：端子 %r 应写成 `元件:端子号`（如 R1:1）"
                           % (line_no, token))

    return (_decode_name(match.group(1)), int(match.group(2)))


def _scan_terminals(rest: str, line_no: int) -> list:
    """扫描网络行剩余部分，返回 [(元件名, 端子号)]；有残余就报错。"""

    terminals: list = []
    consumed = 0

    for match in _TERMINAL_TOKEN_RE.finditer(rest):
        gap = rest[consumed:match.start()]

        if gap.strip():
            raise NetlistError("第 %d 行：无法识别的片段 %r"
                               % (line_no, gap.strip()))

        terminals.append(_parse_terminal(match.group(), line_no))
        consumed = match.end()

    tail = rest[consumed:]

    if tail.strip():
        raise NetlistError("第 %d 行：无法识别的片段 %r"
                           % (line_no, tail.strip()))

    return terminals


def parse_netlist(text: str, *, source: str = "") -> Netlist:
    """把网表文本解析成 `Netlist`；任何一行不合法就整体报错（不猜）。"""

    parts: list = []
    nets: list = []
    names: set = set()

    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()

        if not line or line.startswith("#"):
            continue

        head = line.split(None, 1)[0]

        if head in (NET_KEYWORD, SIGNAL_KEYWORD):
            terminals = tuple(_scan_terminals(line[len(head):], line_no))

            if len(terminals) < 2:
                raise NetlistError("第 %d 行：%s 至少要 2 个端子，收到 %d 个"
                                   % (line_no, head, len(terminals)))
            seen: set = set()

            for pair in terminals:
                if pair in seen:
                    raise NetlistError("第 %d 行：端子 %s:%d 在同一张网里出现两次"
                                       % (line_no, pair[0], pair[1]))

                seen.add(pair)

            nets.append(NetNode(
                terminals=terminals,
                wire_type=(SIGNAL_WIRE_TYPE if head == SIGNAL_KEYWORD
                           else ELECTRICAL_WIRE_TYPE)))
            continue

        first = _HEAD_TOKEN_RE.match(line)
        second = _HEAD_TOKEN_RE.match(line, first.end())

        if second is None:
            raise NetlistError("第 %d 行：元件行至少要 `名称 类型` 两段：%r"
                               % (line_no, line))

        name = _decode_name(first.group(1))
        component_type = _decode_name(second.group(1))
        rest = line[second.end():]

        if name in names:
            raise NetlistError("第 %d 行：元件名重复：%s" % (line_no, name))

        names.add(name)

        x = y = rotation = None
        flipped = DEFAULT_FLIPPED
        part_source = ""
        parameters: dict = {}

        for token in _split_tokens(rest, line_no):

            if token.startswith("@"):
                raw_x, raw_y = token[1:].split(",", 1)
                x, y = int(raw_x), int(raw_y)
                continue

            if token.startswith("src="):
                part_source = _unquote(token.split("=", 1)[1].strip())
                continue

            if token.startswith("rot="):
                rotation = int(token.split("=", 1)[1])

                if rotation not in DIRECTION_ROTATIONS.values():
                    raise NetlistError(
                        "第 %d 行：%s 的 rot=%d 不支持，只接受 %s"
                        % (line_no, name, rotation,
                           sorted(DIRECTION_ROTATIONS.values())))
                continue

            if token.startswith("flip="):
                flipped = token.split("=", 1)[1].strip().lower()

                if flipped not in _FLIPPED_VALUES:
                    raise NetlistError("第 %d 行：%s 的 flip=%s 只接受 on/off"
                                       % (line_no, name, flipped))
                continue

            key, value = token.split("=", 1)
            key = key.strip()

            if not key:
                raise NetlistError("第 %d 行：参数名为空：%r" % (line_no, token))

            if key in parameters:
                raise NetlistError("第 %d 行：%s 的参数 %s 重复"
                                   % (line_no, name, key))

            parameters[key] = _unquote(value.strip())

        parts.append(NetPart(name=name, component_type=component_type,
                             parameters=tuple(parameters.items()),
                             x=x, y=y, rotation=rotation, flipped=flipped,
                             source=part_source))

    _validate_netlist(Netlist(parts=tuple(parts), nets=tuple(nets),
                              source=source))
    return Netlist(parts=tuple(parts), nets=tuple(nets), source=source)


def _validate_netlist(netlist: Netlist) -> None:
    """结构校验：网络引用的元件必须存在；坐标要么都有要么都没有。"""

    known = netlist.by_name()

    for part in netlist.parts:
        if (part.x is None) != (part.y is None):
            raise NetlistError("%s 的坐标要么都给（@x,y），要么都不给"
                               % part.name)

    for index, net in enumerate(netlist.nets, start=1):
        for name, _port in net.terminals:
            if name not in known:
                raise NetlistError(
                    "第 %d 张网引用了未定义的元件 %r（网表里有 %d 个元件：%s）"
                    % (index, name, len(known),
                       ", ".join(sorted(known)[:8]) +
                       (" ..." if len(known) > 8 else "")))

    owners: dict = {}

    for index, net in enumerate(netlist.nets, start=1):
        for pair in net.terminals:
            if pair in owners:
                raise NetlistError(
                    "端子 %s:%d 同时出现在第 %d 和第 %d 张网里；"
                    "PLECS 一个端子只能属于一条 Connection，"
                    "请把它们合并成同一张网"
                    % (pair[0], pair[1], owners[pair], index))

            owners[pair] = index


# ---------------------------------------------------------------------------
# .plecs → 网表
# ---------------------------------------------------------------------------

def _group_terminals(document: PlecsDocument, wire_type: str) -> list:
    """按类型做并查集，把端子聚成连通分量（每分量 = 一张网）。

    为什么是并查集而不是「一条 Connection 一张网」：PLECS 表面上禁止端子复用，
    但真实模型里仍可能出现两条 Connection 串成同一张网。并查集给出**电气等价**
    的规范形式，重建时一张网写一条 Connection + N-1 个 Branch 即可，
    与 `circuit_builder.link_from_net` 完全对齐。
    """

    parent: dict = {}

    def find(node):
        parent.setdefault(node, node)

        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]

        return node

    def union(left, right):
        root_left, root_right = find(left), find(right)

        if root_left != root_right:
            parent[root_right] = root_left

    for connection in document.connections:
        if (connection["type"] or "").strip() != wire_type:
            continue

        src, src_terminal = connection["src"], connection["src_terminal"]

        if not src or src_terminal is None:
            continue

        for link in connection["links"]:
            if not link["to"] or link["to_terminal"] is None:
                continue

            union((src, src_terminal), (link["to"], link["to_terminal"]))

    groups: dict = {}

    for node in list(parent):
        groups.setdefault(find(node), []).append(node)

    nets = [sorted(terminals) for terminals in groups.values()]
    nets.sort(key=lambda terminals: (-len(terminals), terminals))
    return nets


def _connection_geometry_index(document: PlecsDocument, wire_type: str) -> dict:
    """`frozenset(端子)` → `{"root": 根端子, "top_points": …, "tree": …}`。

    只收「端子不重复、且一条 Connection 恰好覆盖一个网」的情况：
    同一张网被多条 Connection 串起来时没有单一几何可复用，
    此时不回填（重建会退回重新路由），但绝不硬取其中一条来凑。

    `root` 对**每一条**完整 Connection 都记录：它决定重建时谁当源端子，
    而方向对信号线是硬要求（见 `NetNode.root`）。`tree` 只在对端有分支时才给，
    因为直连的折点交给常规路由更有利于自动布局后重新排线。

    实测（2026-11-12，`sync_buck.plecs` 往返）：带分支的 4 张网
    （含 `(200, 249)` 这种非 5 倍数折点）逐坐标保真；3 条**直连**网
    `V1:1—S1:1`、`INV:2—S2:3`、`Vm1:3—Out1:1` 折点被重新路由，电气仍等价、
    重建模型可载入可仿真（`Vm1` 最大 41.15 V）。这是上一条「直连交给常规
    路由」的代价，不是缺陷。
    """

    index: dict = {}

    for connection in document.connections:
        if (connection["type"] or "").strip() != wire_type:
            continue

        src, src_terminal = connection["src"], connection["src_terminal"]

        if not src or src_terminal is None:
            continue

        terminals = [(src, src_terminal)]
        complete = True

        for link in connection["links"]:
            if not link["to"] or link["to_terminal"] is None:
                complete = False
                break

            terminals.append((link["to"], link["to_terminal"]))

        if not complete or len(set(terminals)) != len(terminals):
            continue

        signature = frozenset(terminals)

        if signature in index:
            # 同一组端子出现了两条 Connection：几何/方向都不再唯一，整体放弃。
            index[signature] = {}
            continue

        index[signature] = {
            "root": (src, src_terminal),
            "top_points": tuple(connection.get("top_points") or ()),
            "tree": _branch_tree_of(connection),
        }

    return index


def _branch_tree_of(connection) -> tuple:
    """把解析出的 `branch_tree`（dict 形式）转成 `(折点, 元件, 端子, 子节点)`。"""

    nodes = []

    for node in connection.get("branch_tree") or ():
        points = tuple(tuple(point) for point in node.get("points") or ())
        children = _branch_tree_of({"branch_tree": node.get("children") or []})
        nodes.append((points, node.get("to") or "", node.get("to_terminal"),
                      children))

    return tuple(nodes)


def to_netlist(model_path, *, with_geometry: bool = True,
               with_parameters: bool = True) -> Netlist:
    """把一个 `.plecs` 原理图反解成网表（只读）。

    with_geometry   是否带上 `@x,y` 与 `rot=N`；关掉则坐标交给自动布局
    with_parameters 是否带上参数；关掉只保留「类型 + 拓扑」
    """

    document = (model_path if isinstance(model_path, PlecsDocument)
                else PlecsDocument.load(model_path))
    notes: list = []
    parts: list = []

    for block in document.components:
        rotation = None

        if with_geometry:
            rotation = DIRECTION_ROTATIONS.get((block.direction or "").strip())

            if rotation is None:
                notes.append("%s 的 Direction=%r 无法识别，朝向按未指定处理"
                             % (block.name, block.direction))

        parameters: list = []

        if with_parameters:
            for variable, value in block.parameters:

                if "\n" in value or "\r" in value:
                    notes.append("%s 的参数 %s 含换行（多为波形/图片数据），"
                                 "未写入网表" % (block.name, variable))
                    continue

                parameters.append((variable, value))

        flipped = (block.flipped or DEFAULT_FLIPPED).strip().lower()

        if flipped not in _FLIPPED_VALUES:
            notes.append("%s 的 Flipped=%r 无法识别，按 off 处理"
                         % (block.name, block.flipped))
            flipped = DEFAULT_FLIPPED

        parts.append(NetPart(
            name=block.name,
            component_type=block.component_type,
            parameters=tuple(parameters),
            x=block.position[0] if with_geometry else None,
            y=block.position[1] if with_geometry else None,
            rotation=rotation,
            flipped=flipped,
            source=block.source,
        ))

    nets: list = []

    for wire_type in (ELECTRICAL_WIRE_TYPE, SIGNAL_WIRE_TYPE):
        geometry_index = _connection_geometry_index(document, wire_type)

        for terminals in _group_terminals(document, wire_type):
            entry = geometry_index.get(frozenset(terminals)) or {}
            root = tuple(entry.get("root") or ())
            tree = tuple(entry.get("tree") or ())
            geometry = ()

            if root and tree:
                geometry = (root[0], root[1],
                            tuple(entry.get("top_points") or ()), tree)

            nets.append(NetNode(terminals=tuple(terminals),
                                wire_type=wire_type,
                                geometry=geometry,
                                root=root).with_root_first())

    dangling = sum(1 for connection in document.connections
                   if not connection["src"] or connection["src_terminal"] is None)

    if dangling:
        notes.append("有 %d 条连线没有源端子（悬空导线），未进网表" % dangling)

    netlist = Netlist(parts=tuple(parts), nets=tuple(nets),
                      source=document.path.name, notes=tuple(notes))
    _validate_netlist(netlist)
    return netlist


# ---------------------------------------------------------------------------
# 比对（round-trip 的判据）
# ---------------------------------------------------------------------------

@dataclass
class NetlistDiff:
    """两份网表的差异。`same_electrical` 只看电气语义，几何单独列。"""

    same_electrical: bool = True
    missing_parts: tuple = ()          # 左边有、右边没有
    extra_parts: tuple = ()            # 右边多出来的
    changed_types: tuple = ()          # ((名称, 左类型, 右类型), ...)
    changed_parameters: tuple = ()     # ((名称, 参数, 左值, 右值), ...)
    missing_nets: tuple = ()           # 左边有、右边没有的网
    extra_nets: tuple = ()
    missing_terminals: tuple = ()      # 左侧存在但右侧没被任何网引用的端子
    moved_parts: tuple = ()            # ((名称, 左坐标, 右坐标), ...) —— 几何，不算错
    rotated_parts: tuple = ()          # ((名称, 左朝向, 右朝向), ...)
    flipped_parts: tuple = ()
    changed_sources: tuple = ()        # ((名称, 左目标, 右目标), ...) —— 引用型元件

    def known_losses(self) -> tuple:
        """几何差异：`.plecs` 的坐标/朝向可丢，不参与电气等价判定。"""

        losses = []

        if self.moved_parts:
            losses.append("%d 个元件坐标变了" % len(self.moved_parts))

        if self.rotated_parts:
            losses.append("%d 个元件朝向变了" % len(self.rotated_parts))

        if self.flipped_parts:
            losses.append("%d 个元件翻转状态变了" % len(self.flipped_parts))

        return tuple(losses)

    def describe(self) -> str:
        lines = ["电气语义：%s" % ("等价" if self.same_electrical else "**不等价**")]

        def section(title, items, formatter=str):
            if items:
                lines.append("  %s（%d）：" % (title, len(items)))

                for item in items[:12]:
                    lines.append("    - %s" % formatter(item))

                if len(items) > 12:
                    lines.append("    ... 另有 %d 项" % (len(items) - 12))

        section("左侧独有元件", self.missing_parts)
        section("右侧多出元件", self.extra_parts)
        section("类型不一致", self.changed_types,
                lambda item: "%s：%s → %s" % item)
        section("引用目标不一致", self.changed_sources,
                lambda item: "%s：%r → %r" % item)
        section("参数不一致", self.changed_parameters,
                lambda item: "%s.%s：%r → %r" % item)
        section("左侧独有网络", self.missing_nets, _describe_net)
        section("右侧多出网络", self.extra_nets, _describe_net)
        section("悬空端子（左侧有、右侧无网）", self.missing_terminals,
                lambda item: "%s:%d" % item)

        losses = self.known_losses()

        if losses:
            lines.append("已知丢失（几何层，不影响电气等价）：%s"
                         % "；".join(losses))

            for name, before, after in self.moved_parts[:5]:
                lines.append("    ~ %s：%s → %s" % (name, before, after))

        return "\n".join(lines)


def _describe_net(signature) -> str:
    wire_type, terminals = signature
    return "%s: %s" % (wire_type, " ".join("%s:%d" % pair
                                           for pair in sorted(terminals)))


def _net_signatures(netlist: Netlist) -> set:
    return {(net.wire_type, frozenset(net.terminals)) for net in netlist.nets}


def compare_netlists(left: Netlist, right: Netlist,
                     *, check_geometry: bool = True) -> NetlistDiff:
    """比对两份网表：先判电气等价，再把几何差异如实列为「已知丢失」。"""

    left_parts, right_parts = left.by_name(), right.by_name()
    common = sorted(set(left_parts) & set(right_parts))

    changed_types = tuple(
        (name, left_parts[name].component_type,
         right_parts[name].component_type)
        for name in common
        if left_parts[name].component_type != right_parts[name].component_type)

    changed_parameters: list = []

    for name in common:
        left_parameters = dict(left_parts[name].parameters)
        right_parameters = dict(right_parts[name].parameters)

        for key in sorted(set(left_parameters) | set(right_parameters)):
            if left_parameters.get(key) != right_parameters.get(key):
                changed_parameters.append(
                    (name, key, left_parameters.get(key),
                     right_parameters.get(key)))

    changed_sources = tuple(
        (name, left_parts[name].source, right_parts[name].source)
        for name in common
        if left_parts[name].source != right_parts[name].source)

    left_nets, right_nets = _net_signatures(left), _net_signatures(right)

    left_terminals = {pair for net in left.nets for pair in net.terminals}
    right_terminals = {pair for net in right.nets for pair in net.terminals}

    moved: list = []
    rotated: list = []
    flipped: list = []

    if check_geometry:

        for name in common:
            before, after = left_parts[name], right_parts[name]

            if (before.x is not None and after.x is not None
                    and (before.x, before.y) != (after.x, after.y)):
                moved.append((name, (before.x, before.y), (after.x, after.y)))

            if (before.rotation is not None and after.rotation is not None
                    and before.rotation != after.rotation):
                rotated.append((name, before.rotation, after.rotation))

            if before.flipped != after.flipped:
                flipped.append((name, before.flipped, after.flipped))

    missing_parts = tuple(sorted(set(left_parts) - set(right_parts)))
    extra_parts = tuple(sorted(set(right_parts) - set(left_parts)))
    missing_nets = tuple(sorted(left_nets - right_nets, key=_describe_net))
    extra_nets = tuple(sorted(right_nets - left_nets, key=_describe_net))
    missing_terminals = tuple(sorted(left_terminals - right_terminals))

    same_electrical = not (missing_parts or extra_parts or changed_types
                           or changed_parameters or changed_sources
                           or missing_nets or extra_nets
                           or missing_terminals)

    return NetlistDiff(
        same_electrical=same_electrical,
        missing_parts=missing_parts, extra_parts=extra_parts,
        changed_types=changed_types,
        changed_parameters=tuple(changed_parameters),
        changed_sources=changed_sources,
        missing_nets=missing_nets, extra_nets=extra_nets,
        missing_terminals=missing_terminals,
        moved_parts=tuple(moved), rotated_parts=tuple(rotated),
        flipped_parts=tuple(flipped))


# ---------------------------------------------------------------------------
# 网表 → .plecs
# ---------------------------------------------------------------------------

def _link_from_node(index: int, net) -> "LinkSpec":
    """一张网 → 一条连接；有原始几何时把几何一并带上。

    几何存在的前提是「这张网就是一条原始 Connection」（见
    `_connection_geometry_index`）。此时根端子已在 `terminals[0]`，
    主目标取树里第一个 `DstComponent`，其余层级全部原样写回，
    `circuit_builder._route_links` 会跳过重新走线。
    """

    pairs = [list(pair) for pair in net.terminals]
    spec = link_from_net("n%d" % index, pairs, wire_type=net.wire_type)

    if not net.geometry:
        return spec

    root_component, root_terminal, top_points, tree = net.geometry

    if (root_component, root_terminal) != (spec.component_a, spec.port_a):
        # 根端子对不上说明网表顺序被改写过了：不带着错位的几何往下走。
        return spec

    first = _first_tree_target(tree)

    if first is None:
        return spec

    return replace(spec, component_b=first[0], port_b=first[1],
                   waypoints=tuple(top_points), branches=(), tree=(top_points,
                                                                   tree))


def _first_tree_target(tree):
    """树里第一个带 `DstComponent` 的端子（DFS 序）。"""

    for points, component, port, children in tree:
        if component:
            return (component, port)

        found = _first_tree_target(children)

        if found is not None:
            return found

    return None


def netlist_to_model(netlist, template_model, output_file, *,
                     overwrite: bool = False, blank_canvas: bool = True,
                     auto_layout: bool = True, model_name: str | None = None,
                     verify: bool = True):
    """把网表写成一个新的 `.plecs` 电路。

    内部完全复用 `build_circuit`：端子号必须有模板证据、一网写一条
    Connection + N-1 个 Branch、写完重解析自证。**不会**保存或覆盖模板模型。
    """

    if isinstance(netlist, (str, bytes)):
        netlist = parse_netlist(netlist.decode("utf-8") if isinstance(netlist, bytes)
                                else netlist)

    if not isinstance(netlist, Netlist):
        raise NetlistError("netlist 必须是 Netlist 或网表文本，收到 %r"
                           % type(netlist).__name__)

    references = [part.name for part in netlist.parts if part.source]

    if references:
        raise NetlistError(
            "%d 个元件是引用型（Type Reference），它们的引用目标写在 "
            "SrcComponent 而不是参数里，构建器无法凭空重建：%s。"
            "网表已如实记录了 src=，但重建需要在目标子系统存在的模型里进行"
            % (len(references),
               ", ".join(references[:6]) + (" ..." if len(references) > 6 else "")))

    parts = [part.to_spec() for part in netlist.parts]
    links = [_link_from_node(index, net)
             for index, net in enumerate(netlist.nets, start=1)]

    return build_circuit(
        template_model=template_model,
        output_file=output_file,
        parts=parts,
        links=links,
        wire_type=ELECTRICAL_WIRE_TYPE,
        overwrite=overwrite,
        blank_canvas=blank_canvas,
        model_name=model_name,
        verify=verify,
        auto_layout=auto_layout,
    )


def roundtrip(model_path, *, template_model, output_file=None,
              overwrite: bool = True):
    """原理图 → 网表 → 原理图 → 网表，返回 (左, 右, 差异, 输出路径, 构建结果)。

    判据是 `compare_netlists`：电气等价即为通过，几何差异单列。这是回答
    「`.plecs` 的网表表示到底丢不丢信息」的**实测**入口。
    """

    source = Path(model_path)
    left = to_netlist(source)
    target = Path(output_file) if output_file else source.with_name(
        source.stem + "_roundtrip.plecs")
    build = netlist_to_model(left, template_model=template_model,
                             output_file=target, overwrite=overwrite,
                             model_name=target.stem)
    right = to_netlist(target)
    return left, right, compare_netlists(left, right), target, build


def text_roundtrip(model_path, *, with_geometry: bool = True,
                   with_parameters: bool = True):
    """文本层可逆性：`.plecs → 网表 → 文本 → 网表`，返回 (左, 右, 差异, 文本)。

    与 `roundtrip` 的分工：本函数**不重建 `.plecs`**，只验证网表格式本身
    有没有信息损失，因此不受 `build_circuit` 的模板证据限制，所有模型都能跑。
    两条都通过，才说明「电气语义可经文本完整往返」。
    """

    left = to_netlist(model_path, with_geometry=with_geometry,
                      with_parameters=with_parameters)
    text = left.to_text()
    right = parse_netlist(text, source=left.source)
    return left, right, compare_netlists(left, right), text



# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

# 空画布模板：优先用仓库自己的 results\TEST（按本文件位置推导，搬目录不用改）；
# pip 安装（没有 results\）或别人刚 clone 下来（results\ 不入库）时，
# 回退到随包分发的 templates\blank_canvas.plecs —— 内容与 agent_test1.plecs 相同。
_RESULTS_TEMPLATE = (
    Path(__file__).resolve().parents[2] / "results" / "TEST" / "agent_test1.plecs")
_BUNDLED_TEMPLATE = Path(__file__).resolve().with_name("templates") / "blank_canvas.plecs"

DEFAULT_TEMPLATE = str(
    _RESULTS_TEMPLATE if _RESULTS_TEMPLATE.is_file() else _BUNDLED_TEMPLATE)


def _report_wiring(model_path) -> None:
    """打印生成物的走线检查（R1 这类 error 说明几何被退化了）。"""

    try:
        from .lint import lint_model

        report = lint_model(model_path)
    except Exception as error:                     # noqa: BLE001 - 只做提示
        print("走线检查：跳过（%s）" % error)
        return

    counts = report.counts
    print("走线检查：%s（error %d / warning %d / info %d）"
          % ("通过" if report.ok else "**有 error，载入后会画出幽灵线**",
             counts.get("error", 0), counts.get("warning", 0),
             counts.get("info", 0)))

    flagged = [item for item in report.sorted_findings()
               if item.severity == "error"]

    for finding in flagged[:4]:
        print("    - [%s] %s" % (finding.code, finding.message))

    if len(flagged) > 4:
        print("    ... 另有 %d 条 error" % (len(flagged) - 4))


def main(argv: list | None = None) -> int:
    import argparse

    # Windows 控制台默认 GBK，`⇄` 这类符号会在 --help 阶段就抛 UnicodeEncodeError
    import sys

    sys.stdout.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(
        description="PLECS 原理图 <-> 文本网表（只读反解 / 生成新模型副本）")
    parser.add_argument("--model", help="输入 .plecs：原理图 → 网表")
    parser.add_argument("--netlist", help="输入网表文件：网表 → 原理图")
    parser.add_argument("--template", default=DEFAULT_TEMPLATE,
                        help="画布模板 .plecs（只读），缺省用空白画布")
    parser.add_argument("--out", help="输出路径（网表或 .plecs）")
    parser.add_argument("--no-geometry", action="store_true",
                        help="网表不写坐标/朝向（交给自动布局）")
    parser.add_argument("--no-parameters", action="store_true",
                        help="网表不写参数（只留类型 + 拓扑）")
    parser.add_argument("--roundtrip", action="store_true",
                        help="往返自检：原理图 → 网表 → 原理图，比对电气等价性")
    parser.add_argument("--text-roundtrip", action="store_true",
                        help="文本层自检：原理图 → 网表 → 文本 → 网表（不重建 .plecs）")
    parser.add_argument("--overwrite", action="store_true",
                        help="输出文件已存在时覆盖")
    args = parser.parse_args(argv)

    if args.model and args.text_roundtrip:
        left, right, diff, text = text_roundtrip(args.model)
        idempotent = right.to_text() == text
        print("模型：%s（%s）" % (args.model, left.stats()))
        print("网表文本：%d 字节 / %d 行"
              % (len(text.encode("utf-8")), len(text.splitlines())))
        print("二次渲染幂等：%s" % ("是" if idempotent else "**否**"))
        print("")
        print(diff.describe())
        print("")
        print("结论：%s"
              % ("文本层无损往返" if diff.same_electrical and idempotent
                 else "文本层有损 —— 见上面的差异清单"))
        return 0 if (diff.same_electrical and idempotent) else 1

    if args.model and args.roundtrip:
        try:
            left, right, diff, target, build = roundtrip(
                args.model, template_model=args.template,
                output_file=args.out, overwrite=args.overwrite)
        except (NetlistError, CircuitError) as error:
            print("重建失败：%s" % error)
            return 1

        print("源模型：%s（%s）" % (args.model, left.stats()))
        print("重建：  %s（%s）" % (target, right.stats()))
        print("构建自证：%s"
              % ("通过" if not build.failures() else build.failures()))
        _report_wiring(target)

        for note in list(left.notes) + list(right.notes):
            print("  注：%s" % note)

        print("")
        print(diff.describe())
        print("")
        losses = diff.known_losses()
        print("结论：%s"
              % ("电气不可逆 —— 见上面的差异清单" if not diff.same_electrical
                 else ("电气可逆（元件几何无损）" if not losses
                       else "电气可逆（元件几何有损）")))
        return 0 if diff.same_electrical else 1

    if args.model:
        netlist = to_netlist(args.model,
                             with_geometry=not args.no_geometry,
                             with_parameters=not args.no_parameters)
        text = netlist.to_text()
        print("模型：%s（%s）" % (args.model, netlist.stats()))

        for note in netlist.notes:
            print("  注：%s" % note)

        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print("已写：%s" % args.out)
        else:
            print("")
            print(text)
        return 0

    if args.netlist:
        source = Path(args.netlist)

        if not source.is_file():
            raise NetlistError("网表文件不存在：%s" % source)

        netlist = parse_netlist(source.read_text(encoding="utf-8"),
                                source=source.name)
        target = args.out or source.with_suffix(".plecs")
        build = netlist_to_model(netlist, template_model=args.template,
                                 output_file=target,
                                 overwrite=args.overwrite)
        print("网表：%s（%s）" % (source, netlist.stats()))
        print("已生成：%s（%d 元件 / %d 连线）"
              % (build.output_path, len(build.components), len(build.wires)))
        print("自证：%s" % ("全部通过" if build.ok() else build.failures()))

        for note in build.notes:
            print("  注：%s" % note)
        return 0 if build.ok() else 1

    parser.error("需要 --model（反解）或 --netlist（生成）之一")
    return 2


if __name__ == "__main__":   # pragma: no cover
    raise SystemExit(main())




