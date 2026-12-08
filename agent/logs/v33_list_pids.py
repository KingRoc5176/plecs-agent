"""V3.3：从模型文本中列出 Component 块名称与类型（只读）。"""
import re

PATH = r"D:\PLECS\projects\双向DCDC_agent_v3_test.plecs"

with open(PATH, "r", encoding="utf-8", errors="replace") as fh:
    text = fh.read()

# 逐个顶层括号块扫描，抓 Component 的 Name/Type
blocks = re.finditer(r"Component \{", text)
for m in blocks:
    depth = 0
    i = m.end() - 1
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    body = text[m.end():i]
    name = re.search(r'^\s*Name\s+"(.*)"', body, re.M)
    typ = re.search(r"^\s*Type\s+(\S+)", body, re.M)
    label = name.group(1) if name else "?"
    if typ and ("PID" in typ.group(1) or "PID" in label):
        print(f"NAME={label!r} TYPE={typ.group(1)}")
