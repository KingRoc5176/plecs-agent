"""PLECS 原理图排版风格（V7.9）：把「人是怎么摆元件的」写成可检查的数。

为什么有这个模块
----------------
2026-11-09 我把《单相全桥整流_layout.plecs》做到 lint error = 0、仿真通过，
用户接手后又手工排了一遍。逐坐标对比后，**电气一模一样**（仿真逐位相同），
但可读性差一个量级——差别集中在下面几条，全部是可量化的：

    项目            我的版本        用户版本          结论
    内容宽高比       1.17           1.65            接近 16:9 才能一屏看全
    控制区首排 y     880            625             别排在功率区正下方，要塞进空白凹槽
    控制区主排距     300            180             排距 ≈ 元件高的 3 倍，不要再大
    参考链三级阶梯   占 100 高        折叠进 55 空隙    次要信号链压缩进主排之间的缝
    左侧源元件列     x=180/340 混     x=190~200 单列   所有 From/Constant 对齐一列
    Vref 进 Σ 的方向  从上方竖落       与 F_vdc 同列横入   能横就不竖
    分叉下折距离     60             60              这条我做对了，用户原样保留
    抽头堆叠间距     30~50          25~50           这条我也做对了

本模块做两件事：
  1. `style_guide()` 把这些条写成文字清单，供下一次生成前读；
  2. `check_style(model_path)` 从 `.plecs` 文本把这几条**量出来**，生成完就能跑，
     不用截图、不用人眼——与 `lint.py` 互补：lint 查「会不会坏」，
     style 查「好不好看」。

口径诚实说明
------------
只有 S1（宽高比）与 S2（主排距）是本次对比里**真的能区分两版**的判据；
S3~S6 是顺带量出来的，判成 info，仅供参考，不要当硬指标。阈值都由这一个模型
（1520×920 单位画布、60 元件、39 条连线）标定，换规模要重标。
"""


from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .component_placer import PlecsDocument

__all__ = [
    "STYLE",
    "StyleHint",
    "StyleReport",
    "check_style",
    "style_guide",
    "snap",
]

# ── 标定值（单位：.plecs 坐标，1 单位 ≈ 屏幕上 1 像素 @100%）────────────
STYLE = {
    "aspect_min": 1.4,        # 内容外接框 宽/高 下限：低于它就要缩小才能看全
    "row_pitch_max": 260,     # 相邻「多元件排」的 y 间距上限（用户版实测 180）
    "empty_band_max": 240,    # 整宽空白带高度上限（再大就是"排漏了"）
    "tap_pitch": (25, 80),    # 同一测量元件上 Out/Scope/Goto 相邻两个的间距区间
                              # （用户版实测：左组 30/40，右组 50/70）
    "fanout_drop": (40, 80),  # 分叉支路相对主干的竖直落差区间（用户版 50~60）
    "grid": 5,                # 人工拖拽的正常粒度：坐标基本都是 5 的倍数
    "row_tolerance": 20,      # y 相差多少以内算同一排
    "multi_row_min": 2,       # 至少这么多个元件才算「一排」（单块不算排距）
}

MEASUREMENT_TYPES = {"Voltmeter", "Ammeter", "Wattmeter", "PowerMeter"}
TAP_TYPES = {"Output", "Scope", "Goto"}

LEVELS = ("warning", "info")


@dataclass(frozen=True)
class StyleHint:
    """一条排版建议（不是错误；error 交给 lint.py）。"""

    code: str
    level: str
    message: str
    names: tuple[str, ...] = ()

    def describe(self) -> str:

        body = self.message

        if self.names:
            body += "（涉及：%s）" % ", ".join(self.names)

        return "[%s] %s %s" % (self.level, self.code, body)


