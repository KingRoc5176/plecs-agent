import difflib
import re
import sys

class Node:
    def __init__(self, name):
        self.name = name
        self.entries = []
        self.children = []

    def get(self, k):
        for e in self.entries:
            if e[0] == k:
                return e[1]
        return None


def parse(path):
    root = Node("root")
    stack = [root]
    for raw in open(path, encoding="utf-8"):
        s = raw.strip()
        if not s:
            continue
        if s.endswith("{"):
            n = Node(s[:-1].strip())
            stack[-1].children.append(n)
            stack.append(n)
        elif s == "}":
            if len(stack) > 1:
                stack.pop()
        else:
            m = re.match(r"^(\w+)\s+(.*)$", s)
            if m:
                stack[-1].entries.append((m.group(1), m.group(2).strip()))
            elif stack[-1].entries:
                k, v = stack[-1].entries[-1]
                stack[-1].entries[-1] = (k, v + " " + s)
    return root


def netlist(path):
    """返回与视图状态无关的电路结构描述行（元件类型/名称/参数 + 全部连接）"""
    root = parse(path)
    plecs = root.children[0]
    sch = [c for c in plecs.children if c.name == "Schematic"][0]
    out = []
    for c in sch.children:
        if c.name != "Component":
            continue
        typ = c.get("Type") or "?"
        name = (c.get("Name") or "?").strip('"')
        params = []
        for p in c.children:
            if p.name == "Parameter":
                params.append("%s=%s" % ((p.get("Variable") or "").strip('"'),
                                         (p.get("Value") or "").strip('"')))
        out.append("C|%s|%s|%s" % (typ, name, ",".join(params)))
    leaves = []

    def walk(node, src):
        s = node.get("SrcComponent")
        st = node.get("SrcTerminal")
        if s is not None:
            src = (s.strip('"'), (st or "?").strip())
        d = node.get("DstComponent")
        if d is not None:
            leaves.append((src, (d.strip('"'), (node.get("DstTerminal") or "?").strip())))
        for ch in node.children:
            if ch.name == "Branch":
                walk(ch, src)

    for c in sch.children:
        if c.name == "Connection":
            walk(c, (None, None))
    for src, dst in leaves:
        out.append("L|%s:%s|%s:%s" % (src[0], src[1], dst[0], dst[1]))
    return sorted(out)


a = r"D:\PLECS\projects\双向DCDC.plecs"
b = r"D:\PLECS\projects\双向DCD副本.plecs"
la, lb = netlist(a), netlist(b)
print("A 行数=%d  B 行数=%d" % (len(la), len(lb)))
diff = list(difflib.unified_diff(la, lb, "双向DCDC.plecs", "双向DCD副本.plecs", lineterm="", n=1))
if diff:
    print("### 结构差异 ###")
    print("\n".join(diff))
else:
    print("### 电路结构完全一致（元件/参数/连接逐行相同）###")
