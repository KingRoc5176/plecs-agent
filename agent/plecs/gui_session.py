"""PLECS 当前窗口识别与截图（V6.0：只读观察，绝不操作窗口）。

职责边界（硬约束，全部在代码里落实）：
    - 只**识别已经存在**的 PLECS 窗口：`EnumWindows` 只读枚举窗口属性；
    - 不启动 PLECS 进程（本模块没有任何 CreateProcess / ShellExecute 调用）；
    - 不打开、不扫描、不加载任何 `.plecs` 文件（不 import 任何 .plecs 解析器）；
    - 不调用 PLECS RPC（不 import xmlrpc / plecs），不运行仿真；
    - 不点击菜单、不发送鼠标键盘消息、不切换模型；
    - **不激活 / 不还原 / 不移动 / 不缩放**窗口（截图只用离屏 `PrintWindow`；
      只有在离屏结果全黑时才回退到桌面 `BitBlt`，同样只读、同样不激活窗口）；
    - 不调用 set / save / close，不清理、不结束任何进程。

截图方式：
    1. `PrintWindow(hwnd, dc, PW_RENDERFULLCONTENT)`：离屏渲染，窗口被遮挡也能取到画面；
    2. 若 1 得到全黑/全同色画面，回退 `BitBlt` 抓取窗口矩形所在的**屏幕**像素
       （要求窗口在屏幕可见区域，且不做任何窗口操作）；
    3. 两者都拿不到有效画面 → 抛 `CaptureError`，绝不为了截图去激活或还原窗口。

依赖：只用当前环境已有的 `pywin32` 与 `Pillow`，不安装任何新库。
"""

from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import win32con
import win32gui
import win32ui
from PIL import Image

__all__ = [
    "find_plecs_window", "get_window_info", "capture_window",
    "list_plecs_windows", "read_window_info", "window_pid",
    "window_process_name", "WindowInfo", "GuiSessionError",
    "WindowNotFoundError", "CaptureError", "DEFAULT_OUTPUT_PATH",
]


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

# PLECS 主程序可执行文件名（小写比较）。真实环境里 4.x 独立版为 plecs.exe。
PROCESS_NAMES = ("plecs.exe", "plecsstandalone.exe")

# 进程名取不到时（权限受限）才用标题关键字兜底
TITLE_KEYWORD = "plecs"

# 辅助窗口标题（小写）：同进程里存在主窗口时优先选主窗口，这些只作降级候选
AUXILIARY_TITLES = (
    "library browser",
    "preferences",
    "plug-in",
    "plug-in manager",
    "diagnostics",
    "license",
    "update",
    "about",
)

# 有效的窗口最小尺寸（像素）：过滤掉占位/隐藏用的 0 尺寸窗口
MIN_WINDOW_SIZE = 50

# 最小化窗口的坐标约定（Windows 用 -32000 附近表示图标位置）
MINIMIZED_COORD_LIMIT = -30000

# PrintWindow 使用「渲染完整内容」标志，GPU 合成/被遮挡窗口也能取到画面
PW_RENDERFULLCONTENT = 2

# BitBlt 的 CAPTUREBLT：把分层/叠加窗口一起拷进来
CAPTUREBLT = 0x40000000

# 进程查询权限（比 PROCESS_QUERY_INFORMATION 宽松，普通用户即可用）
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# 默认输出路径：项目根 / results / gui / plecs_current.png
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "results" / "gui" / "plecs_current.png"

_DPI_READY = False


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------

class GuiSessionError(RuntimeError):
    """窗口识别 / 截图失败的基类。"""


class WindowNotFoundError(GuiSessionError):
    """没有找到可用的 PLECS 窗口（未运行、不可见或仅剩最小化窗口）。"""


class CaptureError(GuiSessionError):
    """窗口找到了，但拿不到有效画面（最小化 / 尺寸异常 / 区域被完全遮挡）。"""