@dataclass
class StyleReport:
    path: Path
    component_count: int
    connection_count: int
    bbox: tuple = (0, 0, 0, 0)
    hints: list = field(default_factory=list)

    @property
    def aspect(self) -> float:

        width = self.bbox[2] - self.bbox[0]
        height = self.bbox[3] - self.bbox[1]

        return round(width / height, 2) if height else 0.0

    @property
    def ok(self) -> bool:

        return not any(hint.level == "warning" for hint in self.hints)

    @property
    def counts(self) -> dict:

        return {level: sum(1 for hint in self.hints if hint.level == level)
                for level in LEVELS}

    def describe(self) -> str:

        x0, y0, x1, y1 = self.bbox
        counts = self.counts
        lines = [
            "排版检查：%s" % Path(self.path).name,
            "元件 %d 个 / 连线 %d 条 / 内容外接框 %d×%d（宽高比 %.2f，目标 ≥ %.1f）"
            % (self.component_count, self.connection_count,
               x1 - x0, y1 - y0, self.aspect, STYLE["aspect_min"]),
            "提示 %d 条（warning %d，info %d）"
            % (len(self.hints), counts["warning"], counts["info"]),
        ]

        if not self.hints:
            lines.append("  ✓ 全部符合")
        else:
            lines.extend("  " + hint.describe() for hint in self.hints)

        return "\n".join(lines)

    def as_dict(self) -> dict:

        return {
            "path": str(self.path),
            "ok": self.ok,
            "component_count": self.component_count,
            "connection_count": self.connection_count,
            "bbox": list(self.bbox),
            "aspect": self.aspect,
            "counts": self.counts,
            "hints": [{"code": hint.code, "level": hint.level,
                       "message": hint.message, "names": list(hint.names)}
                      for hint in self.hints],
        }


def snap(value: float) -> int:
    """把坐标对齐到 STYLE["grid"] 的倍数（人工拖拽的正常粒度）。"""

    step = STYLE["grid"]

    return int(round(value / step) * step)



# ── 各条判据 ─────────────────────────────────────────────────────────

def _bbox(components) -> tuple:

    xs = [component.position[0] for component in components]
    ys = [component.position[1] for component in components]

    if not xs:
        return (0, 0, 0, 0)

    return (min(xs), min(ys), max(xs), max(ys))


def _check_aspect(report: StyleReport) -> None:

    limit = STYLE["aspect_min"]

    if report.aspect and report.aspect < limit:
        report.hints.append(StyleHint(
            "S1-canvas-aspect", "warning",
            "内容宽高比 %.2f < %.1f：屏幕上一屏放不下，读图要缩放。"
            "通常是把控制区整体排在功率区正下方造成的——"
            "功率区下方的左右两侧往往是空白，控制链应该折进那块凹槽"
            % (report.aspect, limit)))


def _row_centers(components) -> list:

    tolerance = STYLE["row_tolerance"]
    rows: list = []

    for component in sorted(components, key=lambda item: item.position[1]):
        y = component.position[1]

        if rows and abs(y - rows[-1][0]) <= tolerance:
            rows[-1][1].append(component.name)
        else:
            rows.append([y, [component.name]])

    return rows


def _check_row_pitch(report: StyleReport, components) -> None:

    limit = STYLE["row_pitch_max"]
    rows = [row for row in _row_centers(components)
            if len(row[1]) >= STYLE["multi_row_min"]]

    for previous, current in zip(rows, rows[1:]):
        pitch = current[0] - previous[0]

        if pitch > limit:
            report.hints.append(StyleHint(
                "S2-row-pitch", "warning",
                "y=%d 与 y=%d 两排元件相距 %d（上限 %d）：中间这条空白带把图拉长了。"
                "两排之间如果只夹着一条次级信号链（如 i*=Im*·v_ac），"
                "就把它折进这段缝隙，并把下面那排上移"
                % (previous[0], current[0], pitch, limit),
                tuple(previous[1][:3] + current[1][:3])))


def _check_empty_band(report: StyleReport, components) -> None:

    limit = STYLE["empty_band_max"]
    half = STYLE["row_tolerance"]
    spans = sorted((component.position[1] - half, component.position[1] + half)
                   for component in components)
    merged: list = []

    for start, stop in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], stop)
        else:
            merged.append([start, stop])

    for previous, current in zip(merged, merged[1:]):
        gap = current[0] - previous[1]

        if gap > limit:
            report.hints.append(StyleHint(
                "S3-empty-band", "info",
                "y=%d~%d 有 %d 高的整宽空白带（上限 %d），这段画布没利用上"
                % (previous[1], current[0], gap, limit)))


def _shared_targets(document) -> set:
    """被多条连线共用的目标元件（例如一个 Scope 同时收三路信号）。

    这类块天然要放在“离每个源都远”的位置，不能按“抽头堆叠”去要求它靠近。
    """

    counts: dict = {}

    for connection in document.connections:
        for link in connection.get("links") or []:
            name = link.get("to") or ""
            counts[name] = counts.get(name, 0) + 1

    return {name for name, count in counts.items() if count > 1}


