"""通用电路搭建（V7.5）：把「元件清单 + 连接表」写成一张新的 .plecs 电路。

职责边界
--------
- **只做编排层**：元件的渲染与落盘复用 `component_placer`（元件块构造 / 字段
  打补丁 / 另存为 / 根 Name 改写），连线写入复用 `component_wirer`
  （真实 `Connection` 写入 + 回读校验），模板证据链复用 `topology_builder`
  （`mine_templates` / `_render_part` / `_stage`）。本模块**不重写**这些逻辑，
  否则两套渲染代码迟早会漂移。
- **与 `build_buck` 的区别**：`build_buck` 是「一种拓扑 + 一组物理参数」的
  专用生成器；本模块是「任意元件 + 任意连接表」的通用生成器，拓扑知识
  由调用方给出，本模块只负责**校验它有没有证据、写进去、再读出来核对**。
- **端子号必须来自证据**：每个 (元件类型, 端子号) 都要在同类型元件的真实
  连线里出现过（`component_terminals`）。查不到证据就报错并列出可用端子，
  绝不按「1=正 2=负」去猜——猜错的电路载入后是 `Cannot create connection`。
- **一个端子只能被一条 Connection 使用**（PLECS 实测约束）。因此连接表支持
  两种写法：两端式 `{a: "L1", pa: 2, b: "C1", pb: 1}` 与网络式
  `{net: "VOUT", terminals: [["L1", 2], ["C1", 1], ["R1", 1]]}`；
  网络式会把第一个端子当根、其余转成 `Branch { }`，天然满足该约束。
  两端式写法里同一端子被引用两次 → 直接报错并提示改网络式。
- **只写新文件**：模板模型只读，写完后逐字节比对源文件未被改动。
- **写完自证**：重解析输出文件，核对元件（名称/类型/坐标/参数）、连线条数、
  每条连线的端子对是否真的同网；`verify=True` 时任一不符即删除半成品。
"""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

from .component_placer import (DEFAULT_FLIPPED, PlacementError, PlecsDocument,
                               ROTATION_DIRECTIONS)
from .component_wirer import (ELECTRICAL_WIRE_TYPE, SIGNAL_WIRE_TYPE, WireError,
                              connect_components_batch, component_terminals,
                              electrical_nets)
from .topology_builder import (MARGIN, PlacedPart, TopologyError,
                               _declare_output_terminals, _ensure_plain_name,
                               _frame_canvas, _render_part, _stage,
                               _suggest_origin, mine_templates)
from .routing import describe_geometry, route_net


class CircuitError(PlacementError):
    """通用电路搭建失败（参数不合法 / 缺证据 / 自证不符）。"""


WIRE_TYPES = (ELECTRICAL_WIRE_TYPE, SIGNAL_WIRE_TYPE)
FLIPPED_VALUES = ("on", "off")

# "Resistor:R1:100:200" / "Resistor:R1:100:200:90"
_STRING_PART_RE = re.compile(
    r"^(?P<type>[^:]+?)\s*:\s*(?P<name>[^:]+?)\s*:\s*(?P<x>[^:]+?)\s*:"
    r"\s*(?P<y>[^:]+?)\s*(?::\s*(?P<rotation>[^:]+))?$")

# "L1:2-C1:1"（元件名里带 `-` 时请改用 dict 写法）
_STRING_LINK_SPLIT = re.compile(r"\s*--?\s*")


def _finite_int(value, label: str) -> int:
    """坐标必须是有限整数（拒绝 bool / 浮点 / 字符串杂项）。"""

    if isinstance(value, bool):
        raise CircuitError("%s 必须是整数，收到布尔值 %r" % (label, value))

    try:
        number = float(str(value).strip()) if not isinstance(
            value, (int, float)) else float(value)
    except (TypeError, ValueError):
        raise CircuitError("%s 必须是整数，收到 %r" % (label, value)) from None

    if not number == number or number in (float("inf"), float("-inf")):
        raise CircuitError("%s 必须是有限整数，收到 %r" % (label, value))

    if int(number) != number:
        raise CircuitError("%s 必须是整数，收到 %r" % (label, value))

    return int(number)


def _as_port(value, label: str) -> int:
    """端子号必须是 ≥1 的整数（与 component_wirer 的规则保持一致）。"""

    port = _finite_int(value, label)

    if port < 1:
        raise CircuitError("%s 必须是 ≥1 的整数，收到 %r" % (label, value))

    return port