# ---------------------------------------------------------------------------
# 窗口信息
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WindowInfo:
    """一个窗口的只读快照（全部来自 Windows API，不做任何写入）。"""

    hwnd: int
    title: str
    pid: int
    process_name: str
    class_name: str
    left: int
    top: int
    width: int
    height: int
    visible: bool
    minimized: bool

    @property
    def area(self) -> int:
        return max(self.width, 0) * max(self.height, 0)

    @property
    def rect(self) -> tuple:
        return (self.left, self.top, self.left + self.width, self.top + self.height)

    def as_dict(self) -> dict:
        return {
            "hwnd": self.hwnd,
            "title": self.title,
            "pid": self.pid,
            "process_name": self.process_name,
            "class_name": self.class_name,
            "position": [self.left, self.top],
            "size": [self.width, self.height],
            "rect": list(self.rect),
            "visible": self.visible,
            "minimized": self.minimized,
        }

    def describe(self) -> str:
        return ("窗口标题：%s\n"
                "窗口句柄：%d (0x%X)\n"
                "进程 PID：%d\n"
                "进程名  ：%s\n"
                "窗口类名：%s\n"
                "窗口位置：(%d, %d)\n"
                "窗口尺寸：%d × %d\n"
                "可见    ：%s    最小化：%s"
                % (self.title or "(无标题)", self.hwnd, self.hwnd, self.pid,
                   self.process_name or "(未知)", self.class_name or "(未知)",
                   self.left, self.top, self.width, self.height,
                   "是" if self.visible else "否",
                   "是" if self.minimized else "否"))


# ---------------------------------------------------------------------------
# Windows API 只读调用
# ---------------------------------------------------------------------------

def _process_image_path(pid: int) -> str:
    """取进程可执行文件全路径；权限不足时返回空串（调用方按标题兜底）。"""

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)

    if not handle:
        return ""

    try:
        size = ctypes.c_ulong(1024)
        buffer = ctypes.create_unicode_buffer(size.value)

        if not kernel32.QueryFullProcessImageNameW(
                handle, 0, buffer, ctypes.byref(size)):
            return ""

        return buffer.value
    except OSError:
        return ""
    finally:
        kernel32.CloseHandle(handle)


def window_pid(hwnd: int) -> int:
    """窗口所属进程 PID（user32.GetWindowThreadProcessId，不需要额外依赖）。"""

    pid = ctypes.c_ulong(0)
    ctypes.windll.user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))

    return int(pid.value)


def window_process_name(hwnd: int) -> str:
    """窗口所属进程的可执行文件名（如 `PLEGS.EXE`）；取不到时为空串。"""

    pid = window_pid(hwnd)

    return os.path.basename(_process_image_path(pid)) if pid else ""


def _window_rect(hwnd: int) -> tuple:
    """窗口矩形（含标题栏与边框），返回 (left, top, width, height)。"""

    try:
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    except Exception:
        return (0, 0, 0, 0)

    return (left, top, max(right - left, 0), max(bottom - top, 0))


def read_window_info(hwnd: int) -> WindowInfo:
    """把窗口句柄读成 `WindowInfo`（纯只读，不做任何窗口操作）。"""

    try:
        title = win32gui.GetWindowText(hwnd)
    except Exception:
        title = ""

    try:
        class_name = win32gui.GetClassName(hwnd)
    except Exception:
        class_name = ""

    left, top, width, height = _window_rect(hwnd)

    return WindowInfo(
        hwnd=int(hwnd),
        title=title or "",
        pid=window_pid(hwnd),
        process_name=window_process_name(hwnd),
        class_name=class_name or "",
        left=left,
        top=top,
        width=width,
        height=height,
        visible=bool(win32gui.IsWindowVisible(hwnd)),
        minimized=bool(win32gui.IsIconic(hwnd)),
    )


def _all_top_level_handles() -> list:
    """枚举全部顶层窗口句柄（只枚举，不递归子控件）。"""

    handles: list = []

    def callback(hwnd, _extra):
        handles.append(hwnd)

        return True

    win32gui.EnumWindows(callback, None)

    return handles


# ---------------------------------------------------------------------------
# PLECS 窗口识别（只读）
# ---------------------------------------------------------------------------