def _check_taps(report: StyleReport, document) -> None:

    low, high = STYLE["tap_pitch"]
    shared = _shared_targets(document)

    for connection in document.connections:
        source = document.by_name.get(connection.get("src") or "")

        if source is None or source.component_type not in MEASUREMENT_TYPES:
            continue

        taps = []

        for link in connection.get("links") or []:
            target = document.by_name.get(link.get("to") or "")

            if (target is not None and target.component_type in TAP_TYPES
                    and target.name not in shared):
                taps.append((target.position[1], target.name))

        if len(taps) < 2:
            continue

        taps.sort()
        gaps = [(taps[index + 1][0] - taps[index][0],
                 "%s→%s" % (taps[index][1], taps[index + 1][1]))
                for index in range(len(taps) - 1)]
        odd = [pair for gap, pair in gaps if not low <= gap <= high]

        if odd:
            report.hints.append(StyleHint(
                "S4-tap-stack", "info",
                "%s 上挂的 Out/Scope/Goto 竖向间距为 %s，建议 %d~%d："
                "抽头紧凑堆叠，读图时能一眼看完整个测量组"
                % (source.name, ", ".join("%s=%d" % (pair, gap)
                                          for gap, pair in gaps), low, high),
                tuple(odd)))


def _common_prefix(point_lists: list) -> list:

    prefix: list = []

    for index in range(min(len(points) for points in point_lists)):
        value = point_lists[0][index]

        if all(points[index] == value for points in point_lists[1:]):
            prefix.append(value)
        else:
            break

    return prefix


def _check_fanout_drop(report: StyleReport, document) -> None:

    low, high = STYLE["fanout_drop"]
    shared = _shared_targets(document)

    for connection in document.connections:
        links = [link for link in (connection.get("links") or [])
                 if (link.get("to") or "") not in shared]

        if len(links) < 2:
            continue

        point_lists = [list(link.get("points") or []) for link in links]

        if not all(point_lists):
            continue

        trunk = _common_prefix(point_lists)

        if not trunk:
            continue

        drops = [abs(points[-1][1] - trunk[-1][1])
                 for points in point_lists if len(points) > len(trunk)]

        if drops and max(drops) > high:
            report.hints.append(StyleHint(
                "S5-fanout-drop", "info",
                "%s:%s 的分叉竖直落差 %d 过大（建议 %d~%d）：落差大说明支路被挤到"
                "了很远的一行，考虑就近放"
                % (connection.get("src"), connection.get("src_terminal"),
                   max(drops), low, high)))


def _check_grid(report: StyleReport, components) -> None:

    step = STYLE["grid"]
    off_grid = [component.name for component in components
                if component.position[0] % step or component.position[1] % step]

    if off_grid:
        report.hints.append(StyleHint(
            "S6-grid", "info",
            "有元件坐标不是 %d 的倍数，人工微调/对齐时会打滑" % step,
            tuple(off_grid)))


# ── 对外入口 ─────────────────────────────────────────────────────────

def check_style(model_path, **overrides) -> StyleReport:
    """量一份 `.plecs` 的排版风格。只读，不需要 PLECS 在运行。

    overrides 可覆盖 `STYLE` 里的任一阈值（例如 `aspect_min=1.2`）。
    覆盖是「临时改写模块常量 + finally 还原」的做法（同 matplotlib.rcParams），
    因此不是线程安全的；本工具是命令行一次性调用，够用。
    """

    saved = dict(STYLE)

    try:
        STYLE.update({key: value for key, value in overrides.items()
                      if key in STYLE})
        document = PlecsDocument.load(model_path)
        components = document.components
        report = StyleReport(
            path=Path(model_path),
            component_count=len(components),
            connection_count=len(document.connections),
            bbox=_bbox(components),
        )
        _check_aspect(report)
        _check_row_pitch(report, components)
        _check_empty_band(report, components)
        _check_taps(report, document)
        _check_fanout_drop(report, document)
        _check_grid(report, components)

        return report

    finally:
        STYLE.clear()
        STYLE.update(saved)