# ---------------------------------------------------------------------------
# 元件请求
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PartSpec:
    """一个待放置的元件（类型 + 名称 + 坐标 + 朝向 + 参数）。"""

    component_type: str
    name: str
    x: int | None = None
    y: int | None = None
    rotation: int = 0
    flipped: str = DEFAULT_FLIPPED
    parameters: tuple = ()                 # ((参数名, 值文本), ...)

    @classmethod
    def from_value(cls, value) -> "PartSpec":
        if isinstance(value, PartSpec):
            return value

        if isinstance(value, dict):
            data = dict(value)

        elif isinstance(value, str):
            match = _STRING_PART_RE.match(value.strip())

            if match is None:
                raise CircuitError(
                    "无法识别的元件写法：%r；"
                    "应为 dict 或 \"Type:Name:x:y[:rotation]\"，"
                    "例如 \"Resistor:R1:100:200\"" % (value,))

            data = {
                "component_type": match.group("type"),
                "name": match.group("name"),
                "x": match.group("x"),
                "y": match.group("y"),
                "rotation": match.group("rotation"),
            }

        elif isinstance(value, (list, tuple)):
            keys = ("component_type", "name", "x", "y", "rotation", "parameters")
            data = dict(zip(keys, value))

        else:
            raise CircuitError("无法识别的元件请求：%r" % (value,))

        # 兼容更顺手的短键名（type / pos）
        if "component_type" not in data and "type" in data:
            data["component_type"] = data.pop("type")

        for key in ("component_type", "name"):
            if key not in data or data[key] is None:
                raise CircuitError("元件请求缺少字段 %s：%r" % (key, value))

        name = str(data["name"]).strip()
        has_x = data.get("x") is not None and str(data.get("x")).strip() != ""
        has_y = data.get("y") is not None and str(data.get("y")).strip() != ""

        if has_x != has_y:
            raise CircuitError("%s 的坐标要么都给 (x, y)，要么都不给（自动布局），"
                               "收到 x=%r y=%r" % (name, data.get("x"),
                                                   data.get("y")))

        rotation = data.get("rotation")
        rotation = 0 if rotation is None or str(rotation).strip() == "" \
            else _finite_int(rotation, "%s 的 rotation" % name)

        parameters = data.get("parameters") or ()

        if isinstance(parameters, dict):
            parameters = tuple((str(key), str(item))
                               for key, item in parameters.items())

        elif parameters and not isinstance(parameters, (list, tuple)):
            raise CircuitError("%s 的 parameters 必须是 {参数名: 值} 字典" % name)

        spec = cls(
            component_type=str(data["component_type"]).strip(),
            name=name,
            x=_finite_int(data["x"], "%s 的 x" % name) if has_x else None,
            y=_finite_int(data["y"], "%s 的 y" % name) if has_y else None,
            rotation=rotation,
            flipped=str(data.get("flipped") or DEFAULT_FLIPPED).strip().lower(),
            parameters=tuple((str(name), str(text))
                             for name, text in parameters),
        )
        spec.validate()

        return spec

    def validate(self) -> None:
        if not self.component_type:
            raise CircuitError("元件类型不能为空")

        if not self.name:
            raise CircuitError("元件名不能为空")

        if "\n" in self.name or "\r" in self.name:
            raise CircuitError("元件名不能含换行：%r" % self.name)

        if self.rotation not in ROTATION_DIRECTIONS:
            raise CircuitError("%s 的 rotation 只支持 %s，收到 %r"
                               % (self.name, sorted(ROTATION_DIRECTIONS),
                                  self.rotation))

        if self.flipped not in FLIPPED_VALUES:
            raise CircuitError("%s 的 flipped 只支持 %s，收到 %r"
                               % (self.name, list(FLIPPED_VALUES), self.flipped))

        seen = set()

        for variable, _ in self.parameters:
            if not variable.strip():
                raise CircuitError("%s 有空参数名" % self.name)

            if variable in seen:
                raise CircuitError("%s 的参数 %s 重复" % (self.name, variable))

            seen.add(variable)

    def parameter_dict(self) -> dict:
        return {name: value for name, value in self.parameters}

    def to_placed_part(self) -> PlacedPart:
        """转成 topology_builder 的渲染入参（`_render_part` 用它取朝向/参数）。"""

        if self.x is None or self.y is None:
            raise CircuitError("%s 还没有坐标：请先经 plan_circuit 自动布局"
                               % self.name)

        return PlacedPart(
            key=self.name, name=self.name,
            component_type=self.component_type, role="用户指定",
            x=self.x, y=self.y,
            direction=ROTATION_DIRECTIONS[self.rotation],
            flipped=self.flipped, parameters=self.parameters,
        )

    def as_dict(self) -> dict:
        return {
            "type": self.component_type, "name": self.name,
            "position": (None if self.x is None or self.y is None
                         else [self.x, self.y]),
            "rotation": self.rotation,
            "flipped": self.flipped, "parameters": self.parameter_dict(),
        }

    def describe(self) -> str:
        params = "，".join("%s=%s" % pair for pair in self.parameters) or "无参数"
        position = ("@(%d, %d)" % (self.x, self.y)
                    if self.x is not None else "@(自动布局)")

        return "%s <%s> %s rotation=%d flipped=%s —— %s" % (
            self.name, self.component_type, position,
            self.rotation, self.flipped, params)


