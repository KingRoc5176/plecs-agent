"""V3.2：实验副本与原模型的结构化差异核对（只读）。"""
import difflib
import re

ORIG = r"D:\PLECS\projects\双向DCDC.plecs"
COPY = r"D:\PLECS\projects\双向DCDC_agent_v3_test.plecs"


def parse(path):
    stack = [[]]
    nodes = []
    for raw in open(path, encoding="utf-8"):
        s = raw.strip()
        if not s:
            continue
        if s.endswith("{"):
            stack.append([s[:-1].strip()])
        elif s == "}":
            if len(stack) > 1:
                stack.pop()
        else:
            m = re.match(r"^(\w+)\s+(.*)$", s)
            if m:
                stack[-1].append((m.group(1), m.group(2).strip()))
    return stack


def describe(path):
    """返回 (模型名, 顶层 Terminal 列表, 元件清单, 连线叶子)"""
    lines = open(path, encoding="utf-8").read().splitlines()
    name = [l for l in lines if l.startswith('  Name          base64')]
    terms = []
    for i, l in enumerate(lines):
        if l.rstrip() == "  Terminal {":
            terms.append((lines[i + 1].strip(), lines[i + 2].strip()))
    comps, leaves = [], []
    cur = None
    src = (None, None)
    depth = 0
    for i, l in enumerate(lines):
        s = l.strip()
        if s == "Component {":
            cur = {"line": i + 1}
        elif cur is not None:
            m = re.match(r'^Type\s+(\w+)$', s)
            if m and "type" not in cur:
                cur["type"] = m.group(1)
            m = re.match(r'^Name\s+"(.*)"$', s)
            if m and "name" not in cur:
                cur["name"] = m.group(1)
            if s == "}":
                comps.append(cur)
                cur = None
            else:
                m = re.match(r'^Variable\s+"(.*)"$', s)
                if m:
                    cur.setdefault("params", {})[m.group(1)] = None
                    cur["_last"] = m.group(1)
                m = re.match(r'^Value\s+"(.*)"$', s)
                if m and "params" in cur and cur.get("_last"):
                    cur["params"][cur["_last"]] = m.group(1)
                    cur["_last"] = None
    for i, l in enumerate(lines):
        s = l.strip()
        m = re.match(r'^SrcComponent\s+"(.*)"$', s)
        if m:
            src = (m.group(1), lines[i + 1].split()[1] if "SrcTerminal" in lines[i + 1] else "?")
        m = re.match(r'^DstComponent\s+"(.*)"$', s)
        if m:
            dst = (m.group(1), lines[i + 1].split()[1] if "DstTerminal" in lines[i + 1] else "?")
            leaves.append("%s:%s -> %s:%s" % (src[0], src[1], dst[0], dst[1]))
    return name, terms, comps, leaves


na, ta, ca, la = describe(ORIG)
nb, tb, cb, lb = describe(COPY)

print("原模型 Name 行 :", na)
print("副本 Name 行   :", nb)
print("原模型 Terminal:", ta)
print("副本 Terminal  :", tb)
print("元件数 原/副本 :", len(ca), "/", len(cb))
print("连线数 原/副本 :", len(la), "/", len(lb))
print()
print("=== 元件差异 ===")
sa = sorted("C|%s|%s|%s" % (c["type"], c.get("name", ""), sorted((c.get("params") or {}).items()))
            for c in ca)
sb = sorted("C|%s|%s|%s" % (c["type"], c.get("name", ""), sorted((c.get("params") or {}).items()))
            for c in cb)
print("\n".join(difflib.unified_diff(sa, sb, "orig", "copy", lineterm="", n=0)) or "(无差异)")
print()
print("=== 连线差异 ===")
print("\n".join(difflib.unified_diff(sorted(la), sorted(lb), "orig", "copy", lineterm="", n=0)) or "(无差异)")
print()
print("=== 副本中 Out1 / Out2 / Vm2 相关连线 ===")
for l in lb:
    if any(k in l for k in ("Out1", "Out2", "Vm2")):
        print("  ", l)
