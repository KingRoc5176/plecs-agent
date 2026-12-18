"""PLECS 原理图静态检查（V7.8）：只读 `.plecs`，不打开 PLECS、不截图。

为什么需要它
------------
本会话实测（PLECS 4.7.5，`_ctrl_only.plecs` → Ctrl+S → 回读）：
一条 `Connection` 如果没有 `Points`，PLECS 会按自己的算法补路径；补不出来时
（**分叉**最容易触发）就画出贯穿整幅原理图的退化线段（俗称“幽灵线”），
并且在 `Ctrl+S` 保存时把退化结果写成 `Points [565, 0; 0, 0]` 这种荒诞折点。
这类问题在截图上看是“图坏了”，在文件里却是**可判定的几何异常**——
所以完全可以在不打开 GUI 的前提下查出来。

规则（全部只依赖 `.plecs` 文本，不需要 PLECS 在运行）
----------------------------------------------------
R1 fanout-without-trunk  分叉连线没有主干折点（Points）            error
R2 point-out-of-envelope 折点远在两端元件的包络之外（退化折点）     warning
R3 terminal-multiuse     同一端子被多条连线引用                     error
R4 dst-and-branch        同一连线既有 DstComponent 又有 Branch      error
R5 diagonal-segment      折线出现斜线段（非正交走线）               error
R6 duplicate-point       相邻折点重合（真正的冗余点）               info
R7 component-overlap     两个元件中心几乎重合                       warning
R8 box-overlap           两个元件的图标外框相交（看得见的重叠）      warning / info

R9 input-bend-clearance  不同信号的相邻输入折线同轴且过近             warning

R1 的口径是**实测校准**过的，不是猜的：
  - 手工模型 `双向DCDC.plecs` 里有 15 条「单目标、无折点」的连线，渲染完全正常；
    PLECS 对这类连线自己算一条干净的单折路径（保存时才按需补 Points）。所以
    「没有折点」本身**不是**问题，不能一刀切成告警。
  - 但**分叉**（`Branch`）而主干没有 `Points` 时，PLECS 算不出主干，会把退化结果
    写进文件：实测 `Points [565, 0; 0, 0]` + `Branch{Points [0, 120]}`，
    于是画出「通向画布原点」的贯穿线（幽灵线）。这是本会话反复踩到的那个坑。
  - 反例（2026-11-09 校准）：用户手工保存后的
    《单相全桥整流_layout.plecs》里，分叉连线**根本没有顶层 Points**，
    完整折点写在每个 `Branch{ Points [...] }` 里，渲染完全正常。所以 R1 只对
    「没有顶层 Points **且**有分支拿不出自己的折点」报警——恰好就是产生幽灵线
    的那个状态；分支各自带折点属于 PLECS 自己写出的合法形态，放行。

R3 / R4 是 PLECS **载入阶段**的硬错误（实测报
`Cannot create connection to terminal N of <元件>`，整条连线建不起来）；
R1 / R2 是“电气没错、画面坏掉”；R5 / R6 / R7 / R8 是排版质量问题。

R7 与 R8 的分工（V7.10）
------------------------
R7 只看 `Position` 中心距，与元件多大无关：零假设、零误报，但会漏掉
「中心离得远、图标却互相压住」的情况（大框如 `Subsystem` 120×120）。
R8 用 `symbol_size.box_rect` 算外框，能抓这类重叠。尺寸来源分三级
（见 `symbol_size.frame_for`）：**SVG 实测 > 库 Frame > `DEFAULT_FRAME`**。
V7.11 起 26 个常用 Type（电阻/电容/电感/MOSFET/接地/电源/表头/示波器/求和/
增益/Goto/From 等）都有 SVG 实测尺寸，所以 R8 通常能给出确诊结论。故 R8 分两级：

  * 双方都有实测或库尺寸 → `warning`，确诊的重叠；
  * 至少一方走估算       → `info`，只能算疑似（换个兜底尺寸就可能消失）。

这是刻意不做「宁可错杀」：本项目正是因为把估算当结论，白耗半小时核实过一个
不存在的问题。疑似项会汇总进 `report.notes`，不逐条刷屏。

坐标口径
--------
`.plecs` **不保存端子本体坐标**，只保存连线折点。因此 R2 用「两端元件的
`Position` 外接矩形 + `outbound_limit` 容差」当包络：折点合法绕线通常不会
跑出这个范围，而退化折点（如 `[565, 0; 0, 0]`）会远远超出。这个容差是
**可调参数**，不是硬编码的真理；默认 100 个单位。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .component_placer import (COMPONENT_INDENT, BlockItem, FieldItem,
                               PlecsDocument, PlacementError, _parse_items)
from .symbol_size import (DEFAULT_FRAME, box_gap, box_rect, effective_frames,
                          oriented_size)

__all__ = [
    "Rule", "LintFinding", "LintReport", "LintError",
    "RULES", "RULES_BY_CODE", "SEVERITIES",
    "lint_model", "lint_document", "describe_rules",
    "DEFAULT_OUTBOUND_LIMIT", "DEFAULT_OVERLAP_GAP",
]

SEVERITIES = ("error", "warning", "info")
_SEVERITY_RANK = {"error": 3, "warning": 2, "info": 1}

# 折点包络容差（模型坐标网格实测为 5，这里按“几十个单位”的绕线余量给）
DEFAULT_OUTBOUND_LIMIT = 100
# 两个元件中心距离小于该值时提示“几乎重合”
DEFAULT_OVERLAP_GAP = 20
# 相邻折点视为同一点的容差
POINT_TOLERANCE = 1


class LintError(RuntimeError):
    """检查过程本身失败（文件读不了、模型结构异常）。"""


@dataclass(frozen=True)
class Rule:
    """一条检查规则的元信息。"""

    code: str
    name: str
    severity: str
    summary: str

    def describe(self) -> str:
        return "%s %s [%s] %s" % (self.code, self.name, self.severity,
                                  self.summary)


RULES = (
    Rule("R1", "fanout-without-trunk", "error",
         "分叉连线没有主干 Points，PLECS 会写出退化折点并画出贯穿全图的线（实测）"),
    Rule("R2", "point-out-of-envelope", "warning",
         "折点远在两端元件包络之外，通常是自动布线退化后落进文件里的坏点"),
    Rule("R3", "terminal-multiuse", "error",
         "同一端子被多条连线引用，PLECS 载入报 Cannot create connection"),
    Rule("R4", "dst-and-branch", "error",
         "同一条连线既有 DstComponent 又有 Branch，PLECS 载入报错"),
    Rule("R5", "diagonal-segment", "error",
         "折线出现斜线段（两折点 x 与 y 都不相同），走线必须正交"),
    Rule("R6", "duplicate-point", "info",
         "相邻折点重合，属于真正的冗余点"),
    Rule("R7", "component-overlap", "warning",
         "两个元件中心几乎重合，画面会叠在一起"),
    Rule("R8", "box-overlap", "warning",
         "两个元件的图标外框相交；无库 Frame 的元件只能估算判定（降级为 info）"),
    Rule("R9", "input-bend-clearance", "warning",
         "同一元件不同信号的末段折线共线且间距不超过一格，检查输入端走线"),
)

RULES_BY_CODE = {rule.code: rule for rule in RULES}


def describe_rules() -> str:
    """规则清单（供 CLI / MCP 工具展示）。"""

    return "\n".join("  " + rule.describe() for rule in RULES)


@dataclass
class LintFinding:
    """一条检查结果。"""

    code: str
    severity: str
    subject: str
    message: str
    line_range: list = field(default_factory=list)

    @property
    def rule(self) -> Rule | None:
        return RULES_BY_CODE.get(self.code)

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK.get(self.severity, 0)

    def describe(self) -> str:
        location = ""
        if self.line_range:
            location = "（第 %d-%d 行）" % (self.line_range[0], self.line_range[1])
        return "[%s/%s] %s：%s%s" % (self.code, self.severity, self.subject,
                                     self.message, location)

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.rule.name if self.rule else "",
            "severity": self.severity,
            "subject": self.subject,
            "message": self.message,
            "line_range": list(self.line_range),
        }


@dataclass
class LintReport:
    """一次检查的汇总结果。"""

    path: Path
    findings: list = field(default_factory=list)
    outbound_limit: int = DEFAULT_OUTBOUND_LIMIT
    overlap_gap: int = DEFAULT_OVERLAP_GAP
    component_count: int = 0
    connection_count: int = 0
    notes: list = field(default_factory=list)

    @property
    def counts(self) -> dict:
        counts = {severity: 0 for severity in SEVERITIES}
        for finding in self.findings:
            counts[finding.severity] = counts.get(finding.severity, 0) + 1
        return counts

    @property
    def ok(self) -> bool:
        """没有 error 级问题即视为通过（warning / info 只提示）。"""

        return self.counts.get("error", 0) == 0

    def by_code(self) -> dict:
        result = {}
        for finding in self.findings:
            result.setdefault(finding.code, []).append(finding)
        return result

    def sorted_findings(self) -> list:
        return sorted(self.findings,
                      key=lambda item: (-item.rank,
                                        item.line_range[0] if item.line_range else 0,
                                        item.code))

    def describe(self) -> str:
        counts = self.counts
        head = "检查文件：%s" % self.path
        plain = ("元件 %d 个 / 连线 %d 条 / 问题 %d 条"
                 "（error %d，warning %d，info %d）") % (
            self.component_count, self.connection_count, len(self.findings),
            counts.get("error", 0), counts.get("warning", 0),
            counts.get("info", 0))

        if not self.findings:
            body = "问题清单：无。"
        else:
            lines = [finding.describe() for finding in self.sorted_findings()]
            body = "问题清单：\n" + "\n".join("  " + line for line in lines)

        verdict = ("结论：有 error 级问题，建议先修再载入 PLECS。" if not self.ok
                   else "结论：没有 error 级问题。")
        extra = ("\n说明：\n" + "\n".join("  - " + note for note in self.notes)
                 if self.notes else "")

        return "\n".join([head, plain, body, verdict]) + extra

    def as_dict(self) -> dict:
        return {
            "path": str(self.path),
            "ok": self.ok,
            "counts": self.counts,
            "component_count": self.component_count,
            "connection_count": self.connection_count,
            "outbound_limit": self.outbound_limit,
            "overlap_gap": self.overlap_gap,
            "findings": [item.as_dict() for item in self.sorted_findings()],
            "notes": list(self.notes),
        }


# ---------------------------------------------------------------------------
# 检查实现
# ---------------------------------------------------------------------------

def _component_positions(document) -> dict:
    """元件名 → 文件里写的 `Position`（`.plecs` 不存端子坐标，这里只做包络）。"""

    positions = {}

    for block in document.components:
        try:
            positions[block.name] = (int(block.position[0]),
                                     int(block.position[1]))
        except (TypeError, ValueError, IndexError):
            continue

    return positions


def _connection_items(document, line_range) -> list:
    """重新解析某条连线块内部的直接子项（查 DstComponent 与 Branch 是否混写）。"""

    try:
        return _parse_items(document.lines, line_range[0], line_range[1])
    except PlacementError:
        return []


def _top_level_connections(document) -> tuple:
    """只取**顶层作用域**的连线。

    `PlecsDocument.connections` 会把子系统的连线也平铺进来（它只按文本扫描
    `Connection {`，不看作用域）。不同作用域里的同名元件互相独立，混在一起查
    就会凭空冒出「端子被引用两次」这种假问题，所以这里按缩进过滤：
    顶层连线与顶层元件处在同一个缩进（`COMPONENT_INDENT`）。
    """

    selected = []
    skipped = 0

    for connection in document.connections:
        index = connection["line_range"][0] - 1
        line = document.lines[index] if 0 <= index < len(document.lines) else ""
        indent = len(line) - len(line.lstrip(" "))

        if indent == COMPONENT_INDENT:
            selected.append(connection)
        else:
            skipped += 1

    return selected, skipped


def _label(component, terminal) -> str:
    return "%s:%s" % (component, "?" if terminal is None else terminal)


def _check_geometry(findings, connection, positions, rules, outbound_limit
                    ) -> None:
    """R2 / R5 / R6：逐条目标检查折点几何。"""

    src = connection["src"]
    src_terminal = connection["src_terminal"]
    line_range = connection["line_range"]

    for link in connection["links"]:
        subject = "%s → %s" % (_label(src, src_terminal),
                               _label(link["to"], link["to_terminal"]))
        points = list(link["points"])

        if not points:
            continue

        if "R2" in rules:
            start = positions.get(src)
            stop = positions.get(link["to"])

            if start and stop:
                low_x = min(start[0], stop[0]) - outbound_limit
                high_x = max(start[0], stop[0]) + outbound_limit
                low_y = min(start[1], stop[1]) - outbound_limit
                high_y = max(start[1], stop[1]) + outbound_limit
                outside = [point for point in points
                           if not (low_x <= point[0] <= high_x
                                   and low_y <= point[1] <= high_y)]

                if outside:
                    findings.append(LintFinding(
                        "R2", "warning", subject,
                        "折点 %s 超出两端元件包络 x∈[%d, %d] y∈[%d, %d]"
                        % ("、".join(str(tuple(point)) for point in outside),
                           low_x, high_x, low_y, high_y), line_range))

        if "R5" in rules:
            for index in range(len(points) - 1):
                first, second = points[index], points[index + 1]

                if first[0] != second[0] and first[1] != second[1]:
                    findings.append(LintFinding(
                        "R5", "error", subject,
                        "第 %d→%d 段是斜线：%r → %r"
                        % (index + 1, index + 2, tuple(first), tuple(second)),
                        line_range))
                    break

        if "R6" in rules:
            for index in range(len(points) - 1):
                first, second = points[index], points[index + 1]

                if (abs(first[0] - second[0]) <= POINT_TOLERANCE
                        and abs(first[1] - second[1]) <= POINT_TOLERANCE):
                    findings.append(LintFinding(
                        "R6", "info", subject,
                        "第 %d 与第 %d 个折点重合：%r"
                        % (index + 1, index + 2, tuple(first)), line_range))
                    break


def _check_fanout_trunk(findings, document, connection, rules) -> None:
    """R1：分叉（Branch）却没有任何主干折点。

    实测（PLECS 4.7.5）：这种连线会被写成
    `Points [565, 0; 0, 0]` + `Branch{Points [0, 120]}`，
    于是图上出现通向画布原点的贯穿线（幽灵线）。单目标的「无折点」连线不受
    这条规则约束——那种情况 PLECS 能自己算出一条干净的单折路径。
    """

    if "R1" not in rules:
        return

    items = _connection_items(document, connection["line_range"])
    has_branch = any(isinstance(item, BlockItem) and item.key == "Branch"
                     for item in items)

    if not has_branch:
        return

    trunk = next((item.value for item in items
                  if isinstance(item, FieldItem) and item.key == "Points"), "")

    if trunk.strip():
        return

    # 分支各自带折点 → 这是 PLECS 自己写出来的合法形态（用户保存版就是这样），
    # 它能算出干净的路径，不会画幽灵线，放行。折点本身是否退化（像 [0, 120]
    # 这种跑到画布原点附近的）由 R2 的包络判据负责，两条规则分工不重叠。
    links = connection.get("links") or []

    if links and all(link.get("points") for link in links):
        return

    findings.append(LintFinding(
        "R1", "error",
        _label(connection["src"], connection["src_terminal"]),
        "%d 个 Branch 但没有主干 Points；PLECS 会写出退化折点并画出贯穿全图的线"
        % sum(1 for item in items
              if isinstance(item, BlockItem) and item.key == "Branch"),
        connection["line_range"]))


def _check_mixed_target(findings, document, connection, rules) -> None:
    """R4：同一条连线既有 DstComponent 又有 Branch（PLECS 载入报错）。"""

    if "R4" not in rules:
        return

    items = _connection_items(document, connection["line_range"])
    has_dst = any(isinstance(item, FieldItem) and item.key == "DstComponent"
                  for item in items)
    has_branch = any(isinstance(item, BlockItem) and item.key == "Branch"
                     for item in items)

    if has_dst and has_branch:
        findings.append(LintFinding(
            "R4", "error", _label(connection["src"], connection["src_terminal"]),
            "同时写了 DstComponent 与 Branch；PLECS 载入报 "
            "Cannot create connection to terminal ...",
            connection["line_range"]))


def _check_terminal_multiuse(findings, connections, rules) -> None:
    """R3：同一端子被多条连线引用（同一条 Connection 内部不算重复）。"""

    if "R3" not in rules:
        return

    references: dict = {}

    for index, connection in enumerate(connections):
        terminals = [_label(connection["src"], connection["src_terminal"])]
        terminals.extend(_label(link["to"], link["to_terminal"])
                         for link in connection["links"])

        for terminal in terminals:
            references.setdefault(terminal, []).append(
                (index, connection["line_range"]))

    for terminal, uses in sorted(references.items()):
        if len(uses) < 2:
            continue

        findings.append(LintFinding(
            "R3", "error", terminal,
            "被 %d 条连线引用（第 %s 行）；手绘/库模型里从未出现这种写法"
            "（172 个扁平模型 0 例），而 PLECS 对重复端子报 "
            "Cannot create connection ...，应改成一个根端子 + Branch"
            % (len(uses), "、".join(str(item[1][0]) for item in uses)),
            uses[0][1]))


def _check_input_bends(findings, connections, rules) -> None:
    """R9：检查不同信号在同一元件输入端前的最后一段显式折线。

    只检查文件提供的折点，不推断端子位置。同一信号的分支允许共用主干。
    典型问题是两个输入共用一个折弯列，间隔仅一格，紧贴输入箭头。
    """
    if "R9" not in rules:
        return

    lanes = {}
    for conn in connections:
        if conn.get("type") != "Signal":
            continue
        source = (conn["src"], conn["src_terminal"])
        for link in conn["links"]:
            points = link["points"]
            if len(points) < 2 or not link["to"]:
                continue
            a, b = points[-2:]
            if a[0] == b[0] and a[1] != b[1]:
                axis = 0
            elif a[1] == b[1] and a[0] != b[0]:
                axis = 1
            else:
                continue
            key = (link["to"], axis, a[axis])
            lo, hi = sorted((a[1 - axis], b[1 - axis]))
            terminal = link["to_terminal"]
            lane = lanes.setdefault(key, [])
            for other, port, start, end in lane:
                if other == source or port == terminal:
                    continue
                gap = max(lo, start) - min(hi, end)
                if gap > 5:  # PLECS 4.7 的一格
                    continue
                detail = ("重叠或相接" if gap <= 0 else "只相隔 %d 个坐标单位" % gap)
                findings.append(LintFinding(
                    "R9", "warning", "%s 端口 %s / %s" % (link["to"], port, terminal),
                    "%s 与 %s 的末段折线在 %s=%s 上%s，建议一路对齐输入端直连，另一路错开拐点"
                    % (_label(*other), _label(*source), "xy"[axis], a[axis], detail),
                    conn["line_range"]))
            lane.append((source, terminal, lo, hi))



def _check_overlap(findings, positions, rules, overlap_gap) -> None:
    """R7：两个元件中心几乎重合。"""

    if "R7" not in rules or overlap_gap <= 0:
        return

    names = sorted(positions)

    for index, first in enumerate(names):
        for second in names[index + 1:]:
            (x1, y1), (x2, y2) = positions[first], positions[second]

            if abs(x1 - x2) <= overlap_gap and abs(y1 - y2) <= overlap_gap:
                findings.append(LintFinding(
                    "R7", "warning", "%s / %s" % (first, second),
                    "中心距离过近：%r 与 %r（阈值 %d）"
                    % ((x1, y1), (x2, y2), overlap_gap)))


def _check_box_overlap(findings, document, positions, rules, notes) -> None:
    """R8：两个元件的图标外框相交（R7 只看中心距，抓不到「中心远、框压住」）。"""

    if "R8" not in rules:
        return

    frames = effective_frames()

    boxes = {}
    estimated = {}

    for block in document.components:
        position = positions.get(block.name)

        if position is None:
            continue

        boxes[block.name] = box_rect(position, block.component_type,
                                     block.direction, frames)

        _, used_default = oriented_size(block.component_type, block.direction,
                                        frames)

        if used_default:
            estimated[block.name] = block.component_type

    names = sorted(boxes)
    guessed = []

    for index, first in enumerate(names):
        for second in names[index + 1:]:
            gap = box_gap(boxes[first], boxes[second])

            if gap >= 0:
                continue

            if first not in estimated and second not in estimated:
                findings.append(LintFinding(
                    "R8", "warning", "%s / %s" % (first, second),
                    "图标外框相交 %.1f 个单位，双方尺寸都有实测/库证据，"
                    "这是确诊重叠。" % (-gap,)))
                continue

            guessed.append((gap, first, second))

    if guessed:
        guessed.sort()
        worst = guessed[0]

        findings.append(LintFinding(
            "R8", "info", "%d 对疑似" % len(guessed),
            "按 DEFAULT_FRAME=%.0f×%.0f 估算，有 %d 对图标外框相交，"
            "最严重 %.1f（%s / %s）。这些元件的 Type 尚未纳入 SVG 实测表，"
            "换个兜底尺寸就可能全部消失，只能算疑似。"
            % (DEFAULT_FRAME[0], DEFAULT_FRAME[1], len(guessed),
               -worst[0], worst[1], worst[2])))

        notes.append(
            "R8 的疑似项已合并成 1 条；想看不同兜底尺寸下的敏感度，"
            "用 python results/gui/draw_layout.py <模型> --check-overlap。")


def lint_document(document, *, outbound_limit: int = DEFAULT_OUTBOUND_LIMIT,
                  overlap_gap: int = DEFAULT_OVERLAP_GAP,
                  rules=None) -> LintReport:
    """检查一个已解析的模型（纯内存，不读写任何文件）。"""

    if outbound_limit < 0:
        raise LintError("outbound_limit 不能为负：%r" % (outbound_limit,))

    if overlap_gap < 0:
        raise LintError("overlap_gap 不能为负：%r" % (overlap_gap,))

    selected = set(rules or [rule.code for rule in RULES])
    unknown = sorted(selected - set(RULES_BY_CODE))

    if unknown:
        raise LintError("未知规则：%s（可选：%s）"
                        % ("、".join(unknown), "、".join(sorted(RULES_BY_CODE))))

    report = LintReport(path=Path(document.path),
                        outbound_limit=outbound_limit,
                        overlap_gap=overlap_gap,
                        component_count=len(document.components))
    positions = _component_positions(document)
    connections, skipped = _top_level_connections(document)
    report.connection_count = len(connections)

    if skipped:
        report.notes.append(
            "%d 条连线位于子系统内部，作用域不同，本次未纳入检查"
            "（PlecsDocument 会把各作用域的连线平铺，混查会造假问题）。" % skipped)

    for connection in connections:
        _check_geometry(report.findings, connection, positions, selected,
                        outbound_limit)
        _check_fanout_trunk(report.findings, document, connection, selected)
        _check_mixed_target(report.findings, document, connection, selected)

    _check_terminal_multiuse(report.findings, connections, selected)
    _check_input_bends(report.findings, connections, selected)
    _check_overlap(report.findings, positions, selected, overlap_gap)
    _check_box_overlap(report.findings, document, positions, selected,
                       report.notes)

    if not report.findings:
        report.notes.append(
            "未发现问题。注意 R1 只查「分叉没有主干折点」；"
            "单目标连线没有折点是 PLECS 的正常写法，不算问题。")

    return report


def lint_model(model_path, **kwargs) -> LintReport:
    """按路径检查一个 `.plecs` 文件（只读，不打开 PLECS）。"""

    path = Path(model_path)

    if not path.exists():
        raise LintError("模型文件不存在：%s" % path)

    if path.suffix.lower() != ".plecs":
        raise LintError("只接受 .plecs 文件：%s" % path)

    try:
        document = PlecsDocument.load(path)
    except PlacementError as error:
        raise LintError("解析失败：%s" % error) from error

    return lint_document(document, **kwargs)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m agent.plecs.lint",
        description="只读检查 .plecs 原理图的连线几何（不打开 PLECS）")
    parser.add_argument("--model", default="", help="要检查的 .plecs 路径")
    parser.add_argument("--outbound-limit", type=int,
                        default=DEFAULT_OUTBOUND_LIMIT,
                        help="折点包络容差（默认 %d）" % DEFAULT_OUTBOUND_LIMIT)
    parser.add_argument("--overlap-gap", type=int, default=DEFAULT_OVERLAP_GAP,
                        help="元件中心最小间距（默认 %d）" % DEFAULT_OVERLAP_GAP)
    parser.add_argument("--rules", default="",
                        help="只跑指定规则，如 R1,R3（缺省全跑）")
    parser.add_argument("--rules-list", action="store_true",
                        help="只打印规则清单")
    parser.add_argument("--json", action="store_true", help="输出 JSON")

    args = parser.parse_args(argv)

    if args.rules_list:
        sys.stdout.write("检查规则：\n%s\n" % describe_rules())
        return 0

    if not args.model:
        parser.error("需要 --model（或改用 --rules-list 只看规则清单）")

    selected = [item.strip().upper() for item in args.rules.split(",")
                if item.strip()] or None

    try:
        report = lint_model(args.model, outbound_limit=args.outbound_limit,
                            overlap_gap=args.overlap_gap, rules=selected)
    except LintError as error:
        sys.stderr.write("检查失败：%s\n" % error)
        return 2

    if args.json:
        sys.stdout.write(json.dumps(report.as_dict(), ensure_ascii=False,
                                    indent=2) + "\n")
    else:
        sys.stdout.write(report.describe() + "\n")

    return 0 if report.ok else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