# ---------------------------------------------------------------------------
# 连线请求
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LinkSpec:
    """一条待写入的连接（根端子 + 主目标 + 可选分支 + 走线折点）。"""

    component_a: str
    port_a: int
    component_b: str
    port_b: int
    wire_type: str = ELECTRICAL_WIRE_TYPE
    waypoints: tuple = ()
    branches: tuple = ()                   # ((元件名, 端子号, 折点元组), ...)
    chain: bool = False                    # 分支串成嵌套链（仅 BUCK 用；见
                                           # component_wirer._is_branch_chain）
    # 原始 `Connection` 几何的忠实副本：`(顶层 Points, 节点元组)`，
    # 节点 = `(折点元组, 元件名, 端子号, 子节点元组)`。
    #
    # 与 `branches` 的差别是「形状」：`branches` 只会平铺或串成单链，而真实
    # 模型里存在多叉 + 纯分叉节点（只有 `Points`、没有 `DstComponent`），
    # 压平之后「谁挂在哪一层」就丢了。往返时把这份树原样写回，
    # 重建出的连接段才与原始一致（`Fault -32500` 的根因，详见
    # component_wirer.WireSpec.tree 的注释）。
    tree: tuple = ()

    @classmethod
    def from_value(cls, value,
                   default_wire_type: str = ELECTRICAL_WIRE_TYPE) -> "LinkSpec":
        if isinstance(value, LinkSpec):
            return value

        if isinstance(value, dict):
            data = dict(value)

        elif isinstance(value, str):
            # "L1:2-C1:1"：只按 `-` 切成两段，元件名里带 `-` 请改用 dict
            pieces = _STRING_LINK_SPLIT.split(value.strip())

            if len(pieces) != 2:
                raise CircuitError(
                    "无法识别的连线写法：%r；应为 \"元件A:端子-元件B:端子\"，"
                    "例如 \"L1:2-C1:1\"（元件名含 `-` 时请用 dict 写法）"
                    % (value,))

            parsed = []

            for piece in pieces:
                if ":" not in piece:
                    raise CircuitError("连线 %r 的 %r 缺少端子号（写成 元件:端子）"
                                       % (value, piece))

                name, port = piece.rsplit(":", 1)
                parsed.append((name.strip(), port))

            data = {
                "component_a": parsed[0][0], "port_a": parsed[0][1],
                "component_b": parsed[1][0], "port_b": parsed[1][1],
            }

        elif isinstance(value, (list, tuple)) and len(value) >= 4:
            keys = ("component_a", "port_a", "component_b", "port_b",
                    "waypoints", "wire_type")
            data = dict(zip(keys, value))

        else:
            raise CircuitError("无法识别的连线请求：%r" % (value,))

        # 兼容短键名 a/pa/b/pb
        for short, full in (("a", "component_a"), ("pa", "port_a"),
                            ("b", "component_b"), ("pb", "port_b")):
            if full not in data and short in data:
                data[full] = data.pop(short)

        for key in ("component_a", "port_a", "component_b", "port_b"):
            if key not in data or data[key] is None:
                raise CircuitError("连线请求缺少字段 %s：%r" % (key, value))

        waypoints = data.get("waypoints") or ()

        if isinstance(waypoints, (str, bytes)):
            raise CircuitError("waypoints 必须是 [(x, y), ...] 坐标序列：%r"
                               % (waypoints,))

        points = tuple((_finite_int(point[0], "折点 x"),
                        _finite_int(point[1], "折点 y"))
                       for point in waypoints)

        spec = cls(
            component_a=str(data["component_a"]).strip(),
            port_a=_as_port(data["port_a"], "端子号 port_a"),
            component_b=str(data["component_b"]).strip(),
            port_b=_as_port(data["port_b"], "端子号 port_b"),
            wire_type=str(data.get("wire_type") or default_wire_type).strip(),
            waypoints=points,
            branches=_normalize_branches(data.get("branches")),
            tree=_normalize_tree(data.get("tree")),
        )
        spec.validate()

        return spec

    def validate(self) -> None:
        if not self.component_a or not self.component_b:
            raise CircuitError("连线两端元件名都不能为空：%r / %r"
                               % (self.component_a, self.component_b))

        if self.tree and self.branches:
            raise CircuitError("tree 与 branches 只能给一个：tree 已经完整描述了"
                               "每个分支挂在哪个节点上")

        if self.tree:
            if tuple(self.waypoints) and tuple(self.waypoints) != tuple(
                    self.tree[0]):
                raise CircuitError("waypoints 与 tree 的顶层折点不一致：%r / %r"
                                   % (tuple(self.waypoints), tuple(self.tree[0])))

        if self.component_a == self.component_b and self.port_a == self.port_b:
            raise CircuitError("同一元件的同一端子不能自连：%s:%d"
                               % (self.component_a, self.port_a))

        if not self.wire_type:
            raise CircuitError("连线类型不能为空")

        if self.wire_type not in WIRE_TYPES:
            raise CircuitError("连线类型只支持 %s，收到 %r"
                               % (list(WIRE_TYPES), self.wire_type))

    def terminals(self) -> list:
        """本连接引用到的全部端子：根 + 主目标 + 分支目标。"""

        return [(self.component_a, self.port_a)] + self.targets()

    def targets(self) -> list:
        if self.tree:
            return _tree_terminals(self.tree)

        return ([(self.component_b, self.port_b)]
                + [(component, port) for component, port, _ in self.branches])

    def as_request(self) -> dict:
        """转成 component_wirer 的连线请求。"""

        request = {
            "component_a": self.component_a, "port_a": self.port_a,
            "component_b": self.component_b, "port_b": self.port_b,
            "wire_type": self.wire_type,
            "waypoints": list(self.waypoints),
            "branches": [(component, port, list(points))
                         for component, port, points in self.branches],
            "chain": bool(self.chain),
        }

        if self.tree:
            request["tree"] = _tree_as_request(self.tree)

        return request

    def describe(self) -> str:
        route = ("，折点 %s" % [list(point) for point in self.waypoints]
                 if self.waypoints else "")
        branch = ("，另 %d 个分支（%s）" % (
            len(self.branches),
            "、".join("%s:%d" % (component, port)
                      for component, port, _ in self.branches))
            if self.branches else "")

        if self.tree:
            branch = "，原始 Branch 树（%d 个节点）" % _tree_size(self.tree)

        return "%s:%d — %s:%d（%s%s%s）" % (
            self.component_a, self.port_a, self.component_b, self.port_b,
            self.wire_type, route, branch)


def _normalize_tree(value) -> tuple:
    """原始 `Branch` 树归一化：`(顶层折点, 节点元组)`。

    节点 = `(折点元组, 元件名, 端子号, 子节点元组)`；元件名为空字符串表示
    「纯分叉节点」（只有 `Points`、没有 `DstComponent`）——这种节点真实存在，
    而且层级位置决定连线怎么画，所以必须原样保留。
    """

    if not value:
        return ()

    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise CircuitError("tree 必须是 (顶层折点, 节点序列)：%r" % (value,))

    top = tuple((_finite_int(x, "折点 x"), _finite_int(y, "折点 y"))
                for x, y in value[0] or ())

    return (top, _normalize_tree_nodes(value[1]))


def _normalize_tree_nodes(nodes) -> tuple:
    result = []

    for index, item in enumerate(nodes or ()):

        if not isinstance(item, (list, tuple)) or len(item) < 3:
            raise CircuitError("第 %d 个 tree 节点必须是 (折点, 元件名, 端子号"
                               "[, 子节点])：%r" % (index + 1, item))

        points = tuple((_finite_int(x, "折点 x"), _finite_int(y, "折点 y"))
                       for x, y in item[0] or ())
        component = "" if item[1] in (None, "") else str(item[1]).strip()
        port = None if item[2] in (None, "") else _as_port(item[2], "端子号")
        children = _normalize_tree_nodes(item[3] if len(item) > 3 else ())

        if component and port is None:
            raise CircuitError("tree 节点 %r 有元件名却没有端子号（若只是分叉点，"
                               "元件名留空）" % (item,))

        result.append((points, component, port, children))

    return tuple(result)


def _tree_terminals(tree) -> list:
    """树里所有带 `DstComponent` 的端子（DFS 序）。"""

    found = []

    def walk(nodes):
        for _, component, port, children in nodes:
            if component and (component, port) not in found:
                found.append((component, port))

            walk(children)

    walk(tree[1])
    return found


def _tree_size(tree) -> int:
    count = 0

    def walk(nodes):
        nonlocal count

        for _, _, _, children in nodes:
            count += 1
            walk(children)

    walk(tree[1])
    return count


def _tree_as_request(tree) -> list:
    """树 → 列表写法（便于 `component_wirer` 侧的规范化再校验）。"""

    def nodes_as_lists(nodes):
        return [[[list(point) for point in points], component, port,
                 nodes_as_lists(children)]
                for points, component, port, children in nodes]

    return [[list(point) for point in tree[0]], nodes_as_lists(tree[1])]