def _is_plecs_window(info: WindowInfo) -> bool:
    """按进程名判定是否属于 PLECS；取不到进程名时用标题关键字兜底。"""

    name = (info.process_name or "").lower()

    if name:
        return name in PROCESS_NAMES

    return TITLE_KEYWORD in (info.title or "").lower()


def _is_auxiliary(info: WindowInfo) -> bool:
    """是否是辅助窗口（库浏览器 / 首选项等），不算主窗口。"""

    title = (info.title or "").strip().lower()

    return any(title.startswith(item) for item in AUXILIARY_TITLES)


def _is_capturable(info: WindowInfo) -> bool:
    """能否直接截图：可见、非最小化、尺寸正常、坐标不在最小化占位区。"""

    return (info.visible and not info.minimized
            and info.width >= MIN_WINDOW_SIZE and info.height >= MIN_WINDOW_SIZE
            and info.left > MINIMIZED_COORD_LIMIT
            and info.top > MINIMIZED_COORD_LIMIT)


def _window_sort_key(info: WindowInfo) -> tuple:
    """候选排序：主窗口优先、可截图优先、面积大的优先。"""

    return (0 if not _is_auxiliary(info) else 1,
            0 if _is_capturable(info) else 1,
            -info.area,
            info.hwnd)


def list_plecs_windows(include_hidden: bool = False) -> list:
    """列出属于 PLECS 进程的全部顶层窗口（只读，用于排查）。

    参数：
        include_hidden：True 时连不可见 / 最小化的窗口一起返回。
    """

    windows = []

    for handle in _all_top_level_handles():
        info = read_window_info(handle)

        if not _is_plecs_window(info):
            continue

        if not include_hidden and not info.visible:
            continue

        windows.append(info)

    windows.sort(key=_window_sort_key)

    return windows


def find_plecs_window() -> "int | None":
    """查找当前已经运行且可见的 PLECS 主窗口句柄。

    返回窗口句柄（int）；找不到可截图的 PLECS 窗口时返回 None。
    只读枚举，不启动进程、不激活/还原任何窗口。

    判定顺序：进程名属于 PLECS → 可见 → 非最小化且尺寸正常 →
    非辅助窗口（Library Browser 等）优先 → 面积最大者优先。
    """

    windows = [info for info in list_plecs_windows() if _is_capturable(info)]

    if not windows:
        return None

    main = [info for info in windows if not _is_auxiliary(info)]

    return (main or windows)[0].hwnd


def _not_found_message() -> str:
    """给 WindowNotFoundError 用的诊断信息（只陈述读到的事实）。"""

    everything = list_plecs_windows(include_hidden=True)

    if not everything:
        return ("没有找到任何 PLECS 窗口：请确认 PLECS 已经启动并处于运行状态。"
                "（本模块不会启动 PLECS，也不会打开任何模型）")

    lines = ["没有找到「可见且非最小化」的 PLECS 主窗口。"
             "当前读到的 PLECS 顶层窗口如下："]

    for info in everything:
        lines.append("  - hwnd=%d 标题=%r PID=%d 尺寸=%dx%d 位置=(%d,%d) "
                     "可见=%s 最小化=%s"
                     % (info.hwnd, info.title, info.pid, info.width,
                        info.height, info.left, info.top,
                        "是" if info.visible else "否",
                        "是" if info.minimized else "否"))

    lines.append("请把 PLECS 主窗口恢复到正常显示（不要最小化）后再执行；"
                 "本模块不会为了截图去激活或还原窗口。")

    return "\n".join(lines)


def get_window_info(hwnd: "int | None" = None) -> WindowInfo:
    """返回 PLECS 窗口的标题、句柄、PID、位置与尺寸。

    参数：
        hwnd：指定窗口句柄；None 时自动调用 `find_plecs_window()`。

    异常：
        WindowNotFoundError：找不到可用的 PLECS 窗口。
    """

    if hwnd is None:
        hwnd = find_plecs_window()

        if hwnd is None:
            raise WindowNotFoundError(_not_found_message())

    info = read_window_info(int(hwnd))

    if not info.hwnd or not win32gui.IsWindow(info.hwnd):
        raise WindowNotFoundError("窗口句柄 %r 已经失效：%s"
                                  % (hwnd, _not_found_message()))

    return info


