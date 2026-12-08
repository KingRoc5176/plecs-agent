"""从 PLECS 导出的 SVG 反解元件符号的真实外框尺寸（V7.11）。

为什么需要它
------------
`symbol_size` 原本只能从 `components.plecs` 读到 **18 个通用块**的 `Frame`；
所有电气符号（`Resistor` / `Capacitor` / `Inductor` / `MosfetWithDiode` /
`Ground` / `VoltageSource` / `Voltmeter` / `Scope`）与 `Sum` / `Gain` / `Goto` /
`From` 这些信号块的显示尺寸**编译在 PLECS 内核里，不落在任何文件里**。于是
R8（框重叠）与 `draw_layout --check-overlap` 只能在"假设一个边长"的前提下算，
结论随假设从 0 对变到 83 对，永远无法定案。

PLECS 没有命令行导出，但 GUI 的 `Shift+Ctrl+E`（Schematic → Export schematic）
能导出 SVG，而 SVG 里恰好有**几何真相**。

原理（由 `results/TEST/symbol_probe.svg` 实测证实）
--------------------------------------------------
  * `viewBox="0 0 1672 1246"` 与 `width="589.844mm"` 对应 → 1 SVG 用户单位
    = 1 模型单位 = 1 pt，**1:1 无需缩放**；
  * 每个图元写成 `<g transform="matrix(a,b,c,d,e,f)">`，组内坐标相对该批次
    原点（元件中心），变换累积后即为画布坐标；
  * 标签是真正的 `<text>` 元素，与 `<polyline>/<circle>/<path>/<rect>/<line>`
    分离 → 量尺寸时可以只取图形、把文字排除在外；
  * 探针模型把符号按规整网格摆开、彼此不相连，因此按「包围盒间隔 < 30」
    做单链接聚类就能干净地切出每个元件（元件间距 ≥ 200）。

已知边界
--------
  * 量到的是**含端子引线**的外框（`Constant` 实测 24×20 vs 库 Frame 20×20，
    高度精确一致、宽度差 4 正是两端引线）。用于重叠判定这更保守、更合适；
  * 结果是 `direction=right` 方向的包围盒，`up`/`down` 由
    `symbol_size.oriented_size` 交换宽高，本模块不重复处理旋转；
  * 探针图必须保持摆放位置不变，否则要同步更新 order 文件重新配准。

用法
----
    python -m agent.plecs.symbol_probe \
        --svg results/TEST/symbol_probe.svg \
        --order results/TEST/symbol_probe_order.json --print
    python -m agent.plecs.symbol_probe \
        --svg ... --order ... --out agent/plecs/symbol_frames.json

`--order` 就是「Type → 探针图里的放置坐标」，由生成探针图的脚本产出；
本模块靠它做最近邻配准，所以摆放一变就要重出这份文件。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

__all__ = [
    "SVG_NS", "DRAWABLE", "DEFAULT_CLUSTER_GAP", "ProbeError",
    "parse_matrix", "compose_matrix", "apply_matrix",
    "collect_boxes", "cluster_boxes", "measure_symbols", "main",
]

SVG_NS = "{http://www.w3.org/2000/svg}"

# 只统计这些标签；<text> 是标签文字，刻意排除（否则量到的是"符号 + 名字"宽度）
DRAWABLE = frozenset(("polyline", "polygon", "circle", "rect", "path",
                      "line", "ellipse"))

# 同一元件内部图元的间距上限。元件间距 ≥200，符号 ≤100，30 足够切开且不会误合并
DEFAULT_CLUSTER_GAP = 30.0


class ProbeError(Exception):
    """SVG 解析或配准失败（信息一律写清楚原因与建议）。"""


def parse_matrix(text: str) -> tuple:
    """把 `matrix(a,b,c,d,e,f)` / `translate(x,y)` 解析成仿射矩阵。

    认不出来时返回单位矩阵而不是抛异常：Qt 偶尔会写出无 transform 的组，
    这类组按"无变换"处理才是正确的。
    """

    if not text:
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

    match = re.search(r"matrix\(([-\d.eE,+ ]+)\)", text)

    if match:
        values = [float(item) for item in match.group(1).split(",")]

        if len(values) == 6:
            return tuple(values)

        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

    match = re.search(r"translate\(([-\d.eE,+ ]+)\)", text)

    if match:
        values = [float(item) for item in match.group(1).split(",")]
        return (1.0, 0.0, 0.0, 1.0, values[0],
                values[1] if len(values) > 1 else 0.0)

    return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def compose_matrix(outer, inner) -> tuple:
    """矩阵乘法 `outer × inner`（先应用 inner，再应用 outer）。"""

    a1, b1, c1, d1, e1, f1 = outer
    a2, b2, c2, d2, e2, f2 = inner

    return (a1 * a2 + b1 * c2, a1 * b2 + b1 * d2,
            c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2)


def apply_matrix(matrix, x: float, y: float) -> tuple:
    """把仿射矩阵作用到一个点。"""

    a, b, c, d, e, f = matrix
    return (a * x + c * y + e, b * x + d * y + f)


def _numbers(text) -> list:
    return [float(item) for item in
            re.findall(r"-?\d+\.?\d*(?:[eE][-+]?\d+)?", text or "")]


def _local_box(element):
    """元素的局部包围盒；取不到坐标时返回 None。

    `path` 用「所有数字按两点一组」的粗提取：曲线控制点落在曲线凸包内，
    所以包围盒只会偏大、不会偏小 —— 对"防止重叠漏判"这个用途是安全的方向。
    """

    tag = element.tag.replace(SVG_NS, "")
    get = element.get

    if tag == "circle":
        cx, cy, r = float(get("cx", 0)), float(get("cy", 0)), float(get("r", 0))
        return (cx - r, cy - r, cx + r, cy + r)

    if tag == "ellipse":
        cx, cy = float(get("cx", 0)), float(get("cy", 0))
        rx, ry = float(get("rx", 0)), float(get("ry", 0))
        return (cx - rx, cy - ry, cx + rx, cy + ry)

    if tag == "rect":
        x, y = float(get("x", 0)), float(get("y", 0))
        width, height = float(get("width", 0)), float(get("height", 0))
        return (x, y, x + width, y + height)

    if tag == "line":
        xs = (float(get("x1", 0)), float(get("x2", 0)))
        ys = (float(get("y1", 0)), float(get("y2", 0)))
        return (min(xs), min(ys), max(xs), max(ys))

    if tag in ("polyline", "polygon"):
        values = _numbers(get("points"))

    elif tag == "path":
        values = _numbers(get("d"))

    else:
        return None

    if len(values) < 2:
        return None

    xs, ys = values[0::2], values[1::2]
    return (min(xs), min(ys), max(xs), max(ys))


def collect_boxes(svg_path) -> list:
    """读出 SVG 里所有绘制图元的**绝对**包围盒（已排除 `<text>`）。"""

    path = Path(svg_path)

    if not path.is_file():
        raise ProbeError("SVG 不存在：%s" % path)

    try:
        root = ET.parse(str(path)).getroot()

    except ET.ParseError as error:
        raise ProbeError("SVG 解析失败：%s（%s）" % (path, error))

    boxes = []

    def walk(node, matrix):
        tag = node.tag.replace(SVG_NS, "")
        current = matrix

        if tag in ("g", "svg"):
            current = compose_matrix(matrix, parse_matrix(node.get("transform")))

        if tag in DRAWABLE:
            local = _local_box(node)

            if local:
                corners = [apply_matrix(current, local[0], local[1]),
                           apply_matrix(current, local[2], local[1]),
                           apply_matrix(current, local[0], local[3]),
                           apply_matrix(current, local[2], local[3])]
                xs = [corner[0] for corner in corners]
                ys = [corner[1] for corner in corners]
                boxes.append((min(xs), min(ys), max(xs), max(ys)))

        for child in node:
            walk(child, current)

    walk(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    return boxes


def _gap(rect_a, rect_b) -> float:
    """两个包围盒的间隔（相交时为负）。"""

    dx = max(rect_a[0] - rect_b[2], rect_b[0] - rect_a[2])
    dy = max(rect_a[1] - rect_b[3], rect_b[1] - rect_a[3])
    return max(dx, dy)


def cluster_boxes(boxes, gap: float = DEFAULT_CLUSTER_GAP) -> list:
    """单链接聚类：间隔 ≤ `gap` 的图元归为同一元件。

    返回 `[(x1, y1, x2, y2, 图元数), ...]`，按 (中心y, 中心x) 升序。
    """

    parent = list(range(len(boxes)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for first in range(len(boxes)):
        for second in range(first + 1, len(boxes)):
            if _gap(boxes[first], boxes[second]) <= gap:
                parent[find(first)] = find(second)

    groups = {}

    for index, box in enumerate(boxes):
        groups.setdefault(find(index), []).append(box)

    merged = []

    for members in groups.values():
        merged.append((min(box[0] for box in members),
                       min(box[1] for box in members),
                       max(box[2] for box in members),
                       max(box[3] for box in members),
                       len(members)))

    return sorted(merged, key=lambda item: ((item[1] + item[3]) / 2.0,
                                            (item[0] + item[2]) / 2.0))


def measure_symbols(svg_path, order, cluster_gap: float = DEFAULT_CLUSTER_GAP) -> tuple:
    """把 SVG 图形簇与探针图里的 Type 配对。

    返回 `(frames, rows, offset)`：

      * `frames`：`{Type: (宽, 高)}`，`direction=right` 方向、含端子引线；
      * `rows`  ：`[(Type, 宽, 高, 图元数, 配准残差)]`，按 Type 升序；
      * `offset`：`(dx, dy)`，满足 `SVG 坐标 = 模型坐标 + offset`。

    配准口径：两套坐标只差平移（探针图与 SVG 无缩放、无翻转），所以把
    order 与簇各自按 (中心y, 中心x) 升序排好后**一一配对**，再用差值中位数
    反推偏移；残差等于该配对偏离中位偏移的距离，正常应在几个单位内。
    """

    if not order:
        raise ProbeError("order 为空：需要 {Type: {x, y}} 的放置坐标表")

    boxes = collect_boxes(svg_path)

    if not boxes:
        raise ProbeError(
            "SVG 里没有可用图形：%s（`<text>` 标签会被排除；若导出成了纯文字"
            "页面就没有可量的内容）" % svg_path)

    clusters = cluster_boxes(boxes, cluster_gap)

    if len(clusters) != len(order):
        raise ProbeError(
            "图形簇 %d 个 ≠ order 条目 %d 个：可能相邻符号被合并（调小 "
            "--cluster-gap，当前 %g）或某个符号没有图形（调大试试）。"
            % (len(clusters), len(order), cluster_gap))

    expected = [(kind, float(position["x"]), float(position["y"]))
                for kind, position in order.items()]
    centers = [((item[0] + item[2]) / 2.0, (item[1] + item[3]) / 2.0)
               for item in clusters]

    # 偏移初猜取中位数。不能用「按 (中心y, 中心x) 排序后一一配对」：同一行里
    # 各符号的图形中心 y 会有几个单位的差异（实测 25.5 / 27.0 / 28.0），排序
    # 会把整行顺序打乱，得到 300 倍数的巨大残差。26 个元件铺满规整网格时，
    # 中位数几乎不受个别符号图形不对称影响，误差远小于元件间距的一半（150），
    # 足够支撑最近邻配对。
    dx = (statistics.median([item[0] for item in centers])
          - statistics.median([item[1] for item in expected]))
    dy = (statistics.median([item[1] for item in centers])
          - statistics.median([item[2] for item in expected]))

    available = list(range(len(clusters)))
    pairs = []

    for kind, place_x, place_y in expected:
        want_x, want_y = place_x + dx, place_y + dy
        best = min(available,
                   key=lambda index: math.hypot(centers[index][0] - want_x,
                                                centers[index][1] - want_y))
        available.remove(best)
        x0, y0, x1, y1, count = clusters[best]
        pairs.append((kind, place_x, place_y,
                      centers[best][0], centers[best][1],
                      x1 - x0, y1 - y0, count))

    dx = statistics.median([item[3] - item[1] for item in pairs])
    dy = statistics.median([item[4] - item[2] for item in pairs])

    frames = {}
    rows = []

    for kind, place_x, place_y, center_x, center_y, width, height, count in pairs:
        if width <= 0 or height <= 0:
            raise ProbeError("%s 量出 %.1f×%.1f，不是有效图形框"
                             % (kind, width, height))

        residual = math.hypot((center_x - place_x) - dx, (center_y - place_y) - dy)
        frames[kind] = (round(width, 1), round(height, 1))
        rows.append((kind, round(width, 1), round(height, 1), count,
                     round(residual, 1)))

    rows.sort()

    worst = max(item[4] for item in rows)

    if worst > DEFAULT_CLUSTER_GAP * 5:
        raise ProbeError(
            "最大配准残差 %.1f 过大（阈值 %g）：order 与探针图对不上 —— "
            "是不是移动过元件，或导出的是另一份模型？请按当前探针图重新"
            "生成 order 文件。" % (worst, DEFAULT_CLUSTER_GAP * 5))

    return frames, rows, (round(dx, 2), round(dy, 2))


def _write_frameset(target, frames, svg_path) -> None:
    """按 `symbol_frames.json` 的格式落盘（含 _meta 证据说明）。"""

    payload = {
        "_meta": {
            "purpose": "PLECS 元件符号的真实外框尺寸"
                       "（symbol_size.frame_for 的最高优先级数据源）",
            "source": "PLECS Export schematic (Shift+Ctrl+E) -> SVG：%s"
                      % Path(svg_path).name,
            "method": "viewBox 与模型单位 1:1；图元为带 transform=matrix(...) 的 "
                      "<g>；<text> 标签已排除；按包围盒间隔聚类得到每元件的图形簇，"
                      "再与探针图的放置坐标最近邻配准",
            "units": "PLECS 模型单位（1 SVG 用户单位 = 1 模型单位 = 1 pt）",
            "orientation": "未旋转（direction=right）；up/down 由 "
                           "oriented_size 交换宽高",
            "includes_lead_lines": True,
            "coverage": "%d 个 Type；未列出的 Type 仍按 components.plecs 的 Frame "
                        "或 DEFAULT_FRAME 兜底" % len(frames),
        },
        "frames": {kind: [size[0], size[1]]
                   for kind, size in sorted(frames.items())},
    }

    Path(target).write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def _safe_stdout() -> None:
    """让 GBK 控制台不会因为 `×` 之类字符直接崩掉。"""

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")

        except (AttributeError, ValueError):
            pass


def main(argv=None) -> int:
    """CLI：反解 SVG 并打印/落盘尺寸表。"""

    parser = argparse.ArgumentParser(
        prog="python -m agent.plecs.symbol_probe",
        description="从 PLECS 导出的 SVG 反解元件符号的真实外框尺寸")
    parser.add_argument("--svg", required=True, help="导出的 SVG 路径")
    parser.add_argument("--order", required=True,
                        help='探针图放置坐标 JSON：{"Type": {"x": .., "y": ..}}')
    parser.add_argument("--out", default="",
                        help="写入 symbol_frames.json 格式的路径")
    parser.add_argument("--cluster-gap", type=float,
                        default=DEFAULT_CLUSTER_GAP,
                        help="图元聚类间距上限（默认 %g）" % DEFAULT_CLUSTER_GAP)
    parser.add_argument("--json", action="store_true", help="输出 JSON")

    args = parser.parse_args(argv)
    _safe_stdout()

    try:
        order = json.loads(Path(args.order).read_text(encoding="utf-8"))
        frames, rows, offset = measure_symbols(args.svg, order,
                                               args.cluster_gap)

    except (OSError, ValueError, ProbeError) as error:
        sys.stderr.write("反解失败：%s\n" % error)
        return 2

    if args.json:
        sys.stdout.write(json.dumps(
            {kind: [size[0], size[1]] for kind, size in sorted(frames.items())},
            ensure_ascii=False, indent=1) + "\n")

    else:
        print("SVG：%s" % args.svg)
        print("配准偏移：dx=%.2f  dy=%.2f（SVG 坐标 = 模型坐标 + 偏移）"
              % offset)
        print("")
        print("%-24s %-14s %-6s %s" % ("Type", "实测 宽×高", "图元", "配准残差"))
        print("-" * 62)

        for kind, width, height, count, residual in rows:
            print("%-24s %-14s %-6d %.1f"
                  % (kind, "%g×%g" % (width, height), count, residual))

        print("-" * 62)
        print("共 %d 个 Type；最大配准残差 %.1f（远小于元件间距即为正常）"
              % (len(rows), max(item[4] for item in rows)))

    if args.out:
        _write_frameset(args.out, frames, args.svg)
        print("已写入：%s" % args.out)

    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())



