"""V8.3 功率级布局规范自测（独立脚本，直接 python 运行）。

覆盖：
  1. 朝向预设：L/R left、母线源 down+on、电压表 up、GND up；
  2. apply_orientation：只补空缺、尊重显式值；
  3. validate_layout：已验证的单相逆变功率回路 0 问题；
  4. Vdc flipped off → 报极性 error；
  5. L1 改 right → 报端口镜像 warning。
"""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.plecs import power_layout as PL  # noqa: E402

GOOD = ROOT / "results" / "TEST" / "单相逆变_功率回路.plecs"

FAILED = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global FAILED

    if condition:
        print("[通过] %s" % name)
    else:
        FAILED += 1
        print("[失败] %s  %s" % (name, detail))


def main() -> int:
    # 1) 朝向预设
    check("L 横向串接预设 = left",
          PL.orientation_for("Inductor", "series")[:2] == (180, "off"))
    check("R 横向串接预设 = left",
          PL.orientation_for("Resistor", "series")[:2] == (180, "off"))
    check("母线源预设 = down + on",
          PL.orientation_for("DCVoltageSource", "bus")[:2] == (90, "on"))
    check("电压表预设 = up + off",
          PL.orientation_for("Voltmeter", "measure")[:2] == (270, "off"))
    check("GND 预设 = up",
          PL.orientation_for("Ground", "reference")[:2] == (270, "off"))

    # 2) apply_orientation 只补空缺
    parts = [
        {"type": "Inductor", "name": "Lx", "role": "series"},
        {"type": "DCVoltageSource", "name": "Vx", "rotation": 0},
    ]
    PL.apply_orientation(parts)
    check("apply_orientation 补 L = 180", parts[0].get("rotation") == 180)
    check("apply_orientation 补 L flipped = off",
          parts[0].get("flipped") == "off")
    check("apply_orientation 不覆盖显式 rotation=0",
          parts[1].get("rotation") == 0)
    check("apply_orientation 补 V flipped = on",
          parts[1].get("flipped") == "on")
    check("role 不进 PartSpec", "role" not in parts[0])

    if not GOOD.is_file():
        check("已验收的单相逆变功率回路存在", False, str(GOOD))
        return 1

    # 3) 已知良好文件 0 问题
    findings = PL.validate_layout(GOOD)
    check("已验证功率回路布局 0 问题", not findings,
          PL.format_findings(findings))

    # 4/5) 构造两份反例
    text = GOOD.read_text(encoding="utf-8")
    tmpdir = tempfile.mkdtemp(prefix="v83_power_layout_")

    try:
        vdc_bad = Path(tmpdir) / "vdc_flipped_off.plecs"
        vdc_bad.write_text(
            re.sub(r"(Type\s+DCVoltageSource.*?Flipped\s+)on",
                   r"\1off", text, count=1, flags=re.S),
            encoding="utf-8")
        findings = PL.validate_layout(vdc_bad)
        check("Vdc flipped off 报极性 error",
              any(f.level == "error" and "Vdc" in f.message
                  and "flipped=on" in f.message for f in findings),
              PL.format_findings(findings))

        l1_bad = Path(tmpdir) / "l1_right.plecs"
        l1_bad.write_text(
            re.sub(r'(Name\s+"L1".*?Direction\s+)left',
                   r"\1right", text, count=1, flags=re.S),
            encoding="utf-8")
        findings = PL.validate_layout(l1_bad)
        check("L1 right 报端口镜像 warning",
              any(f.level == "warning" and "L1" in f.message
                  and "right" in f.message for f in findings),
              PL.format_findings(findings))

    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    print("")
    print("全部通过" if FAILED == 0 else "存在 %d 项失败" % FAILED)
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