# ---------------------------------------------------------------------------
# 截图（只读：离屏 PrintWindow，必要时回退桌面 BitBlt，都不操作窗口）
# ---------------------------------------------------------------------------

def _enable_dpi_awareness() -> None:
    """让本进程按物理像素工作，避免缩放屏上截图被裁切（只影响本进程）。"""

    global _DPI_READY

    if _DPI_READY:
        return

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    _DPI_READY = True


def _bitmap_to_image(bitmap) -> Image.Image:
    """把 pywin32 位图转成 Pillow 图像（拷贝一份，脱离位图缓冲）。"""

    info = bitmap.GetInfo()
    bits = bitmap.GetBitmapBits(True)

    image = Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]),
                             bits, "raw", "BGRX", 0, 1)

    return image.copy()


def _capture_printwindow(hwnd: int, width: int, height: int):
    """离屏渲染整窗（含标题栏/工具栏），返回 (image, 是否成功渲染)。"""

    window_dc = None
    source_dc = None
    memory_dc = None
    bitmap = None

    try:
        window_dc = win32gui.GetWindowDC(hwnd)

        if not window_dc:
            return (None, False)

        source_dc = win32ui.CreateDCFromHandle(window_dc)
        memory_dc = source_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source_dc, width, height)
        memory_dc.SelectObject(bitmap)

        rendered = 0

        for flag in (PW_RENDERFULLCONTENT, 0):
            rendered = ctypes.windll.user32.PrintWindow(
                int(hwnd), memory_dc.GetSafeHdc(), int(flag))

            if rendered:
                break

        return (_bitmap_to_image(bitmap), bool(rendered))
    except Exception:
        return (None, False)
    finally:
        if memory_dc is not None:
            try:
                memory_dc.DeleteDC()
            except Exception:
                pass

        if source_dc is not None:
            try:
                source_dc.DeleteDC()
            except Exception:
                pass

        if bitmap is not None:
            try:
                win32gui.DeleteObject(bitmap.GetHandle())
            except Exception:
                pass

        if window_dc:
            try:
                win32gui.ReleaseDC(hwnd, window_dc)
            except Exception:
                pass


def _capture_screen_region(rect: tuple):
    """从桌面 DC 拷贝窗口矩形所在的屏幕像素（不激活、不移动窗口）。"""

    left, top, right, bottom = rect
    width, height = int(right - left), int(bottom - top)

    if width < MIN_WINDOW_SIZE or height < MIN_WINDOW_SIZE:
        return None

    screen_dc = None
    source_dc = None
    memory_dc = None
    bitmap = None

    try:
        screen_dc = win32gui.GetDC(0)

        if not screen_dc:
            return None

        source_dc = win32ui.CreateDCFromHandle(screen_dc)
        memory_dc = source_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source_dc, width, height)
        memory_dc.SelectObject(bitmap)
        memory_dc.BitBlt((0, 0), (width, height), source_dc,
                         (int(left), int(top)), win32con.SRCCOPY | CAPTUREBLT)

        return _bitmap_to_image(bitmap)
    except Exception:
        return None
    finally:
        if memory_dc is not None:
            try:
                memory_dc.DeleteDC()
            except Exception:
                pass

        if source_dc is not None:
            try:
                source_dc.DeleteDC()
            except Exception:
                pass

        if bitmap is not None:
            try:
                win32gui.DeleteObject(bitmap.GetHandle())
            except Exception:
                pass

        if screen_dc:
            try:
                win32gui.ReleaseDC(0, screen_dc)
            except Exception:
                pass


def _is_blank(image: "Image.Image | None") -> bool:
    """判断是否为空画面（全黑 / 全同色）：看整幅图的灰度极差。"""

    if image is None:
        return True

    grey = image.convert("L")
    low, high = grey.getextrema()

    return (high - low) <= 1


