"""V3.3：把 simulate_model 前的多余空行收敛为 2 行（纯格式整理，无逻辑改动）。"""
PATH = r"D:\PLECS\PLECS_AGENT\server\mcp_server.py"

with open(PATH, "r", encoding="utf-8", newline="") as fh:
    text = fh.read()

crlf = "\r\n" in text
nl = "\r\n" if crlf else "\n"
print("原文件换行：", repr(nl))

anchor = '    return "\\n".join(lines)' + nl
tail = "# ==================================================" + nl + "# 3. 执行仿真并保存原始波形"

idx = text.index(anchor)
end = text.index(tail, idx)
old = text[idx:end]
new = anchor + nl + nl

print("原片段 repr：", repr(old))

if old != new:
    text = text[:idx] + new + text[end:]

    with open(PATH, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)

    print("已整理为：", repr(new))
else:
    print("无需修改")