def _normalize_branches(value) -> tuple:
    """分支目标统一成 ((元件名, 端子号, 折点元组), ...)，并查重。"""

    if not value:
        return ()

    if isinstance(value, (str, bytes)):
        raise CircuitError("branches 必须是 [(元件, 端子[, 折点]), ...]：%r"
                           % (value,))

    targets = set()
    normalized = []

    for index, item in enumerate(value):

        if isinstance(item, dict):
            component = item.get("component") or item.get("name")
            port = item.get("port")
            points = item.get("waypoints") or ()

        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            component = item[0]
            port = item[1]
            points = item[2] if len(item) > 2 else ()

        else:
            raise CircuitError("第 %d 个分支写法无法识别：%r" % (index + 1, item))

        if not component or port is None:
            raise CircuitError("第 %d 个分支缺少元件名或端子号：%r"
                               % (index + 1, item))

        if isinstance(points, (str, bytes)):
            raise CircuitError("分支折点必须是 [(x, y), ...]：%r" % (points,))

        pair = (str(component).strip(), _as_port(port, "分支端子号"))

        if pair in targets:
            raise CircuitError("分支目标重复：%s:%d" % pair)

        targets.add(pair)
        normalized.append((pair[0], pair[1],
                           tuple((_finite_int(x, "折点 x"),
                                  _finite_int(y, "折点 y"))
                                 for x, y in points)))

    return tuple(normalized)


def link_from_net(net: str, terminals, *,
                  wire_type: str = ELECTRICAL_WIRE_TYPE) -> LinkSpec:
    """网络式写法 → 一条带分支的连接。

    PLECS 里同一端子不允许被两条 Connection 使用，所以「一个网络上的 N 个端子」
    必须写成「1 条 Connection + N-1 个 Branch」。这里第一个端子作为根端子，
    其余按给定顺序转成分支。
    """

    if not isinstance(terminals, (list, tuple)) or len(terminals) < 2:
        raise CircuitError("网络 %r 至少需要 2 个端子，收到 %r"
                           % (net, terminals))

    pairs = []

    for item in terminals:

        if isinstance(item, dict):
            component = item.get("component") or item.get("name")
            port = item.get("port")

        elif isinstance(item, (list, tuple)) and len(item) == 2:
            component, port = item

        else:
            raise CircuitError("网络 %r 的端子写法无法识别：%r" % (net, item))

        if not component or port is None:
            raise CircuitError("网络 %r 的端子缺少元件名或端子号：%r"
                               % (net, item))

        pairs.append((str(component).strip(), _as_port(port, "端子号")))

    unique: list = []

    for pair in pairs:
        if pair in unique:
            raise CircuitError("网络 %r 里端子重复：%s:%d"
                               % (net, pair[0], pair[1]))

        unique.append(pair)

    return LinkSpec(component_a=unique[0][0], port_a=unique[0][1],
                    component_b=unique[1][0], port_b=unique[1][1],
                    wire_type=wire_type,
                    branches=tuple((component, port, ())
                                   for component, port in unique[2:]))


def _normalize_links(values, default_wire_type: str = ELECTRICAL_WIRE_TYPE
                     ) -> list:
    """把 links 列表归一化成 [LinkSpec]；支持两端式、网络式、字符串三种写法。"""

    if values is None:
        return []

    if isinstance(values, (str, dict, LinkSpec)):
        values = [values]

    if not isinstance(values, (list, tuple)):
        raise CircuitError("links 必须是连线列表（或单个写法）：%r" % (values,))

    links = []

    for value in values:

        if isinstance(value, dict) and str(value.get("net") or "").strip():
            links.append(link_from_net(
                str(value["net"]).strip(), value.get("terminals") or [],
                wire_type=str(value.get("wire_type") or default_wire_type)))

        else:
            links.append(LinkSpec.from_value(
                value, default_wire_type=default_wire_type))

    return links


# ---------------------------------------------------------------------------
# 自动布局（没给坐标的元件按功能区排开）
# ---------------------------------------------------------------------------
#
# 间距沿用 BUCK 布局的实测安全值：相邻元件至少留 300 格，否则 PLECS 的自动
# 路由会把连线压在元件符号上，载入时报 Cannot create connection。

AUTO_LAYOUT_DX = 300
AUTO_LAYOUT_DY = 200
AUTO_LAYOUT_COLUMNS = 4

# 控制/信号类元件：自动布局时集中到顶部「控制带」，按信号流从左到右排，
# 不再与功率器件混进同一个网格里（解决 PID/求和/比较器被拆散的问题）。
_CONTROL_TYPES = {
    "Sum", "Reference", "RelationalOperator", "TriangleGenerator",
    "SawtoothGenerator", "PulseGenerator", "Constant", "Step", "Function",
    "Gain", "Math", "SignalGenerator", "SineWaveGenerator", "RampGenerator",
    "Clock", "Manual Switch", "Switch", "Mux", "Demux", "SampleAndHold",
    "Differentiator", "Integrator", "TransferFunction",
}

# 信号标签（From / Goto）：归入控制带，紧邻它们桥接的模块。
_SIGNAL_TYPES = {"From", "Goto"}

# 测量/观察类元件：放在功率带下方单独一排，靠近被测对象。
_MEASURE_TYPES = {"Voltmeter", "Ammeter", "Scope", "Output", "Probe"}


def _component_kind(component_type: str) -> str:
    """把元件类型归入 control / signal / measure / power 四类。"""

    kind = component_type.strip()

    if kind in _SIGNAL_TYPES:
        return "signal"

    if kind in _CONTROL_TYPES:
        return "control"

    if kind in _MEASURE_TYPES:
        return "measure"

    return "power"


def _control_flow_order(specs, link_specs) -> list:
    """按信号流给控制类元件排序（拓扑序，同层稳定按输入顺序）。"""

    names = [spec.name for spec in specs]
    name_set = set(names)
    indeg = {name: 0 for name in names}
    adj = {name: [] for name in names}

    def add_edge(src, dst) -> None:
        if src != dst and src in name_set and dst in name_set:
            adj[src].append(dst)
            indeg[dst] += 1

    for spec in (link_specs or ()):
        add_edge(spec.component_a, spec.component_b)

        for component, _port, _points in getattr(spec, "branches", ()) or ():
            add_edge(spec.component_a, component)

    order: list = []
    placed: set = set()

    while len(order) < len(names):
        progressed = False

        for name in names:
            if name in placed:
                continue

            if indeg[name] <= 0:
                order.append(name)
                placed.add(name)

                for nxt in adj[name]:
                    indeg[nxt] -= 1

                progressed = True
                break

        if not progressed:
            # 出现环或重复边导致的不可达：剩余元件按输入顺序兜底
            for name in names:
                if name not in placed:
                    order.append(name)
                    placed.add(name)
            break

    by_name = {spec.name: spec for spec in specs}

    return [by_name[name] for name in order]


