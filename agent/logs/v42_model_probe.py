"""V4.2 只读探针：解析 .plecs 文本，列出元件与参数块，用于核实
「负载是否为高压侧等效负载」「电源/电池连接」「半桥开关与 PWM 关系」。

只读磁盘文件，不连接 PLECS、不写入、不保存模型。
输出写入 agent/logs/v42_model_probe.txt（UTF-8）。
"""

import base64
import re

MODEL = r"D:\PLECS\projects\双向DCDC_agent_v3_test.plecs"
OUT = r"D:\PLECS\PLECS_AGENT\agent\logs\v42_model_probe.txt"

KEYS = ("Resistor", "Capacitor", "Inductor", "Voltage Source", "Battery",
        "Li-ion", "Continuous PID", "FET", "MOSFET", "IGBT", "Diode")


def decode_name(raw: str) -> str:
    m = re.match(r'^base64\s+"(.*)"$', raw.strip())
    if not m:
        return raw.strip().strip('"')
    try:
        return base64.b64decode(m.group(1)).decode("utf-8", "replace")
    except Exception:                                            # noqa: BLE001
        return raw.strip()


def main() -> int:
    lines = open(MODEL, encoding="utf-8", errors="replace").read().splitlines()
    out = ["=== 元件（类型 + 名称） ==="]

    stack = []
    for idx, raw in enumerate(lines):
        line = raw.strip()
        m = re.match(r"^([A-Za-z][A-Za-z0-9_ ]*)\s*\{$", line)
        if m:
            stack.append((len(stack), m.group(1)))
            continue
        if line == "}":
            if stack:
                stack.pop()
            continue
        if line.startswith("Name ") and stack and stack[-1][0] == 3:
            out.append("  L%-5d %-24s %s"
                       % (idx + 1, stack[-1][1], decode_name(line[5:])))

    out.append("")
    out.append("=== 关键元件参数块 ===")
    for i, line in enumerate(lines):
        key = next((k for k in KEYS if k in line), None)
        if not key or not line.strip().endswith("{"):
            continue
        block = []
        for extra in lines[i + 1:i + 40]:
            block.append(extra.strip())
            if extra.strip() == "}":
                break
        joined = " ".join(b for b in block if b and b != "}")
        names = re.findall(r'Name\s+("[^"]*"|base64\s+"[^"]*")', joined)
        pretty = [decode_name(n) for n in names] or ["?"]
        out.append("  L%-5d %-22s %s" % (i + 1, key, pretty[0]))
        for token in re.findall(
                r'(?:^|\s)([A-Za-z_][A-Za-z0-9_]*)\s+(-?[\d.eE+-]+|"[^"]*")',
                joined):
            if token[0] == "Name":
                continue
            out.append("            %s = %s" % token)

    out.append("")
    out.append("=== 含 PWM / Comparator / 电源 / 电池 的行 ===")
    for i, line in enumerate(lines):
        if re.search(r"PWM|Comparator|Triangular|Battery|Li-ion|Source|Constant|"
                     r"Step|Sum|Gain|Manual Switch|Ammeter", line):
            out.append("  L%-5d %s" % (i + 1, line.strip()))

    open(OUT, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print("written", OUT, len(out), "lines")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
