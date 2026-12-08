"""临时探针：用 UIAutomation 读取 PLECS `Diagnostics` 窗口里的**完整**错误文本。

PLECS 的诊断窗口是 Qt 自绘（单个 `Qt51514QtPleximQWindowIcon`，没有子 HWND），
截图里元件名会被列宽截断，所以改走 UIAutomation 读控件 Name。只读操作。
"""

import sys

import win32com.client

sys.path.insert(0, "D:/PLECS/PLECS_AGENT")

from agent.plecs.gui_session import list_plecs_windows   # noqa: E402


CUIAUTOMATION = "{FF48DBA4-60EF-4201-AA87-54103EEF594E}"


def walk(element, walker, depth, out) -> None:
    try:
        name = (element.CurrentName or "").strip()
        kind = element.CurrentControlType
    except Exception:                       # 元素已失效
        return

    if name:
        out.append((depth, kind, name))

    try:
        child = walker.GetFirstChildElement(element)
    except Exception:
        return

    while child is not None:
        walk(child, walker, depth + 1, out)

        try:
            child = walker.GetNextSiblingElement(child)
        except Exception:
            break


def main() -> int:
    targets = [w for w in list_plecs_windows()
               if "Diagnostics" in (w.title or "")]

    if not targets:
        print("没有 Diagnostics 窗口：模型当前没有错误。")

        return 0

    automation = win32com.client.Dispatch(CUIAUTOMATION)
    walker = automation.RawViewWalker

    for window in targets:
        element = automation.ElementFromHandle(window.hwnd)
        out = []
        walk(element, walker, 0, out)
        print("=== %s：%d 个命名元素 ===" % (window.title, len(out)))

        for depth, kind, name in out:
            if len(name) > 3:
                print("  %s[%d] %s" % ("  " * depth, kind, name))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