def _fill_band(specs, taken, start_x, start_y, columns):
    """把一组元件从左到右、按 columns 列换行排进网格。"""

    filled = []
    slot = 0

    for spec in specs:
        while True:
            column = slot % columns
            row = slot // columns
            slot += 1
            x = start_x + column * AUTO_LAYOUT_DX
            y = start_y + row * AUTO_LAYOUT_DY

            if (x, y) not in taken:
                break

        taken.add((x, y))
        filled.append(replace(spec, x=x, y=y))

    if specs:
        next_y = start_y + ((slot - 1) // columns + 1) * AUTO_LAYOUT_DY
    else:
        next_y = start_y

    return filled, next_y


def _assign_positions(specs, *, origin, occupied=(),
                      columns: int = AUTO_LAYOUT_COLUMNS,
                      link_specs=None):
    """给缺坐标的元件补坐标；已有坐标的一个都不动。

    缺坐标的元件按功能区从上到下排：
      1. 控制带：控制/信号类元件，按信号流从左到右（Sum → PID → 比较器…）；
      2. 功率带：电阻/电容/电感/开关/电源等，按网格排；
      3. 测量带：电压表/电流表/示波器/Output，单独一排。
    """

    taken = set(occupied)
    explicit = []

    for spec in specs:
        if spec.x is not None and spec.y is not None:
            taken.add((spec.x, spec.y))
            explicit.append(spec)

    pending = [spec for spec in specs
               if spec.x is None or spec.y is None]

    if not pending:
        return list(specs)

    control, power, measure = [], [], []

    for spec in pending:
        kind = _component_kind(spec.component_type)

        if kind in ("control", "signal"):
            control.append(spec)
        elif kind == "measure":
            measure.append(spec)
        else:
            power.append(spec)

    control = _control_flow_order(control, link_specs)

    start_x, start_y = origin
    placed_control, y1 = _fill_band(control, taken, start_x, start_y, columns)
    placed_power, y2 = _fill_band(power, taken, start_x, y1, columns)
    placed_measure, _ = _fill_band(measure, taken, start_x, y2, columns)

    by_name = {spec.name: spec for spec in explicit}

    for spec in placed_control + placed_power + placed_measure:
        by_name[spec.name] = spec

    return [by_name[spec.name] for spec in specs]


def _route_links(specs, link_specs, document, *, blank_canvas: bool) -> list:
    """给缺折点的连线补正交折点（算法见 `routing.route_net`）。

    为什么必须放在这里（`_plan_with_library` 的末尾）
    -------------------------------------------------
    折点由**元件坐标**算出来，而坐标要到 `_assign_positions` 之后才存在。
    `link_from_net` 是纯函数、看不到坐标，所以它只负责组织拓扑（谁是根、
    谁是 Branch），走线统一在这一步补——这正是 R1 幽灵线消失的地方。

    这一层缺失的后果是实测过的：`netlist.netlist_to_model` 的结构层重建
    产出 8 条 R1 error，载入 PLECS 后 `Fault -32500: Unconnected terminals
    overlapped by other elements`，仿真直接被拒。

    尊重显式走线：调用方（或 `parse_netlist` 回填）已经给了 `waypoints`，
    或每个分支都带了折点，就原样保留，绝不覆盖。
    """

    positions = {}
    directions = {}
    kinds = {}

    if not blank_canvas:
        for block in document.components:
            positions[block.name] = (block.position[0], block.position[1])
            directions[block.name] = block.direction
            kinds[block.name] = block.component_type

    for spec in specs:
        if spec.x is None or spec.y is None:
            continue

        positions[spec.name] = (spec.x, spec.y)
        directions[spec.name] = ROTATION_DIRECTIONS[spec.rotation]
        kinds[spec.name] = spec.component_type

    routed = []

    for spec in link_specs:
        # 信号线一律保持原样：原模型里 6 条栅极线和 `Vm_dc:3 → OUT_VBUS`
        # 都是无折点的直连，而给短直线硬加折点会让折点压到起端端子上，
        # PLECS 报 `Unconnected terminals overlapped by other elements`。
        if spec.wire_type != ELECTRICAL_WIRE_TYPE:
            routed.append(spec)
            continue

        if spec.tree:
            # 往返路径：折点/分支层级全部来自原始模型，原样保留。
            # 重算会退化成「平铺 + 单一主干」，丢掉纯分叉节点，
            # PLECS 载入后报 Fault -32500（详见 component_wirer.WireSpec.tree）。
            routed.append(spec)
            continue

        if spec.waypoints or (spec.branches
                              and all(points for _, _, points in spec.branches)):
            routed.append(spec)
            continue

        terminals = [(spec.component_a, spec.port_a),
                     (spec.component_b, spec.port_b)]
        terminals.extend((component, port)
                         for component, port, _ in spec.branches)

        trunk, branches = route_net(positions, directions, terminals,
                                    error=CircuitError, kinds=kinds)

        routed.append(replace(
            spec, waypoints=tuple(trunk),
            branches=tuple((component, port, tuple(points))
                           for (component, port), points in branches)))

    return routed, describe_geometry(positions, directions)


# ---------------------------------------------------------------------------
# 设计图纸（纯数据，未写盘）
# ---------------------------------------------------------------------------

@dataclass
class CircuitPlan:
    """一张待写入的电路图纸：元件 + 连线 + 模板库 + 备注。"""

    template_model: Path
    model_name: str
    parts: list
    links: list
    library: object
    notes: list = field(default_factory=list)
    blank_canvas: bool = False

    def requirements(self) -> dict:
        return {spec.component_type: set() for spec in self.parts}

    def requests(self) -> list:
        return [spec.as_request() for spec in self.links]

    def positions(self) -> list:
        return [(spec.x, spec.y) for spec in self.parts]

    def names(self) -> list:
        return [spec.name for spec in self.parts]

    def as_dict(self) -> dict:
        return {
            "template_model": str(self.template_model),
            "model_name": self.model_name,
            "parts": [spec.as_dict() for spec in self.parts],
            "links": [spec.as_request() for spec in self.links],
            "notes": list(self.notes),
            "blank_canvas": self.blank_canvas,
        }

    def describe(self) -> str:
        lines = [
            "模板模型：%s" % self.template_model,
            "新模型名：%s" % self.model_name,
            "元件（%d 个）" % len(self.parts),
        ]

        for index, spec in enumerate(self.parts, start=1):
            lines.append("  %2d. %s" % (index, spec.describe()))

        lines.append("连线（%d 条 Connection）" % len(self.links))

        for index, spec in enumerate(self.links, start=1):
            lines.append("  %2d. %s" % (index, spec.describe()))

        if not self.links:
            lines.append("  （没有连线：只放元件，不接任何端子）")

        if self.notes:
            lines.append("备注")

            for note in self.notes:
                lines.append("  - %s" % note)

        return "\n".join(lines)


# ---------------------------------------------------------------------------
# 对外主接口：先规划（不写盘），再生成
# ---------------------------------------------------------------------------

def plan_circuit(template_model, parts, links=(),
                 *, wire_type: str = ELECTRICAL_WIRE_TYPE,
                 template_models=(), template_roots=None,
                 blank_canvas: bool = False, model_name: str | None = None,
                 auto_layout: bool = True) -> CircuitPlan:
    """校验「元件清单 + 连接表」，返回可写盘的设计图纸（不写任何文件）。

    参数
    ----
    template_model  画布模板（只读）：提供模型结构、根设置与元件模板证据
    parts           元件清单，支持三种写法：
                      dict  {"type": "Resistor", "name": "R1", "x": 100, "y": 200,
                             "rotation": 0, "flipped": "off",
                             "parameters": {"R": "10"}}
                      字符串 "Resistor:R1:100:200"（第 5 段可选 rotation）
                      元组   ("Resistor", "R1", 100, 200)
                    省略 x/y 时由 auto_layout 自动排网格。
    links           连接表，支持三种写法：
                      dict  {"a": "L1", "pa": 2, "b": "C1", "pb": 1}
                      字符串 "L1:2-C1:1"
                      网络式 {"net": "VOUT", "terminals": [["L1", 2], ["C1", 1]]}
                    （网络式会把第一个端子当根、其余写成 Branch —— PLECS 里同一
                    端子只允许属于一条 Connection）
    wire_type       缺省连线类型，`Wire`（电气）/ `Signal`（信号）
    template_models 额外的模板模型（缺省扫描 TEMPLATE_ROOTS 里的真实模型）
    template_roots  覆盖默认的模板扫描目录
    blank_canvas    清空画布内容，输出只含本次新电路
    auto_layout     给缺坐标的元件自动排网格

    任一校验不通过都抛 `CircuitError`，且**不产生任何文件**。
    """

    document = PlecsDocument.load(template_model)

    if not isinstance(parts, (list, tuple)) or not parts:
        raise CircuitError("parts 至少要给一个元件")

    specs = [PartSpec.from_value(value) for value in parts]
    existing_names = set() if blank_canvas else set(document.by_name)
    seen: set = set()

    for spec in specs:

        if spec.name in seen:
            raise CircuitError("同一次搭建里元件名重复：%s" % spec.name)

        if spec.name in existing_names:
            raise CircuitError("元件名 %s 在模板模型里已存在，换一个名字"
                               % spec.name)

        seen.add(spec.name)

    link_specs = _normalize_links(links, wire_type)
    known = seen | existing_names

    for spec in link_specs:

        for component, port in spec.terminals():
            if component not in known:
                raise CircuitError(
                    "连线引用了不存在的元件 %s（本次新增：%s；模板已有：%s）"
                    % (component, "、".join(sorted(seen)) or "无",
                       "、".join(sorted(existing_names)) or "无"))

    usage: dict = {}

    for spec in link_specs:
        for pair in spec.terminals():
            usage[pair] = usage.get(pair, 0) + 1

    reused = sorted(pair for pair, count in usage.items() if count > 1)

    if reused:
        raise CircuitError(
            "这些端子在连接表里被引用了不止一次：%s。"
            "PLECS 里同一端子只能属于一条 Connection"
            "（重复会报 Cannot create connection to terminal N）。"
            "请改成网络式写法 {\"net\": \"网络名\", \"terminals\": "
            "[[\"元件\", 端子], ...]}，本工具会自动把多余端子写成 Branch。"
            % "、".join("%s:%d" % pair for pair in reused))

    return _plan_with_library(
        document, specs, link_specs, seen=seen,
        existing_names=existing_names, template_models=template_models,
        template_roots=template_roots, blank_canvas=blank_canvas,
        model_name=model_name, auto_layout=auto_layout)


def _plan_with_library(document, specs, link_specs, *, seen, existing_names,
                       template_models, template_roots, blank_canvas,
                       model_name, auto_layout) -> CircuitPlan:
    """挖元件模板、校验端子/参数证据、补坐标（`plan_circuit` 的后半段）。"""

    try:
        library = mine_templates(
            {spec.component_type: set() for spec in specs},
            model_path=document.path,
            models=list(template_models) or None, roots=template_roots)

    except TopologyError as exc:
        raise CircuitError("找不到元件模板证据：%s" % exc) from exc

    ports_by_component: dict = {}

    for spec in link_specs:
        for component, port in spec.terminals():
            ports_by_component.setdefault(component, set()).add(port)

    notes: list = []

    for spec in specs:
        template = library.require(spec.component_type)
        allowed = set(template.terminals)
        used = ports_by_component.get(spec.name, set())

        if allowed:
            unknown = sorted(used - allowed)

            if unknown:
                raise CircuitError(
                    "%s(%s) 没有端子 %s：真实模型的证据里该类型可用端子 %s"
                    "（来源 %s / %s）"
                    % (spec.name, spec.component_type, unknown, sorted(allowed),
                       template.source.name, template.sample))

        elif used:
            notes.append(
                "%s(%s) 的端子编号查不到证据（模板 %s / %s 里该类型没有连线证据），"
                "按给定端子 %s 写入，正确性由 PLECS 负责"
                % (spec.name, spec.component_type, template.source.name,
                   template.sample, sorted(used)))

        known_parameters = set(template.parameter_names())
        unknown_parameters = sorted(set(spec.parameter_dict())
                                    - known_parameters)

        if unknown_parameters:
            raise CircuitError(
                "%s(%s) 的模板里没有参数 %s（可用：%s）"
                % (spec.name, spec.component_type, unknown_parameters,
                   sorted(known_parameters) or "无"))

    existing_terminals = ({} if blank_canvas else component_terminals(document))

    for component, ports in sorted(ports_by_component.items()):

        if component in seen:
            continue

        info = existing_terminals.get(component)

        if info is None:
            continue

        allowed = set(info.allowed)

        if not allowed:
            notes.append(
                "%s(%s) 的端子编号无法从模板模型确认（无同类连线、无 Terminal "
                "子块），按给定端子 %s 写入，正确性由 PLECS 负责"
                % (component, info.component_type, sorted(ports)))
            continue

        unknown = sorted(set(ports) - allowed)

        if unknown:
            raise CircuitError("%s(%s) 没有端子 %s：%s；可用端子 %s"
                               % (component, info.component_type, unknown,
                                  info.source, sorted(allowed)))

    if auto_layout:
        needs_layout = any(spec.x is None or spec.y is None for spec in specs)
        origin = ((MARGIN, MARGIN)
                  if blank_canvas or not document.components
                  else _suggest_origin(document))
        occupied = (set() if blank_canvas
                    else {tuple(block.position) for block in document.components})
        specs = _assign_positions(specs, origin=origin, occupied=occupied,
                                  link_specs=link_specs)

        if needs_layout:
            notes.append(
                "自动布局：控制模块（PID/求和/比较器等）按信号流集中排在顶部"
                "控制带，功率器件居中网格，测量元件在底部（间距 300×200）。")

    else:
        missing = [spec.name for spec in specs
                   if spec.x is None or spec.y is None]

        if missing:
            raise CircuitError("这些元件没有坐标且 auto_layout=False：%s"
                               % "、".join(missing))

    if blank_canvas:
        notes.append("已清空画布内容（原 %d 个元件 / %d 条连线），"
                     "输出只含本次新电路"
                     % (len(document.components), len(document.connections)))

    # 坐标已经定下来，现在统一补正交折点：缺这一步，多分支网会写成「顶层无
    # Points + 无折点 Branch」，lint 报 R1、PLECS 画幽灵线、仿真被拒
    # （Fault -32500）。
    link_specs, routing_note = _route_links(specs, link_specs, document,
                                            blank_canvas=bool(blank_canvas))

    if routing_note:
        notes.append("走线：" + routing_note)

    return CircuitPlan(template_model=document.path,
                       model_name=model_name or document.path.stem,
                       parts=specs, links=link_specs, library=library,
                       notes=notes, blank_canvas=bool(blank_canvas))


# ---------------------------------------------------------------------------
# 结果对象与写后自证
# ---------------------------------------------------------------------------

@dataclass
class CircuitBuild:
    """一次通用电路生成的结果（元件 + 连线 + 自证记录）。"""

    output_path: Path
    model_name: str
    plan: CircuitPlan
    components: list
    wires: list
    checks: list
    notes: list = field(default_factory=list)

    def ok(self) -> bool:
        return all(passed for _, passed, _ in self.checks)

    def failures(self) -> list:
        return [(" %s" % label, detail)
                for label, passed, detail in self.checks if not passed]

    def describe_checks(self) -> str:
        lines = []

        for label, passed, detail in self.checks:
            lines.append("  [%s] %s%s"
                         % ("通过" if passed else "失败", label,
                            "" if passed else "：%s" % detail))

        return "\n".join(lines)

    def describe(self) -> str:
        lines = [
            self.plan.describe(),
            "",
            "输出文件：%s" % self.output_path,
            "已写入元件 %d 个、Connection %d 条（其中 Wire %d / Signal %d）"
            % (len(self.components), len(self.wires),
               sum(1 for wire in self.wires if wire.wire_type == ELECTRICAL_WIRE_TYPE),
               sum(1 for wire in self.wires if wire.wire_type == SIGNAL_WIRE_TYPE)),
            "",
            "自证（%d 项）" % len(self.checks),
            self.describe_checks(),
        ]

        return "\n".join(lines)


_QUOTED_VALUE_RE = re.compile(r'^"(.*)"$', re.S)


def _values_equal(want, got) -> bool:
    """参数值比较：忽略引号/空白，数值按 float 比，其余按文本比。"""

    def _clean(value) -> str:
        text = str(value).strip()
        match = _QUOTED_VALUE_RE.match(text)

        if match:
            text = match.group(1)

        return text.strip()

    left, right = _clean(want), _clean(got)

    if left == right:
        return True

    try:
        return float(left) == float(right)

    except ValueError:
        return left.casefold() == right.casefold()


def _verify_circuit(before, target, plan, *, original_bytes: bytes,
                    blank_canvas: bool) -> list:
    """写入后回读：元件、参数、坐标、连线条数与端子对是否与请求一致。"""

    checks: list = []
    written = PlecsDocument.load(target)
    base_components = 0 if blank_canvas else len(before.components)
    base_connections = 0 if blank_canvas else len(before.connections)

    expected_components = base_components + len(plan.parts)
    checks.append((
        "元件总数 %d" % expected_components,
        len(written.components) == expected_components,
        "文件里是 %d 个（原 %d + 新增 %d 应为 %d）"
        % (len(written.components), base_components, len(plan.parts),
           expected_components),
    ))

    by_name = written.by_name
    absent = [spec.name for spec in plan.parts if spec.name not in by_name]
    checks.append(("新增元件全部落盘", not absent,
                   "文件里找不到：%s" % "、".join(absent)))

    problems: list = []

    for spec in plan.parts:
        block = by_name.get(spec.name)

        if block is None:
            problems.append("%s 缺失" % spec.name)
            continue

        if block.component_type != spec.component_type:
            problems.append("%s 类型是 %s，期望 %s"
                            % (spec.name, block.component_type,
                               spec.component_type))

        if tuple(block.position) != (spec.x, spec.y):
            problems.append("%s 坐标是 %s，期望 (%d, %d)"
                            % (spec.name, list(block.position),
                               spec.x, spec.y))

        actual = dict(block.parameters)

        for name, want in spec.parameters:
            got = actual.get(name)

            if got is None:
                problems.append("%s 缺少参数 %s" % (spec.name, name))

            elif not _values_equal(want, got):
                problems.append("%s.%s 期望 %r，文件里是 %r"
                                % (spec.name, name, want, got))

    checks.append(("元件类型/坐标/参数", not problems,
                   "；".join(problems[:6])))

    expected_connections = base_connections + len(plan.links)
    checks.append((
        "连线条数 %d" % expected_connections,
        len(written.connections) == expected_connections,
        "文件里是 %d 条（原 %d + 新增 %d 应为 %d）"
        % (len(written.connections), base_connections, len(plan.links),
           expected_connections),
    ))

    nets_by_type: dict = {}
    broken: list = []

    for spec in plan.links:

        if spec.wire_type not in nets_by_type:
            nets_by_type[spec.wire_type] = electrical_nets(target,
                                                           spec.wire_type)

        memberships: dict = {}

        for index, net in enumerate(nets_by_type[spec.wire_type]):
            for terminal in net["terminals"]:
                memberships[tuple(terminal)] = index

        root = memberships.get((spec.component_a, spec.port_a))

        for component, port in spec.targets():
            other = memberships.get((component, port))

            if root is None or other is None or root != other:
                broken.append("%s:%d — %s:%d" % (spec.component_a, spec.port_a,
                                                 component, port))

    checks.append(("连线端子对同网", not broken, "；".join(broken[:6])))

    unchanged = plan.template_model.read_bytes() == original_bytes
    checks.append(("模板模型未被改动", unchanged,
                   "源文件字节与写入前不一致"))

    return checks


# ---------------------------------------------------------------------------
# 对外主接口：真的把电路写进新文件
# ---------------------------------------------------------------------------

def build_circuit(template_model, output_file, parts, links=(),
                  *, wire_type: str = ELECTRICAL_WIRE_TYPE,
                  overwrite: bool = False, blank_canvas: bool = False,
                  model_name: str | None = None, verify: bool = True,
                  template_models=(), template_roots=None,
                  auto_layout: bool = True) -> CircuitBuild:
    """把「元件清单 + 连接表」写成一个新的 `.plecs` 文件。

    参数与 `plan_circuit` 一致，另有：
    output_file  输出 `.plecs` 路径（必须是**新**文件；已存在需 overwrite=True）
    verify       自证不符时是否报错并删除输出（默认 True；False 时保留文件、
                 把失败项写进返回结果）

    **模板模型只读**：元件先写进临时目录的副本，再由连线模块写到目标路径，
    写完后逐字节比对源文件未被改动。本函数不调用 PLECS 的任何 RPC。
    """

    source = Path(template_model)
    target = Path(output_file)

    if target.suffix.lower() != ".plecs":
        raise CircuitError("输出文件必须是 .plecs：%s" % target)

    document = PlecsDocument.load(source)
    target.parent.mkdir(parents=True, exist_ok=True)

    if target.resolve() == document.path.resolve():
        raise CircuitError("拒绝覆盖模板模型本身：%s" % target)

    created = not target.exists()

    if not created and not overwrite:
        raise CircuitError("输出文件已存在：%s（需显式 overwrite=True）" % target)

    original_bytes = document.path.read_bytes()
    resolved_name = model_name or target.stem
    plan = plan_circuit(source, parts, links, wire_type=wire_type,
                        template_models=template_models,
                        template_roots=template_roots,
                        blank_canvas=blank_canvas,
                        model_name=resolved_name, auto_layout=auto_layout)
    blocks: list = []

    for spec in plan.parts:
        template = plan.library.require(spec.component_type)

        try:
            blocks.append(_render_part(template, spec.to_placed_part()))

        except TopologyError as exc:
            raise CircuitError("渲染元件 %s 失败：%s" % (spec.name, exc)) from exc

    fit_view = blank_canvas or not document.components
    requests = plan.requests()
    wires: list = []

    # 元件先进临时目录，连线模块再写到目标路径：这样既不覆盖模板模型，
    # 也不留中间产物（连线模块拒绝写回自己的输入文件）。
    with tempfile.TemporaryDirectory(prefix="plecs_circuit_") as tmp:
        staged = Path(tmp) / ("%s_staged.plecs" % target.stem)

        try:
            _stage(document, staged, blocks, resolved_name,
                   blank_canvas=blank_canvas)

        except TopologyError as exc:
            raise CircuitError("写入临时模型失败：%s" % exc) from exc

        if requests:

            try:
                wires = connect_components_batch(
                    staged, requests, output_path=target,
                    model_name=resolved_name, overwrite=overwrite,
                    wire_type=wire_type, strict_terminals=False,
                    # 空白画布没有任何连线：到模板模型 / 扫描过的真实模型里借样板
                    wire_fallback_models=[document.path,
                                          *plan.library.scanned])

            except (PlacementError, WireError) as exc:
                raise CircuitError("写入连线失败：%s" % exc) from exc

        else:
            # 只放元件、不接任何端子：直接把临时模型拷成输出文件
            try:
                shutil.copyfile(staged, target)

            except OSError as exc:
                raise CircuitError("写入 %s 失败：%s" % (target, exc)) from exc

    # 根 Name 的写法跟随模板模型（base64 / 纯文本），放置与连线模块只会写 base64
    _ensure_plain_name(document.lines, target, resolved_name)

    # 顶层 Output 元件必须配套根级 `Terminal { Type Output }` 声明，
    # 否则 plecs.simulate 会「成功」但返回空波形
    declared_ports = _declare_output_terminals(target)
    framed = _frame_canvas(target, plan.positions(), fit_content=fit_view)

    checks = _verify_circuit(document, target, plan,
                             original_bytes=original_bytes,
                             blank_canvas=blank_canvas)
    notes = list(plan.notes)

    if declared_ports:
        notes.append("根级声明 Output 端口 %s" % "、".join(declared_ports))

    if framed and not fit_view:
        notes.append("画布范围已扩到新电路（新电路在 y≈%d 起，打开后向下滚动"
                     "或 View > Zoom to Fit 即可见；PLECS 的打开视图固定在画布"
                     "左上角，文件里改不了）"
                     % min(y for _, y in plan.positions()))

    if fit_view and not blank_canvas:
        notes.append("画布原本没有元件，视口已对齐到新电路（打开即可见）")

    build = CircuitBuild(output_path=target, model_name=resolved_name,
                         plan=plan, components=blocks, wires=wires,
                         checks=checks, notes=notes)

    if verify and not build.ok():
        if created and target.exists():
            target.unlink()               # 自证不符：不留半成品

        raise CircuitError("写入后自证不符%s：\n%s"
                           % ("，已删除输出文件" if created else
                              "（输出文件已保留，请人工核对）",
                              build.describe_checks()))

    return build
