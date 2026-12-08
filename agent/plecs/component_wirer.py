"""PLECS 元件自动连线（V5.1）：按真实 `.plecs` 的 Connection 结构生成电气连接。

职责边界
--------
- **结构来自真实文件**：连线块的字段顺序、缩进、键名对齐宽度都从模型里已有的
  `Connection { Type / SrcComponent / SrcTerminal / Points / DstComponent /
  DstTerminal }` 抄来（实测 Type 只有 `Wire` / `Signal` 两种），只替换目标值；
  模板里的 `Branch { ... }` 分支不复制——那是别人连线的终点，不是可复用的字段。
- **电气连接由端子字段决定**：`SrcComponent / SrcTerminal / DstComponent /
  DstTerminal` 才是网表；`Points` 只是走线折点（纯视觉）。所以折点画错不会
  凭空造出电气连接，两条线视觉交叉也不等于连通。
- **端子编号的证据链**：①元件自身的 `Terminal` 子块（子系统端口，数量即端口数）
  → ②同类型元件在模型已有连线里出现过的端子号。两者都没有时文件里查不到证据，
  `strict_terminals=True` 直接拒绝；缺省放行并在 notes 里标注“无法从模型确认”。
- **只写新文件**：默认 `<stem>_wired.plecs`，绝不写回 model_path；
  不调用 plecs.set / plecs.save / plecs.simulate
  （PLECS 的 XML-RPC 没有保存与网表接口，实测 `plecs.save` 不可用）。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from .component_placer import (CONNECTION_BLOCK, FIELD_WIDTH, PlacementError,
                               PlecsDocument, _block_end, _block_header,
                               _brace_delta, _format_field, _quote)

CONNECTION_INDENT = 4               # `    Connection {`
DEFAULT_WIRE_TYPE = "Wire"          # 电气连线
ELECTRICAL_WIRE_TYPE = "Wire"
SIGNAL_WIRE_TYPE = "Signal"         # 信号连线（控制量）
POINTS_FIELD = "Points"
BRANCH_BLOCK = "Branch"
TERMINAL_BLOCK = "Terminal"
SCHEMATIC_BLOCK = "Schematic"

# 连线块的直接字段（顺序取自真实文件；模板里缺的按这个顺序补）
CANONICAL_ORDER = ("Type", "SrcComponent", "SrcTerminal", "Points",
                   "DstComponent", "DstTerminal")
CORE_FIELDS = ("Type", "SrcComponent", "SrcTerminal", "DstComponent",
               "DstTerminal")

DEFAULT_OUTPUT_SUFFIX = "_wired"
GRID_FALLBACK = 5                   # 模型坐标网格实测为 5
COORDINATE_LIMIT = 100000

# `      SrcComponent  "C1"` → 缩进 / 键名 / 空格 / 值
_LAYOUT_RE = re.compile(r"^(\s+)([A-Za-z_][A-Za-z0-9_]*)(\s+)(\S.*)$")


class WireError(PlacementError):
    """连线失败：元件/端子不存在、重复连线、折点坐标非法、输出路径不合法。"""


# ---------------------------------------------------------------------------
# 名称与端子证据
# ---------------------------------------------------------------------------

def _escape_name(text: str) -> str:
    """把 Python 字符串转成文件里的写法（名字里的换行是 `\\n` 两个字符）。"""

    return (str(text).replace("\\", "\\\\")
            .replace("\r", "\\r").replace("\n", "\\n"))


def _resolve_component(document: PlecsDocument, name: str):
    """按名字找元件；兼容调用方传真实换行、文件里存 `\\n` 的情况。"""

    text = str(name or "").strip()

    if not text:
        raise WireError("元件名不能为空")

    for candidate in (text, _escape_name(text)):
        block = document.by_name.get(candidate)

        if block is not None:
            return block

    close = [item for item in sorted(document.by_name)
             if item.replace("\\n", "\n") == text]

    raise WireError("元件不存在：%s（近似匹配：%s；模型现有 %d 个元件）"
                    % (text, ", ".join(close) or "无", len(document.by_name)))


def _declared_terminals(block) -> tuple:
    """元件自己的 `Terminal { ... }` 子块 → 端口编号 1..n（子系统才有）。"""

    raw = list(block.raw_lines or [])
    count = 0
    depth = 0

    for index, line in enumerate(raw):
        if index == 0:
            depth = _brace_delta(line)
            continue

        if depth == 1 and line.strip() == "%s {" % TERMINAL_BLOCK:
            count += 1

        depth += _brace_delta(line)

    return tuple(range(1, count + 1))


def _terminal_observations(document: PlecsDocument):
    """从已有连线里统计端子号：{元件名: {端子}} 与 {类型: {端子}}。"""

    by_component: dict = {}
    by_type: dict = {}

    for connection in document.connections:
        src = connection["src"]
        src_terminal = connection["src_terminal"]

        if src and src_terminal is not None:
            by_component.setdefault(src, set()).add(src_terminal)

        for link in connection["links"]:
            if link["to"] and link["to_terminal"] is not None:
                by_component.setdefault(link["to"], set()).add(link["to_terminal"])

    for name, ports in by_component.items():
        block = document.by_name.get(name)

        if block is not None:
            by_type.setdefault(block.component_type, set()).update(ports)

    return by_component, by_type


def _make_terminal_info(document: PlecsDocument, block, by_component,
                        by_type) -> "TerminalInfo":
    return TerminalInfo(
        component=block.name,
        component_type=block.component_type,
        declared=_declared_terminals(block),
        observed=tuple(sorted(by_component.get(block.name, set()))),
        type_observed=tuple(sorted(by_type.get(block.component_type, set()))),
        used=len(by_component.get(block.name, set())),
    )


@dataclass
class TerminalInfo:
    """一个元件的端子证据（用于校验端子编号是否真实存在）。"""

    component: str
    component_type: str
    declared: tuple = ()                    # 元件 Terminal 子块（子系统端口）
    observed: tuple = ()                    # 该元件自己在已有连线里的端子
    type_observed: tuple = ()               # 同类型元件在已有连线里的端子
    used: int = 0                           # 该元件已被连线占用的端子数

    @property
    def allowed(self) -> tuple:
        return tuple(sorted(set(self.declared) | set(self.observed)
                            | set(self.type_observed)))

    @property
    def source(self) -> str:
        parts = []

        if self.declared:
            parts.append("元件自带 %d 个 Terminal 子块（子系统端口 1..%d）"
                         % (len(self.declared), len(self.declared)))

        if self.type_observed:
            parts.append("同类型元件 %s 在已有连线里出现过端子 %s"
                         % (self.component_type, list(self.type_observed)))

        return "；".join(parts) or "模型里查不到该类型的端子证据"

    def as_dict(self) -> dict:
        return {
            "component": self.component,
            "type": self.component_type,
            "declared": list(self.declared),
            "observed": list(self.observed),
            "type_observed": list(self.type_observed),
            "allowed": list(self.allowed),
            "connected_ports": self.used,
            "source": self.source,
        }

    def describe(self) -> str:
        allowed = ", ".join(str(item) for item in self.allowed) or "未知"

        return "%s(%s)：可用端子 %s（%s）" % (self.component,
                                             self.component_type, allowed,
                                             self.source)


def terminal_info(model_path, component: str) -> TerminalInfo:
    """只读：某个元件的端子证据（可用端子号 + 依据）。"""

    document = (model_path if isinstance(model_path, PlecsDocument)
                else PlecsDocument.load(model_path))
    by_component, by_type = _terminal_observations(document)

    return _make_terminal_info(document, _resolve_component(document, component),
                               by_component, by_type)


def component_terminals(model_path) -> dict:
    """只读：{元件名: TerminalInfo}（端子编号的证据，不是几何坐标）。"""

    document = (model_path if isinstance(model_path, PlecsDocument)
                else PlecsDocument.load(model_path))
    by_component, by_type = _terminal_observations(document)

    return {block.name: _make_terminal_info(document, block, by_component,
                                            by_type)
            for block in document.components}


@dataclass
class TypeTerminals:
    """一个**元件类型**的端子证据汇总（跨该类型在模型里的所有元件）。

    与 `TerminalInfo`（按元件）互补：
      * 「Resistor 在这张图上一共有哪几个端子、依据是什么」→ 用这个；
      * 「R3 这个元件能用哪几个端子」→ 用 `terminal_info`。
    """

    component_type: str
    components: tuple = ()
    declared: tuple = ()
    evidence: dict = field(default_factory=dict)    # 端子号 -> [(元件, 角色, 连线#)]

    @property
    def ports(self) -> tuple:
        return tuple(sorted(set(self.declared) | set(self.evidence)))

    def describe(self) -> str:
        lines = ["%-18s %d 个元件：%s"
                 % (self.component_type, len(self.components),
                    "、".join(self.components) or "-")]

        if not self.ports:
            lines.append("    模型里查不到该类型的端子证据")
            return "\n".join(lines)

        for port in self.ports:
            uses = self.evidence.get(port, [])

            if uses:
                name, role, index = uses[0]
                lines.append("    端子 %-2d ← %s 作%s端（连线 #%d），共 %d 处"
                             % (port, name, role, index, len(uses)))
            else:
                lines.append("    端子 %-2d ← 元件自带 Terminal 子块" % port)

        return "\n".join(lines)


def mine_terminals(model_path) -> dict:
    """只读：按**元件类型**汇总端子号与出处证据（「端子取证一把梭」）。

    为什么需要它：`build_circuit` / `connect` 的规则是「每个 (类型, 端子号)
    都必须在真实连线里出现过」，逐元件调 `terminal_info` 既慢又容易漏。
    这里一次扫完，并且对每个端子给出**具体出处**——哪个元件的哪一端、
    第几条连线——可以逐条回文件核对。

    返回 `{类型: TypeTerminals}`，按类型名排序。
    """

    document = (model_path if isinstance(model_path, PlecsDocument)
                else PlecsDocument.load(model_path))
    table: dict = {}

    for block in document.components:
        entry = table.setdefault(block.component_type,
                                 TypeTerminals(block.component_type))
        entry.components = entry.components + (block.name,)

        declared = _declared_terminals(block)

        if declared and not entry.declared:
            entry.declared = declared

    for index, connection in enumerate(document.connections, start=1):
        ends = []

        if connection["src"] and connection["src_terminal"] is not None:
            ends.append((connection["src"], connection["src_terminal"], "源"))

        for link in connection["links"]:
            if link["to"] and link["to_terminal"] is not None:
                ends.append((link["to"], link["to_terminal"], "目标"))

        for name, port, role in ends:
            block = document.by_name.get(name)
            entry = table.get(block.component_type) if block else None

            if entry is not None:
                entry.evidence.setdefault(port, []).append((name, role, index))

    return {kind: table[kind] for kind in sorted(table)}


def describe_terminals(model_path) -> str:
    """只读：把 `mine_terminals` 的结果排版成人类可读报告。"""

    document = (model_path if isinstance(model_path, PlecsDocument)
                else PlecsDocument.load(model_path))
    table = mine_terminals(document)

    lines = ["%s：%d 个元件、%d 个类型"
             % (document.path.name, len(document.components), len(table)), ""]

    for kind in sorted(table):
        lines.append(table[kind].describe())
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def coordinate_grid(model_path) -> int:
    """只读：模型坐标网格（元件坐标与连线折点的最大公约数，实测为 5）。"""

    document = (model_path if isinstance(model_path, PlecsDocument)
                else PlecsDocument.load(model_path))
    values: list = []

    for block in document.components:
        values.extend(block.position)

    for connection in document.connections:
        for link in connection["links"]:
            for x, y in link["points"]:
                values.extend((int(x), int(y)))

    grid = 0

    for value in values:
        grid = math.gcd(grid, abs(int(value)))

    return grid or GRID_FALLBACK


# ---------------------------------------------------------------------------
# 连线请求（校验）与模板（模板取自模型里真实存在的 Connection 块）
# ---------------------------------------------------------------------------

def _as_port(value, label: str = "端子") -> int:
    """端子号必须是 ≥1 的整数（拒绝 bool / 浮点 / 字符串杂项）。"""

    if isinstance(value, bool):
        raise WireError("%s 必须是整数：%r" % (label, value))

    if isinstance(value, int):
        port = value

    elif isinstance(value, float):
        if not math.isfinite(value) or value != int(value):
            raise WireError("%s 必须是整数：%r" % (label, value))

        port = int(value)

    elif isinstance(value, str) and value.strip().isdigit():
        port = int(value.strip())

    else:
        raise WireError("%s 必须是整数：%r" % (label, value))

    if port < 1:
        raise WireError("%s 必须 ≥ 1（PLECS 端子号从 1 开始）：%r"
                        % (label, value))

    return port


def _as_point(value, grid: int, index: int) -> tuple:
    """折点必须是落在模型网格上的整数坐标。"""

    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) \
            or len(value) != 2:
        raise WireError("第 %d 个折点必须是 (x, y)：%r" % (index + 1, value))

    pair = []

    for axis, raw in zip("xy", value):
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise WireError("第 %d 个折点的 %s 不是数字：%r"
                            % (index + 1, axis, raw))

        if isinstance(raw, float):
            if not math.isfinite(raw) or raw != int(raw):
                raise WireError("第 %d 个折点的 %s 必须是整数：%r"
                                % (index + 1, axis, raw))

        number = int(raw)

        if abs(number) > COORDINATE_LIMIT:
            raise WireError("第 %d 个折点的 %s 超出合理范围（|%s| ≤ %d）：%r"
                            % (index + 1, axis, axis, COORDINATE_LIMIT, number))

        if grid > 1 and number % grid:
            raise WireError("第 %d 个折点 (%d, %d) 不在模型坐标网格上："
                            "模型网格为 %d，坐标须为 %d 的整数倍"
                            % (index + 1, int(value[0]), int(value[1]), grid, grid))

        pair.append(number)

    return (pair[0], pair[1])


def _normalize_branches(value) -> tuple:
    """把 branches 规范成 `((component, port, waypoints), ...)`。

    `branches` 对应 PLECS 文件里的 `Branch { ... }` 子块：一个 Connection
    只有一个 `SrcComponent/SrcTerminal`，其余目标都挂在 Branch 下。
    """

    if not value:
        return ()

    if isinstance(value, (str, bytes)):
        raise WireError("branches 必须是 [(component, port, waypoints), ...]：%r"
                        % (value,))

    result = []

    for item in value:
        if isinstance(item, dict):
            component = item.get("component", item.get("component_b"))
            port = item.get("port", item.get("port_b"))
            waypoints = item.get("waypoints") or ()

        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            component = item[0]
            port = item[1]
            waypoints = item[2] if len(item) > 2 else ()

        else:
            raise WireError("branches 每一项必须是 (component, port[, waypoints])"
                            " 或 {component, port[, waypoints]}：%r" % (item,))

        if not str(component or "").strip():
            raise WireError("branches 的分支元件名不能为空：%r" % (item,))

        if isinstance(waypoints, (str, bytes)):
            raise WireError("branches 的 waypoints 必须是 [(x, y), ...]：%r"
                            % (item,))

        result.append((str(component), port, tuple(waypoints)))

    return tuple(result)


# 树折点来自**原模型里已有的 Connection**，写回时必须逐坐标原样保留，
# 因此不做网格校验：实测 `sync_buck.plecs` 自带 (200, 249) 这类非 5 倍数
# 坐标，若按网格拒绝就等于「抄回来反而抄不回去」。
TREE_GRID = 1


def _normalize_tree(value) -> tuple:
    """把 `tree` 规范成 `(顶层点元组, 节点元组)`；节点 = (points, comp, port, 子节点)。

    `comp` 为空字符串表示「纯分叉节点」（只有 `Points`、没有 `DstComponent`）。
    """

    if not value:
        return ()

    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise WireError("tree 必须是 (顶层折点, 节点序列)：%r" % (value,))

    top = tuple((_as_point(point, TREE_GRID, index)
                 for index, point in enumerate(value[0] or ())))

    return (top, _normalize_tree_nodes(value[1]))


def _normalize_tree_nodes(nodes) -> tuple:
    result = []

    for index, node in enumerate(nodes or ()):

        if not isinstance(node, (list, tuple)) or len(node) < 3:
            raise WireError("tree 节点必须是 (折点, 元件名, 端子号[, 子节点])：%r"
                            % (node,))

        points = tuple((_as_point(point, TREE_GRID, position)
                        for position, point in enumerate(node[0] or ())))
        component = "" if node[1] in (None, "") else str(node[1])
        port = None if node[2] in (None, "") else _as_port(node[2], "端子号")
        children = _normalize_tree_nodes(node[3] if len(node) > 3 else ())

        if component and port is None:
            raise WireError("tree 节点 %r 有元件名却没有端子号（若只是分叉点，"
                            "元件名留空）" % (node,))

        result.append((points, component, port, children))

    return tuple(result)


def _render_tree(nodes, level: int, template: ConnectionTemplate) -> list:
    """按原始结构渲染 `Branch` 树（含纯分叉节点）。"""

    lines = []

    for points, component, port, children in nodes:
        field_indent = level + 2
        lines.append(_block_header(BRANCH_BLOCK, level))

        if points:
            lines.append(_format_field(POINTS_FIELD, _format_points(points),
                                       field_indent, template.width))

        if component:
            lines.append(_format_field("DstComponent", _quote(component),
                                       field_indent, template.width))
            lines.append(_format_field("DstTerminal", str(port), field_indent,
                                       template.width))

        lines.extend(_render_tree(children, field_indent, template))
        lines.append(" " * level + "}")

    return lines


@dataclass
class WireSpec:
    """一条连线请求（单条与批量共用）。

    `branches` 承载 PLECS 的 `Branch { ... }` 多路节点。**这一点是实测逼出来的**：
    PLECS 里同一个端子不允许被两条 Connection 使用，否则载入时报
    `Cannot create connection to terminal N of <元件>`。V7.1 端到端实测中，
    BUCK 的 7 个「被连接两次」的端子全部触发该错误；改成「一个根端子 + 若干
    Branch」后端子各被引用一次，连接才成立。
    """

    component_a: str
    port_a: int
    component_b: str
    port_b: int
    waypoints: tuple = ()
    wire_type: str = DEFAULT_WIRE_TYPE
    branches: tuple = ()
    chain: bool = False
    # 「原始 Branch 树」通道：`(顶层 Points, 节点元组)`，节点形如
    # `(points, component|"", port|None, 子节点元组)`。
    #
    # 为什么 `branches` 不够：`branches` 只能表达「平铺」或「单链」，而真实模型
    # 里存在**多叉 + 纯分叉节点**的画法——
    #   Branch { Points [400,100]            ← 纯节点，没有 DstComponent
    #     Branch { Points [700,100]
    #       Branch { Points [1100,100] Dst Q3:1 }
    #       Branch { Dst Q1:1 }              ← 挂在 700 上
    #     }
    #     Branch { Dst Vm_dc:1 }             ← 挂在 400 上
    #   }
    #   Branch { Dst Q5:1 }                  ← 挂在顶层线段上
    # 「哪个元件挂在哪一层」决定 PLECS 怎么画，压平成列表就只好重新猜，
    # 于是重建出的连接段被 PLECS 判成
    # `Fault -32500: Unconnected terminals overlapped by other elements`。
    # 给了 `tree` 时 `branches` 不参与渲染。
    tree: tuple = ()

    @classmethod
    def from_value(cls, value, default_wire_type: str = DEFAULT_WIRE_TYPE
                   ) -> "WireSpec":
        if isinstance(value, WireSpec):
            return value

        if isinstance(value, dict):
            data = dict(value)

        elif isinstance(value, (list, tuple)):
            keys = ("component_a", "port_a", "component_b", "port_b",
                    "waypoints", "wire_type")
            data = dict(zip(keys, value))

        else:
            raise WireError("无法识别的连线请求：%r" % (value,))

        for key in ("component_a", "port_a", "component_b", "port_b"):
            if key not in data:
                raise WireError("连线请求缺少字段 %s：%r" % (key, value))

        waypoints = data.get("waypoints") or ()

        if isinstance(waypoints, (str, bytes)):
            raise WireError("waypoints 必须是 [(x, y), ...] 坐标序列：%r"
                            % (waypoints,))

        return cls(
            component_a=str(data["component_a"]),
            port_a=data["port_a"],
            component_b=("" if data["component_b"] in (None, "")
                         else str(data["component_b"])),
            port_b=data["port_b"],
            waypoints=tuple(waypoints),
            wire_type=str(data.get("wire_type") or default_wire_type),
            branches=_normalize_branches(data.get("branches")),
            chain=bool(data.get("chain")),
            tree=_normalize_tree(data.get("tree")),
        )

    def validate(self, grid: int = GRID_FALLBACK) -> None:
        """结构校验（不依赖模型）：端子号 + 折点坐标；顺带规范化为 int。"""

        if not self.component_a.strip():
            raise WireError("根元件名不能为空：%r" % (self.component_a,))

        if not self.component_b.strip() and not self.tree:
            raise WireError("两端元件名都不能为空：%r / %r"
                            % (self.component_a, self.component_b))

        if not str(self.wire_type).strip():
            raise WireError("连线类型不能为空")

        self.port_a = _as_port(self.port_a, "端子号 port_a")

        if self.tree and self.port_b in (None, ""):
            # 树模式允许省略主目标：由 tree 里第一个 DstComponent 决定。
            self.port_b = None
        else:
            self.port_b = _as_port(self.port_b, "端子号 port_b")

        points = []
        raw = self.waypoints if isinstance(self.waypoints, (list, tuple)) else ()

        for index, value in enumerate(raw):
            point = _as_point(value, grid, index)

            if points and points[-1] == point:
                raise WireError("折点重复：第 %d 与第 %d 个折点都是 %r"
                                % (index, index + 1, point))

            points.append(point)

        self.waypoints = tuple(points)

        if self.tree:
            # 树模式下顶层 `Points` 以 `tree[0]` 为准：调用方常常只给树、
            # 不给 `waypoints`，这里补一致；两者都给又不一致则直接报错，
            # 免得渲染与校验看了两份不同的数。
            top_points = tuple(self.tree[0])

            if points and tuple(points) != top_points:
                raise WireError("waypoints 与 tree 的顶层折点不一致：%r / %r"
                                % (tuple(points), top_points))

            self.waypoints = top_points

            if self.branches:
                raise WireError("tree 与 branches 只能给一个：tree 已经完整"
                                "描述了每个分支挂在哪个节点上")

            if not self.component_b.strip():
                leaf = self.targets()

                if not leaf:
                    raise WireError("tree 里没有任何带 DstComponent 的节点，"
                                    "无法确定主目标")

                self.component_b, self.port_b = leaf[0]
                self.port_b = _as_port(self.port_b, "端子号 port_b")

        if self.branches:
            targets = {(self.component_b, self.port_b)}
            normalized = []

            for component, port, waypoints in self.branches:
                port = _as_port(port, "分支端子号")
                branch_points = []
                raw = waypoints if isinstance(waypoints, (list, tuple)) else ()

                for index, value in enumerate(raw):
                    point = _as_point(value, grid, index)

                    if branch_points and branch_points[-1] == point:
                        raise WireError("分支折点重复：第 %d 与第 %d 个都是 %r"
                                        % (index, index + 1, point))

                    branch_points.append(point)

                if (component, port) in targets:
                    raise WireError("分支目标重复：%s:%d" % (component, port))

                targets.add((component, port))
                normalized.append((component, port, tuple(branch_points)))

            self.branches = tuple(normalized)

    def key(self) -> frozenset:
        """无向去重键（A:1—B:2 与 B:2—A:1 视为同一条）。

        只看主目标：`branches` 各自的分支目标由 `validate` 单独查重。
        """

        return frozenset({(self.component_a, self.port_a),
                          (self.component_b, self.port_b)})

    def targets(self) -> list:
        """全部目标端子：主目标在前，分支目标在后（不含根端子）。

        `tree` 模式下目标来自树里所有带 `DstComponent` 的节点——树里可能有
        多个「沿途下挂」目标，`component_b` 只是其中被当作主目标的那个。
        """

        if not self.tree:
            return [(self.component_b, self.port_b)] + [
                (component, port) for component, port, _ in self.branches]

        found = []

        def walk(nodes):
            for points, component, port, children in nodes:
                if component and (component, port) not in found:
                    found.append((component, port))

                walk(children)

        walk(self.tree[1])
        return found

    def describe(self) -> str:
        route = ("，折点 %s" % _format_points(self.waypoints)) \
            if self.waypoints else "，无折点（由 PLECS 直接连接）"

        if self.branches:
            route += "，另 %d 个分支（%s）" % (
                len(self.branches),
                "、".join("%s:%d" % (component, port)
                         for component, port, _ in self.branches))

        return "%s:%d — %s:%d（%s%s）" % (self.component_a, self.port_a,
                                          self.component_b, self.port_b,
                                          self.wire_type, route)


def _format_points(points) -> str:
    """`[(735, 145), (735, 95)]` → `[735, 145; 735, 95]`（文件里的多折点写法）。"""

    return "[" + "; ".join("%d, %d" % (int(x), int(y)) for x, y in points) + "]"


@dataclass
class ConnectionTemplate:
    """从真实 Connection 块抄来的排版与字段顺序。"""

    wire_type: str
    indent: int = CONNECTION_INDENT
    width: int = FIELD_WIDTH
    field_order: tuple = CANONICAL_ORDER
    extras: dict = field(default_factory=dict)   # 模板里其它直接字段（照抄原值）
    source: str = ""

    def describe(self) -> str:
        return ("连线模板取自 %s（缩进 %d、键名对齐 %d、字段 %s）"
                % (self.source or "文件通用写法", self.indent, self.width,
                   ", ".join(self.field_order)))


def connection_template(document: PlecsDocument,
                        wire_type: str = DEFAULT_WIRE_TYPE,
                        fallback_models=()) -> ConnectionTemplate:
    """找一条真实的同类 Connection 块作模板；找不到则退化为模型里任意一条。

    模型里一条连线都没有时（例如空白画布模板），会依次到 `fallback_models`
    给的模型里找同类样板——样板只提供字段顺序 / 缩进 / 写法，元件名和折点都会
    换成这次真正要写的那条，所以跨模型借用是安全的。
    """

    candidates = []
    type_values = []

    for connection in document.connections:
        type_values.append(connection["type"])

        if connection["type"] == wire_type:
            candidates.append(connection)

    if not candidates:
        known = sorted({item for item in type_values if item})

        if wire_type not in known:
            for model in fallback_models:
                other = (model if isinstance(model, PlecsDocument)
                         else PlecsDocument.load(model))

                if other.path == document.path:
                    continue

                try:
                    return connection_template(other, wire_type)

                except WireError:
                    continue

            raise WireError("模型里没有 Type %s 的连线，无法从文件确认该类型结构"
                            "（模型现有类型：%s；备用模型 %d 个）"
                            % (wire_type, ", ".join(known) or "无",
                               len(fallback_models)))

        candidates = document.connections

    for connection in candidates:
        start, stop = connection["line_range"]
        block = document.lines[start - 1:stop]
        indent = len(block[0]) - len(block[0].lstrip(" "))
        order = []
        extras: dict = {}
        width = 0
        depth = 0

        for index, line in enumerate(block):
            if index == 0:
                depth = _brace_delta(line)
                continue

            stripped = line.strip()

            if depth == 1 and stripped and not stripped.endswith("{"):
                layout = _LAYOUT_RE.match(line)

                if layout:
                    key = layout.group(2)
                    order.append(key)
                    width = max(width, len(key) + len(layout.group(3)))

                    if key not in CANONICAL_ORDER:
                        extras[key] = layout.group(4)

            depth += _brace_delta(line)

        if order:
            return ConnectionTemplate(
                wire_type=connection["type"],
                indent=indent,
                width=width or FIELD_WIDTH,
                field_order=tuple(order),
                extras=extras,
                source="第 %d~%d 行的 Connection（Type %s）"
                       % (start, stop, connection["type"] or "空"),
            )

    return ConnectionTemplate(wire_type=wire_type, source="文件通用字段顺序")


def _field_order(template: ConnectionTemplate, has_points: bool) -> list:
    """模板字段顺序 + 补齐缺失的核心字段 + 按需去掉 Points。"""

    order = [key for key in template.field_order if key in CANONICAL_ORDER]

    if not order:
        order = list(CANONICAL_ORDER)

    for key in CANONICAL_ORDER:
        if key in order:
            continue

        anchors = [item for item in CANONICAL_ORDER[:CANONICAL_ORDER.index(key)]
                   if item in order]
        order.insert(order.index(anchors[-1]) + 1 if anchors else 0, key)

    if not has_points and POINTS_FIELD in order:
        order.remove(POINTS_FIELD)

    return order


def render_branch(component: str, port: int, waypoints,
                  indent: int, template: ConnectionTemplate) -> list:
    """渲染一个 `Branch { ... }` 子块（缩进比 Connection 的字段深 2 格）。"""

    points = tuple(waypoints or ())
    field_indent = indent + 2
    lines = [_block_header(BRANCH_BLOCK, indent)]

    if points:
        lines.append(_format_field(POINTS_FIELD, _format_points(points),
                                   field_indent, template.width))

    lines.append(_format_field("DstComponent", _quote(component),
                               field_indent, template.width))
    lines.append(_format_field("DstTerminal", str(port), field_indent,
                               template.width))
    lines.append(" " * indent + "}")

    return lines


def _is_branch_chain(spec: WireSpec) -> bool:
    """branches 是否构成一条主干链（**显式要求** `chain=True` 且每项都带折点）。

    PLECS 的 `Branch { ... }` 可以**嵌套**：父 Branch 的 `Points` 是主干前缀，
    子 Branch 在其终点继续延伸。真实模型 `BUCK.plecs` 正是这么画的
    （`R3:2 → [635,560] → [570,560] → [540,560] → …`），于是一条 Connection
    的多路节点只需要**一条**主干线，元件像路灯一样挂在沿途各点上。

    反之，把分支**平铺**在同一层（每个 Branch 都从主干终点各自出发），PLECS 会
    为每个目标单独画一条折线。两种写法都合法，但**语义不同**：

      * 平铺：N 条线都从主干终点出发（"一网挂 N 个元件"的自然写法）；
      * 链式：一条线沿途不断分叉（要用**串联**的折点前缀才成立）。

    V7.12 实测教训：早先的判据是「只要每个分支都带折点就链式」，于是
    `route_from` 算出的「从主干终点出发」的折点被误当成链式前缀，拼出一堆
    斜线（`Cf_ab:2`、`Q1:1` 各 1 条 R5 error）。折点带不带，跟要不要串成链
    是两件事——所以链式必须由调用方**显式**声明。
    """

    if not (spec.chain and spec.branches):
        return False

    return all(bool(points) for _, _, points in spec.branches)


def _render_branch_chain(spec: WireSpec, indent: int,
                         template: ConnectionTemplate) -> list:
    """把 branches 渲染成嵌套 `Branch` 链，`component_b` 挂在顶层节点上。

    结构与 `BUCK.plecs` 一致：

        Points        [A]              # 顶层：主干到第一个分叉点 A
        Branch {                       # 节点 B
          Points        [B]
          Branch {                     # 节点 C（更深一层）
            Points        [C]
            Branch { Points [D] Dst ... }   # 最深处：直接落到终点
            Branch { DstComponent ... }     # 节点 C 沿途下挂的元件
          }
          Branch { DstComponent ... }       # 节点 B 沿途下挂的元件
        }
        Branch { DstComponent component_b } # 节点 A 上挂的主目标
    """

    ladder = list(spec.branches)

    def walk(items, level: int) -> list:
        component, port, points = items[0]
        field_indent = level + 2
        out = [_block_header(BRANCH_BLOCK, level),
               _format_field(POINTS_FIELD, _format_points(points),
                             field_indent, template.width)]

        if len(items) > 1:
            # 先写更深一层的主干，再写本层沿途下挂的元件
            out.extend(walk(items[1:], field_indent))
            out.extend(render_branch(component, port, (), field_indent,
                                     template))
        else:
            out.append(_format_field("DstComponent", _quote(component),
                                     field_indent, template.width))
            out.append(_format_field("DstTerminal", str(port),
                                     field_indent, template.width))

        out.append(" " * level + "}")

        return out

    lines = walk(ladder, indent)
    lines.extend(render_branch(spec.component_b, spec.port_b, (), indent,
                               template))

    return lines


def render_connection(spec: WireSpec, template: ConnectionTemplate) -> list:
    """按模板排版渲染一个 `Connection { ... }` 块。

    **`DstComponent` 与 `Branch` 互斥**（真实模型 `BUCK.plecs` 里的硬规矩）：
    一条 Connection 要么平铺写 `DstComponent/DstTerminal`，要么把**全部**目标
    都写成 `Branch` 子块，绝不能「一个 DstComponent + 若干 Branch」。

    V7.1 端到端实测：混写时 PLECS 报 `Cannot create connection to terminal 1 of
    .../BUCK_C1|BUCK_D1|BUCK_L1`——恰好就是三条带 Branch 的 Connection 各自的
    那个主 `DstComponent` 端子，一个不多一个不少。改成纯 Branch 树后错误清零。
    """

    points = tuple(spec.waypoints or ())
    inner = template.indent + 2
    values = {
        "Type": spec.wire_type,
        "SrcComponent": _quote(spec.component_a),
        "SrcTerminal": str(spec.port_a),
        POINTS_FIELD: _format_points(points),
    }

    if not spec.branches and not spec.tree:
        values["DstComponent"] = _quote(spec.component_b)
        values["DstTerminal"] = str(spec.port_b)

    lines = [_block_header(CONNECTION_BLOCK, template.indent)]

    for key in _field_order(template, bool(points)):
        if key in values:
            lines.append(_format_field(key, values[key], inner, template.width))

    for key, value in template.extras.items():
        if key not in CANONICAL_ORDER:
            lines.append(_format_field(key, value, inner, template.width))

    if spec.tree:
        # 原样写回原始 Branch 树：多叉、纯分叉节点、沿途下挂的层序全部保留。
        lines.extend(_render_tree(spec.tree[1], inner, template))
    elif spec.branches and _is_branch_chain(spec):
        # 每个分支都带折点 → 嵌套成一条主干（元件挂在沿途各点上），
        # 这样多路节点只画一条线，而不是每个目标各画一条平行线。
        lines.extend(_render_branch_chain(spec, inner, template))
    else:
        # 有分支时主目标也降级成 Branch：顶层 Points 是主干折线，
        # 主目标从主干终点直连过去，所以它自己没有额外折点。
        entries = [(spec.component_b, spec.port_b, ())] if spec.branches else []
        entries.extend(spec.branches)

        for component, port, waypoints in entries:
            lines.extend(render_branch(component, port, waypoints, inner,
                                       template))

    lines.append(" " * template.indent + "}")

    return lines


# ---------------------------------------------------------------------------
# 校验：元件 / 端子 / 重复连线
# ---------------------------------------------------------------------------

def _pair_key(component_a, port_a, component_b, port_b) -> frozenset:
    return frozenset({(component_a, port_a), (component_b, port_b)})


def _existing_pairs(document: PlecsDocument) -> dict:
    """模型里已有的端子对 → {键: {type, line_range}}（无向）。"""

    pairs: dict = {}

    for connection in document.connections:
        src = connection["src"]
        src_terminal = connection["src_terminal"]

        if not src or src_terminal is None:
            continue

        for link in connection["links"]:
            if not link["to"] or link["to_terminal"] is None:
                continue

            key = _pair_key(src, src_terminal, link["to"], link["to_terminal"])
            pairs.setdefault(key, {"type": connection["type"],
                                   "line_range": connection["line_range"]})

    return pairs


def _plan(document: PlecsDocument, spec: WireSpec, *, by_component, by_type,
          existing: dict, allow_existing: bool,
          strict_terminals: bool):
    """把一条请求校验成可写计划 → (spec, notes)；任一不合法直接抛错。"""

    block_a = _resolve_component(document, spec.component_a)
    block_b = _resolve_component(document, spec.component_b)
    spec.component_a = block_a.name          # 统一用文件里的真实名字
    spec.component_b = block_b.name

    if block_a.name == block_b.name and spec.port_a == spec.port_b:
        raise WireError("同一元件的同一端子不能自连：%s:%d"
                        % (block_a.name, spec.port_a))

    notes: list = []

    for block, port in ((block_a, spec.port_a), (block_b, spec.port_b)):
        info = _make_terminal_info(document, block, by_component, by_type)

        if info.allowed:
            if port not in info.allowed:
                raise WireError("%s(%s) 没有端子 %d：%s；可用端子 %s"
                                % (block.name, block.component_type, port,
                                   info.source, list(info.allowed)))

        elif strict_terminals:
            raise WireError("%s(%s) 的端子编号无法从模型确认（模型里既没有该类型"
                            "的连线，元件也没有 Terminal 子块），strict_terminals"
                            "=True 时拒绝写入端子 %d"
                            % (block.name, block.component_type, port))

        else:
            notes.append("%s(%s) 的端子编号无法从模型文件确认（无同类连线、无 "
                         "Terminal 子块），按给定端子 %d 写入，正确性由 PLECS 负责"
                         % (block.name, block.component_type, port))

    key = spec.key()

    if key in existing and not allow_existing:
        found = existing[key]
        raise WireError("%s 与 %s 之间已经存在连线（Type %s，第 %d~%d 行）；"
                        "如需重复连接请显式 allow_existing=True"
                        % (spec.component_a, spec.component_b, found["type"],
                           found["line_range"][0], found["line_range"][1]))

    return spec, notes


# ---------------------------------------------------------------------------
# 写入（复用 PlecsDocument.save 的根 Name 改写 / 原子写入 / 覆盖保护）
# ---------------------------------------------------------------------------

def _connection_insert_index(document: PlecsDocument) -> int:
    """新连线插到 `Schematic { }` 收尾 `}` 之前（紧跟已有 Connection）。"""

    for index, line in enumerate(document.lines):
        if line.strip() == "%s {" % SCHEMATIC_BLOCK:
            return _block_end(document.lines, index, len(document.lines))

    raise WireError("模型结构异常：找不到 Schematic 块，无法插入连线")


def _write(document: PlecsDocument, blocks: list, target: Path,
           model_name: str, overwrite: bool):
    """把渲染好的 Connection 块插进内存副本并另存 → (路径, 各块行号范围)。"""

    insert_at = _connection_insert_index(document)
    ranges = []
    merged: list = []
    offset = insert_at

    for block in blocks:
        ranges.append((offset + 1, offset + len(block)))
        merged.extend(block)
        offset += len(block)

    original = document.lines
    lines = list(original)
    lines[insert_at:insert_at] = merged
    document.lines = lines

    try:
        path = document.save(target, [], model_name=model_name,
                             overwrite=overwrite)

    except PlacementError as exc:      # 输出路径/覆盖相关一律报成连线错误
        raise WireError(str(exc)) from exc

    finally:
        document.lines = original          # 文档对象保持原来的只读语义

    return path, ranges


def _tree_signature(nodes) -> tuple:
    """规范化树 → 可比较的嵌套元组（用于回读校验）。"""

    return tuple((tuple(points), component or "", port,
                  _tree_signature(children))
                 for points, component, port, children in nodes)


def _document_tree_signature(nodes) -> tuple:
    """文档解析出的 `branch_tree`（dict 形式）→ 同上签名。"""

    return tuple((tuple(node["points"]), node["to"] or "", node["to_terminal"],
                  _document_tree_signature(node["children"]))
                 for node in nodes)


def _verify_written(path: Path, specs: list, expected_count: int) -> None:
    """写入后回读：连线条数、端子对、类型、折点都要与请求一致。"""

    written = PlecsDocument.load(path)

    if len(written.connections) != expected_count:
        raise WireError("回读校验失败：%s 有 %d 条连线，期望 %d 条"
                        % (path.name, len(written.connections),
                           expected_count))

    lookup: dict = {}
    by_source: dict = {}

    for connection in written.connections:
        src = connection["src"]
        src_terminal = connection["src_terminal"]

        if src:
            by_source[(src, src_terminal)] = connection

        if not src or src_terminal is None:
            continue

        for link in connection["links"]:
            if not link["to"] or link["to_terminal"] is None:
                continue

            lookup[_pair_key(src, src_terminal, link["to"],
                             link["to_terminal"])] = {
                "type": connection["type"],
                "points": list(link["points"]),
                "line_range": connection["line_range"],
            }

    for spec in specs:
        if spec.tree:
            # 树模式：折点不再满足「顶层前缀 + 分支累积」的线性关系，
            # 所以直接逐节点比对结构（层序 + 每层折点 + 每层 Dst）。
            connection = by_source.get((spec.component_a, spec.port_a))

            if connection is None:
                raise WireError("回读校验失败：%s 的根端子 %s:%d 没有对应的"
                                " Connection" % (spec.describe(), spec.component_a,
                                                 spec.port_a))

            if tuple(connection["top_points"]) != tuple(spec.tree[0]):
                raise WireError(
                    "回读校验失败：%s 的顶层折点与写入不一致（文件里是 %r）"
                    % (spec.describe(), connection["top_points"]))

            if _document_tree_signature(connection["branch_tree"]) != \
                    _tree_signature(spec.tree[1]):
                raise WireError(
                    "回读校验失败：%s 的 Branch 树结构与写入不一致"
                    % (spec.describe(),))

            if connection["type"] != spec.wire_type:
                raise WireError("回读校验失败：%s 的 Type 是 %s"
                                % (spec.describe(), connection["type"]))

            continue

        for target_component, target_port in spec.targets():
            found = lookup.get(_pair_key(spec.component_a, spec.port_a,
                                         target_component, target_port))

            if found is None:
                raise WireError("回读校验失败：%s 没有出现在 %s 里"
                                % (spec.describe(), path.name))

            if found["type"] != spec.wire_type:
                raise WireError("回读校验失败：%s 的 Type 是 %s"
                                % (spec.describe(), found["type"]))

            # 折点：无分支时就是顶层 Points；有分支时主目标只吃顶层 Points，
            # 分支目标 = 顶层 Points + 分支自己的 Points（文件里是拼起来的一条折线）。
            # 链式（每个分支都带折点）时嵌套层会逐级累积前缀，
            # 所以第 i 个目标的完整路径 = 顶层 Points + 前 i 个分支的 Points 之和。
            expected = tuple(spec.waypoints)

            if spec.branches and _is_branch_chain(spec):
                prefix = tuple(spec.waypoints)

                if (target_component, target_port) != (spec.component_b,
                                                       spec.port_b):
                    for component, port, points in spec.branches:
                        prefix = prefix + tuple(points)

                        if (component, port) == (target_component,
                                                 target_port):
                            expected = prefix
                            break

            elif spec.branches and (target_component, target_port) != (
                    spec.component_b, spec.port_b):
                for component, port, points in spec.branches:
                    if (component, port) == (target_component, target_port):
                        expected = expected + tuple(points)
                        break

            if tuple(found["points"]) != expected:
                raise WireError("回读校验失败：%s 的折点与写入不一致（文件里是 %r）"
                                % (spec.describe(), found["points"]))


# ---------------------------------------------------------------------------
# 结果对象
# ---------------------------------------------------------------------------

@dataclass
class Wire:
    """一条连线写入之后的结果。"""

    output_path: Path
    model_name: str
    src: str
    src_terminal: int
    dst: str
    dst_terminal: int
    points: tuple = ()
    wire_type: str = DEFAULT_WIRE_TYPE
    line_range: tuple = ()
    template: str = ""
    notes: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "output_path": str(self.output_path),
            "model_name": self.model_name,
            "type": self.wire_type,
            "src": self.src,
            "src_terminal": self.src_terminal,
            "dst": self.dst,
            "dst_terminal": self.dst_terminal,
            "points": [list(point) for point in self.points],
            "line_range": list(self.line_range),
            "template": self.template,
            "notes": list(self.notes),
        }

    def describe(self) -> str:
        route = ("折点 %s" % _format_points(self.points)) if self.points \
            else "无折点"

        return "%s:%d — %s:%d（%s，%s）→ %s 第 %d~%d 行" % (
            self.src, self.src_terminal, self.dst, self.dst_terminal,
            self.wire_type, route, self.output_path.name,
            self.line_range[0] if self.line_range else 0,
            self.line_range[1] if self.line_range else 0)


# ---------------------------------------------------------------------------
# 对外接口：连线
# ---------------------------------------------------------------------------

def _resolve_target(model_path: Path, output_path, model_name):
    if output_path is None:
        target = model_path.with_name("%s%s%s" % (model_path.stem,
                                                 DEFAULT_OUTPUT_SUFFIX,
                                                 model_path.suffix))
    else:
        target = Path(output_path)

    return target, (model_name or target.stem)


def connect_components(model_path, component_a, port_a, component_b, port_b,
                       waypoints=None, *, output_path=None,
                       model_name: str | None = None,
                       overwrite: bool = False,
                       wire_type: str = DEFAULT_WIRE_TYPE,
                       allow_existing: bool = False,
                       strict_terminals: bool = False) -> Wire:
    """在 model_path 的**副本**里把两个端子连起来（真实电气连接，不是画线）。

    参数
    ----
    model_path       源模型（只读，绝不写回；输出默认 `<stem>_wired.plecs`）
    component_a/b    元件名（必须在该模型里真实存在）
    port_a/port_b    端子号（≥1；有证据时校验，见 TerminalInfo）
    waypoints        可选折点 [(x, y), ...]，须落在模型坐标网格上
    wire_type        `Wire`（电气，缺省）/ `Signal`（信号）——必须是模型里已有的类型
    allow_existing   已存在同一端子对时是否仍然重复连线（默认拒绝）
    strict_terminals 端子编号无法从模型确认时是否直接拒绝（默认放行并标注）

    电气连通性由 `SrcComponent/SrcTerminal/DstComponent/DstTerminal` 决定；
    `waypoints` 只影响走线形状，不影响网表。
    """

    return connect_components_batch(
        model_path,
        [{"component_a": component_a, "port_a": port_a,
          "component_b": component_b, "port_b": port_b,
          "waypoints": waypoints, "wire_type": wire_type}],
        output_path=output_path, model_name=model_name, overwrite=overwrite,
        wire_type=wire_type, allow_existing=allow_existing,
        strict_terminals=strict_terminals,
    )[0]


def connect_components_batch(model_path, connections, *, output_path=None,
                             model_name: str | None = None,
                             overwrite: bool = False,
                             wire_type: str = DEFAULT_WIRE_TYPE,
                             allow_existing: bool = False,
                             strict_terminals: bool = False,
                             wire_fallback_models=()) -> list:
    """一次写入多条连线（同一次磁盘写入，任何一条不合法则整体不写）。

    `wire_fallback_models` 只在 model_path 里一条连线都没有（空白画布）时用：
    到这些模型里借一条同类 Connection 样板（字段顺序 / 缩进 / 写法）。
    """

    document = PlecsDocument.load(model_path)
    target, resolved_name = _resolve_target(document.path, output_path,
                                            model_name)
    grid = coordinate_grid(document)

    # 网格是从模型里的坐标反推的：模型太单薄（例如只剩这次刚放的元件）时会推出
    # 偏粗的网格，把合法折点误判成「不在网格上」。备用模型的网格参与取小值。
    grids = [grid]

    for model in wire_fallback_models:
        other = (model if isinstance(model, PlecsDocument)
                 else PlecsDocument.load(model))

        if other.path != document.path and other.components:
            grids.append(coordinate_grid(other))

    if len(grids) > 1:
        grid = min(grids)

    template = connection_template(document, wire_type,
                                   fallback_models=wire_fallback_models)
    by_component, by_type = _terminal_observations(document)
    existing = _existing_pairs(document)
    before_count = len(document.connections)
    plans: list = []
    blocks: list = []
    seen: dict = {}

    for value in connections:
        spec = WireSpec.from_value(value, default_wire_type=wire_type)
        spec.validate(grid)
        spec, notes = _plan(document, spec, by_component=by_component,
                            by_type=by_type, existing=existing,
                            allow_existing=allow_existing,
                            strict_terminals=strict_terminals)

        if spec.key() in seen:
            raise WireError("同一次连线里出现重复端子对：%s（与 %s 相同）"
                            % (spec.describe(), seen[spec.key()]))

        seen[spec.key()] = spec.describe()
        notes.insert(0, template.describe())
        blocks.append(render_connection(spec, template))
        plans.append((spec, notes))

    if not plans:
        raise WireError("没有要写入的连线（connections 为空）")

    path, ranges = _write(document, blocks, target, resolved_name, overwrite)
    _verify_written(path, [spec for spec, _ in plans],
                    before_count + len(plans))

    return [
        Wire(output_path=path, model_name=resolved_name,
             src=spec.component_a, src_terminal=spec.port_a,
             dst=spec.component_b, dst_terminal=spec.port_b,
             points=tuple(spec.waypoints), wire_type=spec.wire_type,
             line_range=ranges[index], template=template.source, notes=notes)
        for index, (spec, notes) in enumerate(plans)
    ]


# ---------------------------------------------------------------------------
# 对外接口：只读查询（连线列表 / 电气网络）
# ---------------------------------------------------------------------------

def list_connections(model_path) -> list:
    """只读：列出模型里全部连线（Branch 已展开成「一条到多个终点」）。"""

    document = (model_path if isinstance(model_path, PlecsDocument)
                else PlecsDocument.load(model_path))

    return [
        {
            "type": connection["type"],
            "src": connection["src"],
            "src_terminal": connection["src_terminal"],
            "targets": [
                {"component": link["to"], "terminal": link["to_terminal"],
                 "points": [list(point) for point in link["points"]]}
                for link in connection["links"]
            ],
            "line_range": list(connection["line_range"]),
        }
        for connection in document.connections
    ]


def _nets(model_path, wire_type):
    document = (model_path if isinstance(model_path, PlecsDocument)
                else PlecsDocument.load(model_path))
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
        if wire_type is not None and connection["type"] != wire_type:
            continue

        src = connection["src"]
        src_terminal = connection["src_terminal"]

        if not src or src_terminal is None:
            continue

        for link in connection["links"]:
            if not link["to"] or link["to_terminal"] is None:
                continue

            union((src, src_terminal), (link["to"], link["to_terminal"]))

    groups: dict = {}

    for node in list(parent):
        groups.setdefault(find(node), []).append(node)

    nets = [{"terminals": sorted(terminals), "size": len(terminals)}
            for terminals in groups.values()]
    nets.sort(key=lambda item: (-item["size"], item["terminals"]))

    return nets


def electrical_nets(model_path,
                    wire_type: str | None = ELECTRICAL_WIRE_TYPE) -> list:
    """只读：按端子字段做并查集，得到电气网络（每一网 = 一组端子）。

    `wire_type` 缺省只看 `Wire`（电气连线）；`Signal` 是信号线，不属于电气网络。
    只靠 Src/Dst 端子字段，不看折点几何——视觉交叉不会造成连通。
    """

    return _nets(model_path, wire_type)


def same_net(model_path, component_a, port_a, component_b, port_b,
             wire_type: str | None = ELECTRICAL_WIRE_TYPE) -> bool:
    """只读：两个端子是否处于同一个电气网络（同一组端子字段连通）。"""

    document = (model_path if isinstance(model_path, PlecsDocument)
                else PlecsDocument.load(model_path))
    block_a = _resolve_component(document, component_a)
    block_b = _resolve_component(document, component_b)
    left = (block_a.name, _as_port(port_a))
    right = (block_b.name, _as_port(port_b))

    for net in _nets(document, wire_type):
        terminals = [tuple(item) for item in net["terminals"]]

        if left in terminals and right in terminals:
            return True

    return False


def describe_wiring(model_path) -> str:
    """只读：一行摘要（连线数 / 类型分布 / 电气网络数）。"""

    document = (model_path if isinstance(model_path, PlecsDocument)
                else PlecsDocument.load(model_path))
    kinds: dict = {}

    for connection in document.connections:
        kinds[connection["type"] or "空"] = kinds.get(
            connection["type"] or "空", 0) + 1

    nets = _nets(document, ELECTRICAL_WIRE_TYPE)
    biggest = nets[0]["size"] if nets else 0

    return ("%s：%d 条连线（%s）、%d 个电气网络（最大 %d 个端子）"
            % (document.path.name, len(document.connections),
               "，".join("%s %d" % item for item in sorted(kinds.items())),
               len(nets), biggest))


# ---------------------------------------------------------------------------
# CLI（只读检查用）
# ---------------------------------------------------------------------------

def main(argv: list | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="PLECS 元件连线工具（只读检查 / 生成新模型副本）")
    parser.add_argument("--model", required=True, help="源 .plecs 文件")
    parser.add_argument("--connections", action="store_true",
                        help="列出全部连线（Branch 已展开）")
    parser.add_argument("--nets", action="store_true",
                        help="列出电气网络（Type Wire 的并查集）")
    parser.add_argument("--grid", action="store_true", help="打印模型坐标网格")
    parser.add_argument("--terminals", action="store_true",
                        help="按元件类型汇总端子号与出处证据（取证一把梭）")

    args = parser.parse_args(argv)
    document = PlecsDocument.load(args.model)
    print(describe_wiring(document))

    if args.grid:
        print("坐标网格：%d" % coordinate_grid(document))

    if args.connections:
        print("")

        for connection in list_connections(document):
            targets = ", ".join("%s:%s" % (item["component"], item["terminal"])
                                for item in connection["targets"])
            print("  第 %d~%d 行  %s  %s:%s → %s"
                  % (connection["line_range"][0], connection["line_range"][1],
                     connection["type"], connection["src"],
                     connection["src_terminal"], targets))

    if args.nets:
        print("")

        for index, net in enumerate(electrical_nets(document), start=1):
            print("  网络 %d（%d 个端子）：%s"
                  % (index, net["size"],
                     ", ".join("%s:%d" % tuple(item)
                               for item in net["terminals"])))

    if args.terminals:
        print("")
        print(describe_terminals(document).rstrip())

    return 0


if __name__ == "__main__":                                        # pragma: no cover
    raise SystemExit(main())
