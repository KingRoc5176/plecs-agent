"""核实 S2/S3/S4/S5 的开关状态语义与接线，避免用"猜的"结论写报告。

只读：在 .plecs 文本里定位 S2/S3/S4/S5 出现的位置，打印周边上下文。
"""

from __future__ import annotations

import sys
from pathlib import Path

MODEL = Path("D:/PLECS/projects/双向DCDC_agent_v3_test.plecs")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                       # noqa: BLE001
            pass

    text = MODEL.read_text(encoding="utf-8", errors="replace")

    for name in ("S2", "S3", "S4", "S5"):
        print("=" * 70)
        print("关键词", name)

        start = 0
        hits = 0

        while True:
            pos = text.find(name, start)

            if pos < 0:
                break

            hits += 1
            ctx = text[max(0, pos - 120): pos + 160].replace("\n", " | ")
            print("  @%d: %s" % (pos, ctx))

            start = pos + len(name)

            if hits >= 4:
                break

    return 0


if __name__ == "__main__":
    raise SystemExit(main())


if __name__ == "__main__":
    raise SystemExit(main())
