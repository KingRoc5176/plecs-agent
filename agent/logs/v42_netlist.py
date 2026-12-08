"""V4.2 只读网表提取：把 .plecs 文本里的 Component/Connection 解析成电气节点，
用于核实「R4 是否接在被调母线上」「电源/电池接在哪一侧」「半桥与 PWM 结构」。

只读磁盘文件，不连接 PLECS，不写入、不保存模型。
输出：agent/logs/v42_netlist.txt（UTF-8）。
"""

import base64
import re

MODEL = r"D:\PLECS\projects\双向DCDC_agent_v3_test.plecs"
OUT = r"D:\PLECS\PLECS_AGENT\agent\logs\v42_netlist.txt"


def decode(raw: str) -> str:
    m = re.match(r'^base64\s+"(.*)"$', raw.strip())
    if not m:
        return raw.strip().strip('"')
    try:
        return base64.b64decode(m.group(1)).decode("utf-8", "replace")
    except Exception:                                            # noqa: BLE001
        return raw.strip()


def collect(lines):
    comps = {}          # name -> {"type":..., "params": {...}}
    wires = []          # [(src, [(dst, term), ...])]
    signals = []

    i = 0
    n = len(lines)

    while i < n:
        line = lines[i].strip()

        if line == "Component {":
            depth, j = 0, i
            block = []
            while j < n:
                block.append(lines[j])
                depth += lines[j].count("{") - lines[j].count("}")
                if depth <= 0:
                    break
                j += 1
            ctype = name = None
            params = {}
            for k, bl in enumerate(block):
                s = bl.strip()
                if s.startswith("Type ") and ctype is None:
                    ctype = s[5:].strip().strip('"')
                elif s.startswith("Name ") and name is None:
                    name = decode(s[5:])
                elif s.startswith("Variable "):
                    var = s[9:].strip().strip('"')
                    val = ""
                    for nxt in block[k + 1:k + 3]:
                        if nxt.strip().startswith("Value "):
                            val = nxt.strip()[6:].strip().strip('"')
                            break
                    params[var] = val
            if name:
                comps[name] = {"type": ctype, "params": params}
            i = j + 1
            continue

        if line == "Connection {":
            depth, j = 0, i
            block = []
            while j < n:
                block.append(lines[j])
                depth += lines[j].count("{") - lines[j].count("}")
                if depth <= 0:
                    break
                j += 1
            ctype = src = ster = None
            dsts = []
            for bl in block:
                s = bl.strip()
                if s.startswith("Type "):
                    ctype = s[5:].strip().strip('"')
                elif s.startswith("SrcComponent "):
                    src = decode(s[13:])
                elif s.startswith("SrcTerminal "):
                    ster = int(float(s[12:].strip()))
                elif s.startswith("DstComponent "):
                    dsts.append([decode(s[13:]), None])
                elif s.startswith("DstTerminal ") and dsts:
                    dsts[-1][1] = int(float(s[12:].strip()))
            if src and ster is not None:
                if ctype == "Signal":
                    signals.append(((src, ster), [tuple(d) for d in dsts]))
                else:
                    wires.append(((src, ster), [tuple(d) for d in dsts]))
            i = j + 1
            continue

        i += 1

    return comps, wires, signals


class DSU:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def main() -> int:
    lines = open(MODEL, encoding="utf-8", errors="replace").read().splitlines()
    comps, wires, signals = collect(lines)

    dsu = DSU()
    for src, dsts in wires:
        dsu.find(src)
        for d in dsts:
            if d[1] is None:
                continue
            dsu.union(src, d)

    nets = {}
    for node in list(dsu.p):
        nets.setdefault(dsu.find(node), []).append(node)

    out = ["=== 元件清单（类型 / 关键参数） ==="]
    for name in sorted(comps):
        info = comps[name]
        keys = ("R", "C", "L", "V", "f", "Kp", "Ki", "Kd", "Operator", "Inputs",
                "Position", "PositiveTau", "Capacity", "R0", "R1", "tau1",
                "InitialCharge", "SOC", "NumberofSeriesCells")
        shown = {k: v for k, v in info["params"].items() if k in keys}
        out.append("  %-22s %-18s %s" % (name, info["type"], shown))

    out.append("")
    out.append("=== 电气节点（net: 端子列表） ===")
    ordered = sorted(nets.values(), key=lambda xs: -len(xs))
    for idx, members in enumerate(ordered, 1):
        members = sorted(set(members), key=lambda t: (str(t[0]), t[1]))
        out.append("  net%-2d (%d 端子): %s"
                   % (idx, len(members),
                      ", ".join("%s:%d" % m for m in members)))

    out.append("")
    out.append("=== 信号连接（Src -> Dst） ===")
    for src, dsts in signals:
        for d in dsts:
            out.append("  %-22s:%-2s -> %-22s:%-2s"
                       % (src[0], src[1], d[0], d[1] if d[1] is not None else "-"))

    open(OUT, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print("written", OUT, len(out), "lines;", len(comps), "components,",
          len(nets), "nets,", len(signals), "signals")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