def _save_image(image: Image.Image, output_path) -> Path:
    """保存 PNG 并回读校验（文件存在、尺寸一致、可以正常打开）。"""

    path = Path(output_path).expanduser()

    if path.suffix.lower() != ".png":
        path = path.with_suffix(".png")

    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(str(path), "PNG")

    with Image.open(str(path)) as check:
        check.load()

        if check.size != image.size:
            raise CaptureError("截图保存后回读尺寸不一致：%s VS %s"
                               % (check.size, image.size))

    return path


def capture_window(output_path=None, hwnd: "int | None" = None) -> Image.Image:
    """截取 PLECS 窗口画面，返回 Pillow 图像；给出 output_path 时同时存盘。

    参数：
        output_path：保存路径（None 表示只在内存里返回，不落盘）。
        hwnd       ：窗口句柄；None 时自动调用 `find_plecs_window()`。

    返回值：
        PIL.Image.Image（整窗画面，含标题栏与工具栏）。

    异常：
        WindowNotFoundError：找不到可用的 PLECS 窗口。
        CaptureError       ：窗口在，但拿不到有效画面（例如已最小化）。

    限制：全程不激活、不还原、不点击、不改变窗口状态。
    """

    _enable_dpi_awareness()

    info = get_window_info(hwnd)
    image, rendered = _capture_printwindow(info.hwnd, info.width, info.height)

    if _is_blank(image):
        fallback = _capture_screen_region(info.rect)

        if not _is_blank(fallback):
            image, rendered = fallback, True

    if _is_blank(image):
        raise CaptureError(
            "无法获取 PLECS 窗口画面（hwnd=%d，标题=%r，尺寸=%dx%d，"
            "最小化=%s，PrintWindow 返回=%s）。"
            "常见原因：窗口被最小化，或窗口内容完全不在屏幕上。"
            "本模块不会为了截图去还原/激活窗口，请先手动把 PLECS 窗口切到前台。"
            % (info.hwnd, info.title, info.width, info.height,
               "是" if info.minimized else "否",
               "成功" if rendered else "失败"))

    if output_path is not None:
        _save_image(image, output_path)

    return image


# ---------------------------------------------------------------------------
# CLI（只读检查；不提供任何「操作窗口」的选项）
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(
        description="识别当前已打开的 PLECS 窗口并截图（只读，不操作窗口）")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_PATH),
                        help="截图保存路径，默认 results/gui/plecs_current.png")
    parser.add_argument("--info-only", action="store_true",
                        help="只输出窗口信息，不截图")
    parser.add_argument("--list", action="store_true",
                        help="列出 PLECS 进程的全部顶层窗口（含不可见/最小化）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出窗口信息")

    args = parser.parse_args(argv)

    if args.list:
        windows = list_plecs_windows(include_hidden=True)

        print("PLECS 顶层窗口：%d 个" % len(windows))

        for info in windows:
            print("  - hwnd=%d 标题=%r PID=%d 进程=%s 尺寸=%dx%d 位置=(%d,%d) "
                  "可见=%s 最小化=%s"
                  % (info.hwnd, info.title, info.pid,
                     info.process_name or "(未知)", info.width, info.height,
                     info.left, info.top,
                     "是" if info.visible else "否",
                     "是" if info.minimized else "否"))

        return 0

    try:
        info = get_window_info()
    except WindowNotFoundError as error:
        print(str(error), file=sys.stderr)

        return 1

    if args.json:
        print(json.dumps(info.as_dict(), ensure_ascii=False, indent=2))
    else:
        print(info.describe())

    if args.info_only:
        return 0

    try:
        image = capture_window(args.output, hwnd=info.hwnd)
    except CaptureError as error:
        print(str(error), file=sys.stderr)

        return 2

    print("截图尺寸：%d × %d" % image.size)
    print("截图路径：%s" % Path(args.output).resolve())

    return 0


if __name__ == "__main__":                                        # pragma: no cover
    raise SystemExit(main())

