"""元件符号尺寸与框几何（V7.10）：只读解析元件库，不需要 PLECS 在运行。

为什么需要它
------------
`results/gui/draw_layout.py`（画布局图）和 `lint.py`（R8 框重叠）都要回答同一个
问题：「这个元件在图上占多大一块？」早先各处各自拍脑袋写常量，结果把 `Constant`
（库里 `Frame` 只有 `[-10,-10; 10,10]`，即 20×20）当成 250×150 画，紧贴 MOSFET
时画出根本不存在的"元件重叠"，为此白耗了半小时去核实一个不存在的问题。

本模块把证据收敛到一处，消灭"两套尺寸表互相打架"的可能：

尺寸来源优先级：**SVG 实测 > 库文件 Frame > DEFAULT_FRAME**。

  0. **SVG 实测**（V7.11，最高优先）：同目录 `symbol_frames.json` 覆盖 26 个
     Type，是从 PLECS `Export schematic`（Shift+Ctrl+E）导出的 SVG 反解出来的。
     做法：探针模型 `results/TEST/symbol_probe.plecs` 把 26 个符号按 6 列 × 5 行、
     间距 300 摆开（互不连线），导出 SVG 后 `viewBox` 与模型单位 1:1、每个图元是
     带 `transform=matrix(...)` 的 `<g>`、标签是独立的 `<text>`（量尺寸时排除），
     按包围盒间隔 <30 单链接聚类正好得到 26 个簇，再与 300 网格最近邻配准
     （最大残差 4.0）。交叉验证两条：
       * `Constant` 实测 24×20 vs 库 Frame 20×20 —— 高度精确一致，宽度差 4
         正是两端端子引线；
       * `Reference` 实测 50×87 vs 库 Frame 80×50 —— 正是旋转 90° 后的 50×80，
         证明旋转换算正确。
     这是**唯一覆盖电气符号**的尺寸证据，所以排在库文件之前。


  1. 库文件 `D:\\PLECS4.8.2\\components.plecs`（回退 4.7.5 的
     `D:\\PLECS4.7.5\\components.plecs`）里 `Component { Type X ... Frame [...] }`
     给出**通用块类**的真实图标边界。实测（PLECS 4.7，2026-11-11）：
     5597 个 `Component` 块里只有 995 行 `Frame`，按 Type 去重后仅 **18 个**
     带 Frame，且全是 `Subsystem` / `Constant` / `TransferFunction` / `Function` /
     `Display` / `HeatSink` 这类通用块；
  2. **所有电气符号**（`Resistor` / `Capacitor` / `Inductor` / `MosfetWithDiode` /
     `Ground` / `VoltageSource` / `Voltmeter` / `Scope`）以及 `Sum` / `Gain` /
     `Step` / `Goto` / `From` 这些信号块，定义块里**根本没有 Frame 行** ——
     它们的显示尺寸编译在 PLECS 内核里，不落在任何文件里。这 26 个 Type
     现在全部由上面 0. 的实测表覆盖；实测表未列出的 Type 才退回
     `DEFAULT_FRAME`，并由调用方**显式标注为估算**（`oriented_size` 的第二个
     返回值）。

证据边界（先读再下结论）
------------------------
  * 「两个通用块不重叠」—— 有库文件支撑，可作硬结论；
  * 「某个 MOSFET 与相邻元件不重叠」—— V7.11 起有 SVG 实测尺寸支撑，
    `frame_source()` 返回 "measured" 时同样是硬结论；
  * 只有 `frame_source()` 返回 "default" 的 Type 才是纯估算：这类元件按默认
    100×100 计算时，中心距小于 100 就会得到负间隙，结果只能叫"疑似"，
    不能当成真实重叠的证据。

`box_gap` 只做几何计算，不做任何假设；结论的可信度取决于调用方是否标明估算项。

约定
----
`.plecs` 的 `Position` 是元件**中心**；`Frame [x1,y1; x2,y2]` 给的是图标相对
中心的左上/右下角。宽高取 `|x2-x1|`、`|y2-y1|`；`direction` 为 up/down 表示
元件旋转了 90°，宽高互换。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .install_paths import install_files

__all__ = [
    "LIBRARY_CANDIDATES", "DEFAULT_FRAME", "VERTICAL_DIRECTIONS", "MEASURED_PATH",
    "load_library_frames", "library_frames", "reset_library_cache",
    "load_measured_frames", "measured_frames", "reset_measured_cache",
    "frame_source", "effective_frames", "frame_for", "oriented_size",
    "box_rect", "box_gap", "describe_sources",
]

# PLECS 元件库：每个 Type 的 Frame 就是它的图标边界。
# 4.8 起 PLECS 装在 D:\PLECS4.8.2（旧版仍在 D:\PLECS4.7.5，两者可并存），
# 按候选顺序找第一个存在的；换安装位置时用环境变量 PLECS_COMPONENTS 覆盖首选。
# 队里其他人的 PLECS 在别的盘时设 PLECS_INSTALL_DIR（见 install_paths.py）。
LIBRARY_CANDIDATES = (
    r"D:\PLECS4.8.2\components.plecs",
    r"D:\PLECS4.7.5\components.plecs",
)

# PLECS_INSTALL_DIR 下的 components.plecs 优先于上面两条默认候选；
# PLECS_COMPONENTS（单个文件）优先级最高。两者都没设时候选与原来逐字一致。
_INSTALL_LIBRARY = install_files("components.plecs")

_ENV_LIBRARY = os.environ.get("PLECS_COMPONENTS")
if _ENV_LIBRARY:
    LIBRARY_CANDIDATES = (
        (_ENV_LIBRARY,) + _INSTALL_LIBRARY + LIBRARY_CANDIDATES)
elif _INSTALL_LIBRARY:
    LIBRARY_CANDIDATES = _INSTALL_LIBRARY + LIBRARY_CANDIDATES

# 实测尺寸表：由 results/TEST/symbol_probe.plecs 导出 SVG 后反解而来（V7.11）
MEASURED_PATH = Path(__file__).with_name("symbol_frames.json")

# 库里没有 Frame 行、也没有实测数据时的兜底尺寸（经验值，**未经证实**）。
# 实测 MosfetWithDiode 的定义块里只有 Name/Position/Direction/Flipped + 参数，
# 没有 Frame，说明它走 PLECS 内建默认符号尺寸。
DEFAULT_FRAME = (100.0, 100.0)

# direction 取这两个值时元件旋转了 90°，框的宽高需要互换
VERTICAL_DIRECTIONS = ("up", "down")

_FRAME_RE = re.compile(
    r"Frame\s*\[\s*(-?\d+)\s*,\s*(-?\d+)\s*;\s*(-?\d+)\s*,\s*(-?\d+)\s*\]")
_TYPE_RE = re.compile(r"^Type\s+(\S+)")

# 库文件 7.5 MB，解析一次约 0.2 s；模块级缓存避免每次调用都重扫
_LIBRARY_CACHE = None

# 实测表 1 KB，同样只读一次
_MEASURED_CACHE = None


def _record_frame(frames: dict, block: dict) -> None:
    kind = block.get("type")
    frame = block.get("frame")

    if kind and frame and kind not in frames:
        frames[kind] = frame


def load_library_frames(paths=None) -> dict:
    """解析元件库，返回 `{Type: (宽, 高)}`（未旋转的原始尺寸）。

    只认 `Component {` 块内、紧跟 `Type` 的第一个 `Frame`。PLECS 库是嵌套结构，
    子元件也带 Type/Frame，所以用缩进栈区分层级，避免把子元件的 Frame
    记到父元件头上。

    找不到库文件时返回空 dict（调用方自动全部退回 `DEFAULT_FRAME`），
    不抛异常——绘图/检查工具不该因为缺一个可选参考文件就罢工。
    """

    frames = {}

    for raw in (paths or LIBRARY_CANDIDATES):
        path = Path(raw)

        if not path.is_file():
            continue

        stack = []

        try:
            handle = path.open("r", encoding="utf-8", errors="ignore")

        except OSError:
            continue

        with handle:
            for line in handle:
                stripped = line.strip()

                if not stripped:
                    continue

                indent = len(line) - len(line.lstrip())

                if stripped == "Component {":
                    stack.append({"indent": indent, "type": None, "frame": None})
                    continue

                while (stack and stripped.startswith("}")
                       and indent <= stack[-1]["indent"]):
                    _record_frame(frames, stack.pop())

                if not stack:
                    continue

                current = stack[-1]

                if current["type"] is None:
                    match = _TYPE_RE.match(stripped)

                    if match:
                        current["type"] = match.group(1)
                        continue

                if current["frame"] is None:
                    match = _FRAME_RE.search(stripped)

                    if match:
                        x1, y1, x2, y2 = (int(group) for group in match.groups())
                        current["frame"] = (abs(x2 - x1), abs(y2 - y1))

        while stack:
            _record_frame(frames, stack.pop())

        if frames:
            break

    return frames


def library_frames(paths=None) -> dict:
    """带缓存的 `load_library_frames`（同一进程只解析一次）。"""

    global _LIBRARY_CACHE

    if _LIBRARY_CACHE is None:
        _LIBRARY_CACHE = load_library_frames(paths)

    return _LIBRARY_CACHE


def reset_library_cache() -> None:
    """清空缓存（测试或换库路径时用）。"""

    global _LIBRARY_CACHE
    _LIBRARY_CACHE = None


def load_measured_frames(path=None) -> dict:
    """读取 SVG 反解出来的实测尺寸表，返回 `{Type: (宽, 高)}`。

    数据文件缺失或损坏时返回空 dict，绝不抛异常：绘图与检查工具不该因为
    少一个可选参考文件就罢工（退回到库 Frame / DEFAULT_FRAME 即可）。
    """

    source = Path(path) if path is not None else MEASURED_PATH

    if not source.is_file():
        return {}

    try:
        payload = json.loads(source.read_text(encoding="utf-8"))

    except (OSError, ValueError):
        return {}

    frames = {}

    for kind, size in (payload.get("frames") or {}).items():
        try:
            width, height = float(size[0]), float(size[1])

        except (TypeError, ValueError, IndexError):
            continue

        if width > 0 and height > 0:
            frames[kind] = (width, height)

    return frames


def measured_frames(path=None) -> dict:
    """带缓存的 `load_measured_frames`。"""

    global _MEASURED_CACHE

    if _MEASURED_CACHE is None or path is not None:
        loaded = load_measured_frames(path)

        if path is None:
            _MEASURED_CACHE = loaded

        return loaded

    return _MEASURED_CACHE


def reset_measured_cache() -> None:
    """清空实测表缓存。"""

    global _MEASURED_CACHE
    _MEASURED_CACHE = None


def effective_frames(library=None, measured=None) -> dict:
    """库 Frame 与 SVG 实测合并后的尺寸表（**实测优先**）。

    为什么需要它：调用方（`lint` R8、`draw_layout --check-overlap`）早先是自己
    `library_frames()` 拿到 18 个通用块的表、再显式传给 `frame_for`，于是即使
    实测表就摆在旁边也用不上。统一改走这个函数后，优先级只在 `frame_for`
    里维护一处，调用方拿到的表本身就带实测值。
    """

    merged = dict(library_frames() if library is None else library)
    merged.update(measured_frames() if measured is None else measured)
    return merged


def frame_source(type_name: str, frames: dict | None = None) -> str:
    """说明某个 Type 的尺寸来自哪里：`measured` / `library` / `custom` / `default`。

    调用方（lint、draw_layout）靠它把「有证据」与「纯估算」分开写进报告。
    """

    if frames is not None:
        return "custom" if type_name in frames else "default"

    if type_name in measured_frames():
        return "measured"

    if type_name in library_frames():
        return "library"

    return "default"


def frame_for(type_name: str, frames: dict | None = None,
              default=None) -> tuple:
    """返回 `((宽, 高), 是否使用兜底尺寸)`（未旋转）。

    尺寸来源优先级：**实测 SVG > 库文件 Frame > DEFAULT_FRAME**。
    显式传入 `frames` 时只查该表（供敏感性扫描「换一个假设看结论变不变」）。

    `default` 可覆盖兜底尺寸。
    """

    if frames is None:
        measured = measured_frames()
        frame = measured.get(type_name)

        if frame is not None:
            return frame, False

        frame = library_frames().get(type_name)

        if frame is not None:
            return frame, False

        return (DEFAULT_FRAME if default is None else default), True

    frame = frames.get(type_name)

    if frame is None:
        return (DEFAULT_FRAME if default is None else default), True

    return frame, False


def oriented_size(type_name: str, direction: str,
                  frames: dict | None = None, default=None) -> tuple:
    """返回 `((宽, 高), 是否使用兜底尺寸)`；up/down 时宽高互换。"""

    (width, height), used_default = frame_for(type_name, frames, default)

    if (direction or "").lower() in VERTICAL_DIRECTIONS:
        width, height = height, width

    return (width, height), used_default


def box_rect(position, type_name: str, direction: str = "right",
             frames: dict | None = None, default=None) -> tuple:
    """元件外接矩形 `(x1, y1, x2, y2)`（PLECS 坐标，y 向下为正）。"""

    x, y = position
    (width, height), _ = oriented_size(type_name, direction, frames, default)

    half_w = width / 2.0
    half_h = height / 2.0

    return (x - half_w, y - half_h, x + half_w, y + half_h)


def box_gap(rect_a, rect_b) -> float:
    """两个外接矩形之间的间隙：`>0` 为分离距离，`<0` 为重叠深度。

    口径（AABB）：
      * 任一个轴向已经分开 → 间隙 = 两个轴向分离量的欧氏长度（对角分离也算）；
      * 两个轴向都相交   → 重叠，取**较浅**的那个穿透深度并取负
        （即"要挪多远才不再重叠"）。
    """

    a_x1, a_y1, a_x2, a_y2 = rect_a
    b_x1, b_y1, b_x2, b_y2 = rect_b

    gap_x = max(a_x1 - b_x2, b_x1 - a_x2)
    gap_y = max(a_y1 - b_y2, b_y1 - a_y2)

    if gap_x > 0 or gap_y > 0:
        return (max(gap_x, 0.0) ** 2 + max(gap_y, 0.0) ** 2) ** 0.5

    overlap_x = min(a_x2, b_x2) - max(a_x1, b_x1)
    overlap_y = min(a_y2, b_y2) - max(a_y1, b_y1)

    return -min(overlap_x, overlap_y)


def describe_sources(frames: dict | None = None) -> str:
    """一句人类可读的尺寸来源说明（绘图器 / 检查报告都用它）。

    传 `frames` 时按「表里每个 Type 的尺寸是否等于实测值 / 库值」逐项归因，
    所以传 `effective_frames()` 也能报准，不会被含糊成"调用方自定义"。
    """

    measured = measured_frames()
    library = library_frames()
    table = effective_frames(measured=measured, library=library) \
        if frames is None else frames

    if not table:
        return ("尺寸来源：未找到元件库 %s 与实测表 %s，全部按 DEFAULT_FRAME=%s 估算"
                % ("、".join(LIBRARY_CANDIDATES), MEASURED_PATH.name,
                   DEFAULT_FRAME))

    from_measured = sum(1 for kind, size in table.items()
                        if measured.get(kind) == size)
    from_library = sum(1 for kind, size in table.items()
                       if measured.get(kind) != size and library.get(kind) == size)
    other = len(table) - from_measured - from_library

    parts = []

    if from_measured:
        parts.append("SVG 实测 %s（%d 个 Type）" % (MEASURED_PATH.name, from_measured))

    if from_library:
        parts.append("元件库 %s（%d 个 Type）" % (LIBRARY_CANDIDATES[0], from_library))

    if other:
        parts.append("调用方自定义 %d 个 Type" % other)

    return ("尺寸来源：%s > 未命中者按 DEFAULT_FRAME=%s 估算"
            % (" > ".join(parts), DEFAULT_FRAME))