def style_guide() -> str:
    """返回排版约定清单（下次生成前先读这个）。"""

    tap_low, tap_high = STYLE["tap_pitch"]
    drop_low, drop_high = STYLE["fanout_drop"]

    return "\n".join([
        "PLECS 原理图排版约定（2026-11-09 用户手工版实测，全部可量化）",
        "",
        "1. 先看整幅：内容外接框宽高比 ≥ %.1f。一屏看全比任何局部美观都重要。"
        % STYLE["aspect_min"],
        "2. 分区不要「上下两段」：功率区很宽、下方左右两侧是空的，控制链要折进",
        "   那块凹槽（本模型：功率区 y=140~740、x=100~1620；",
        "   控制区从 y=625 起、只占 x<890）。",
        "3. 主排距 ≤ %d（本模型 180：排 1 y=625、排 2 y=805）。" % STYLE["row_pitch_max"],
        "4. 一条次级信号链（i*=Im*·v_ac：Gain→Product）折进主排之间的 55 高空隙，",
        "   不要单独占三行阶梯。",
        "5. 左侧所有 From/Constant 对齐同一列（本模型 x=190~200）；例外是栅极",
        "   From（F_S1..F_S4），它们必须贴在 MOSFET 栅极左侧。",
        "6. 能用横线就不用竖线：Vref 与 F_vdc 同列上下排、都从左侧横进 Σ，",
        "   比「Vref 从上方竖落」少一个拐弯、少占 90 的竖向空间。",
        "7. 分叉必须给主干折点，支路从主干折点下折 %d~%d 再右行"
        "（不给主干折点 PLECS 会画幽灵线）。" % (drop_low, drop_high),
        "8. 测量元件右侧的 Out/Scope/Goto 竖向紧凑堆叠，间距 %d~%d；"
        % (tap_low, tap_high),
        "   最外侧的那个（Goto）再往右让 40~50，避免压在 Output 方块上。",
        "9. 对称优先：功率级关于交流中线上下镜像（本模型 L1/L2、S1/S2 关于 y=370）；",
        "   三角载波放在两条比较器支路正中（995=(945+1045)/2），上下等折 50 → H 形。",
        "10. 水平间距按「块宽 + 60~90」取（本模型列间距 90/175/170/120）；同一列内的",
        "    元件用同一个 x，不要为了避线而错开。",
        "",
        "生成完立刻跑两道检查：",
        "  python -m agent.plecs.lint  --model <file>   # 会不会坏（error 级）",
        "  python -m agent.plecs.layout_style --model <file>   # 好不好看（warning/info 级）",
    ])


def main(argv=None) -> int:
    """命令行入口：`python -m agent.plecs.layout_style --model <path> [--json]`。"""

    parser = argparse.ArgumentParser(
        description="量一份 .plecs 原理图的排版风格（只读，不启动 PLECS）")
    parser.add_argument("--model", required=True, help=".plecs 文件路径")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--guide", action="store_true", help="只打印排版约定")
    parser.add_argument("--positions", action="store_true",
                        help="打印元件坐标表（按 y 再 x 排序，便于两版对照）")
    parser.add_argument("--aspect-min", type=float, default=None,
                        help="覆盖宽高比下限（默认 %.1f）" % STYLE["aspect_min"])
    parser.add_argument("--row-pitch-max", type=float, default=None,
                        help="覆盖排距上限（默认 %d）" % STYLE["row_pitch_max"])
    arguments = parser.parse_args(argv)

    if arguments.guide:
        print(style_guide())
        return 0

    if arguments.positions:
        document = PlecsDocument.load(arguments.model)
        print("%-16s %-18s %6s %6s %-8s" % ("name", "type", "x", "y", "dir"))
        for component in sorted(document.components,
                                key=lambda item: (item.position[1],
                                                  item.position[0])):
            print("%-16s %-18s %6d %6d %-8s"
                  % (component.name, component.component_type[:18],
                     component.position[0], component.position[1],
                     component.direction))
        return 0

    overrides = {}

    if arguments.aspect_min is not None:
        overrides["aspect_min"] = arguments.aspect_min

    if arguments.row_pitch_max is not None:
        overrides["row_pitch_max"] = arguments.row_pitch_max

    try:
        report = check_style(arguments.model, **overrides)
    except Exception as error:  # noqa: BLE001  命令行入口统一报错
        print("排版检查失败：%s" % error, file=sys.stderr)
        return 2

    print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2)
          if arguments.json else report.describe())

    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
