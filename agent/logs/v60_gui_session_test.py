"""V6.0 最小验证脚本：识别当前已打开的 PLECS 窗口并截图。

只做四件事（全部只读）：
    1. 枚举 PLECS 顶层窗口并打印（含不可见/最小化，便于排查）；
    2. `find_plecs_window()` + `get_window_info()` 输出真实窗口信息；
    3. `capture_window()` 截取当前画面并保存到 results/gui/plecs_current.png；
    4. 用 Pillow 回读截图，确认文件存在且可正常解码。

不做任何窗口操作：不激活、不还原、不点击、不切换模型；
不启动 PLECS、不打开 .plecs、不调用 RPC、不跑仿真。

用法：
    python agent/logs/v60_gui_session_test.py
    python agent/logs/v60_gui_session_test.py --output results/gui/custom.png
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image                                                  # noqa: E402

from agent.plecs import gui_session                                     # noqa: E402


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="V6.0 PLECS 窗口识别与截图验证")
    parser.add_argument("--output", default=str(gui_session.DEFAULT_OUTPUT_PATH),
                        help="截图保存路径，默认 results/gui/plecs_current.png")
    args = parser.parse_args(argv)

    output = Path(args.output)

    print("[1/4] 枚举 PLECS 顶层窗口（只读）")
    windows = gui_session.list_plecs_windows(include_hidden=True)
    print("      PLECS 顶层窗口：%d 个" % len(windows))

    for info in windows:
        print("      - hwnd=%d 标题=%r PID=%d 进程=%s 尺寸=%dx%d 位置=(%d,%d) "
              "可见=%s 最小化=%s"
              % (info.hwnd, info.title, info.pid, info.process_name or "(未知)",
                 info.width, info.height, info.left, info.top,
                 "是" if info.visible else "否",
                 "是" if info.minimized else "否"))

    print("[2/4] 查找可截图的 PLECS 主窗口")
    hwnd = gui_session.find_plecs_window()

    if hwnd is None:
        print("      ✗ 没有找到「可见且非最小化」的 PLECS 主窗口。")
        print("      按约定：不启动 PLECS、不还原/激活窗口，直接报告。")
        print("      请把 PLECS 主窗口恢复到正常显示后重跑本脚本。")

        return 1

    info = gui_session.get_window_info(hwnd)
    print("      ✓ 找到 PLECS 窗口 hwnd=%d" % info.hwnd)
    print("")

    for line in info.describe().splitlines():
        print("      " + line)

    print("")
    print("[3/4] 截取当前窗口画面 → %s" % output)

    try:
        image = gui_session.capture_window(output, hwnd=info.hwnd)
    except gui_session.CaptureError as error:
        print("      ✗ 截图失败：%s" % error)

        return 2

    print("      ✓ 截图尺寸：%d × %d，模式 %s" % (image.size + (image.mode,)))

    print("[4/4] 回读校验截图文件")

    if not output.is_file():
        print("      ✗ 文件不存在：%s" % output)

        return 2

    with Image.open(str(output)) as check:
        check.load()
        print("      ✓ 文件存在：%s" % output.resolve())
        print("      ✓ 可正常解码：格式=%s 尺寸=%dx%d 模式=%s 字节=%d"
              % (check.format, check.size[0], check.size[1], check.mode,
                 output.stat().st_size))

    return 0


if __name__ == "__main__":                                        # pragma: no cover
    raise SystemExit(main())
