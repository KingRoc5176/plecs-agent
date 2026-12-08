"""V3.2：在实验副本中为双向DCDC 增加第二个顶层输出 Out2（Vm2 母线电压）。

严格约束：
  * 只读原模型，绝不写回原文件；
  * 目标副本若已存在则直接退出，不覆盖；
  * 每处锚点必须唯一命中，否则整体放弃、不落盘。
"""
import base64
import hashlib
import os
import sys

SRC = r"D:\PLECS\projects\双向DCDC.plecs"
DST = r"D:\PLECS\projects\双向DCDC_agent_v3_test.plecs"
NEW_MODEL_NAME = "双向DCDC_agent_v3_test"

raw = open(SRC, "rb").read()
print("原模型 SHA256 :", hashlib.sha256(raw).hexdigest().upper())
print("原模型 字节数 :", len(raw))

text = raw.decode("utf-8")
nl = "\r\n" if "\r\n" in text else "\n"
print("换行符        :", repr(nl))

if os.path.exists(DST):
    print("目标副本已存在，拒绝覆盖：", DST)
    print("其 SHA256     :", hashlib.sha256(open(DST, "rb").read()).hexdigest().upper())
    sys.exit(1)

lines = text.splitlines(keepends=True)


def find(pattern, start=0):
    """返回唯一命中的行号（0 基），命中数 != 1 立即退出。"""
    hits = [i for i, l in enumerate(lines) if l.rstrip("\r\n") == pattern and i >= start]
    if len(hits) != 1:
        print("锚点命中数异常(%d)：%r" % (len(hits), pattern))
        sys.exit(1)
    return hits[0]


def must(cond, msg):
    if not cond:
        print("校验失败：", msg)
        sys.exit(1)


# ---------- 锚点 1：模型名（base64） ----------
i = find("  Name          base64 \"5Y+M5ZCRRENEQw==\"")
must(i == 1, "模型名不在第 2 行")
new_name_line = '  Name          base64 "%s"\r\n' % base64.b64encode(
    NEW_MODEL_NAME.encode("utf-8")).decode("ascii")
# 替换而非插入：避免出现两行 Name
lines[i] = new_name_line

# ---------- 锚点 2：顶层 Terminal{Output,Index 1} ----------
t0 = find("  Terminal {")
must(lines[t0 + 1].strip() == "Type          Output", "Terminal 之后不是 Type Output")
must(lines[t0 + 2].strip() == 'Index         "1"', "Terminal Index 不是 1")
must(lines[t0 + 3].rstrip("\r\n") == "  }", "Terminal 未在预期行闭合")
must(lines[t0 + 4].rstrip("\r\n") == "  Schematic {", "Schematic 未紧跟 Terminal")

term2 = [
    "  Terminal {\n",
    "    Type          Output\n",
    '    Index         "2"\n',
    "  }\n",
]

# ---------- 锚点 3：Out1 元件定义 ----------
o0 = find('      Name          "Out1"')
must(lines[o0 - 1].strip() == "Type          Output", "Out1 之前不是 Type Output")
# Out1 块从 "    Component {" 开始，到下一个 "    Component {" 或 "    Connection {" 结束
start = o0 - 2
must(lines[start].rstrip("\r\n") == "    Component {", "Out1 块起始行不是 Component {")
end = None
for k in range(start + 1, len(lines)):
    s = lines[k].rstrip("\r\n")
    if s in ("    Component {", "    Connection {"):
        end = k
        break
must(end is not None, "未找到 Out1 块结束位置")

out1_block = "".join(lines[start:end])
out2_block = out1_block.replace('Name          "Out1"', 'Name          "Out2"', 1)
out2_block = out2_block.replace('Position      [790, 330]', 'Position      [790, 485]', 1)
out2_block = out2_block.replace('Value         "1"', 'Value         "2"', 1)
must(out2_block.count('"Out2"') == 1 and 'Value         "2"' in out2_block,
     "Out2 块替换未生效")
must('Position      [790, 485]' in out2_block, "Out2 位置未替换")

# ---------- 锚点 4：Vm2:3 的信号连线（追加一条 Branch） ----------
v0 = find('      SrcComponent  "Vm2"')
must(lines[v0 - 1].strip() == "Type          Signal", "Vm2 连线不是 Signal 类型")
must(lines[v0 + 1].strip() == "SrcTerminal   3", "Vm2 连线不是 3 号端子（信号输出）")
# 该 Connection 的结束行：其后第一个 "    Connection {"/"    }"/"  }"
cend = None
for k in range(v0, len(lines)):
    if lines[k].rstrip("\r\n") in ("    Connection {", "    }", "  }"):
        cend = k
        break
must(cend is not None, "未找到 Vm2 连线结束位置")
must(lines[cend].rstrip("\r\n") == "    }", "Vm2 连线结束行不是 4 空格缩进的 }")

branch_out2 = [
    "      Branch {\n",
    "        Points        [715, 485]\n",
    '        DstComponent  "Out2"\n',
    "        DstTerminal   1\n",
    "      }\n",
]

# ---------- 组装（自下而上执行，避免行号偏移） ----------
edits = sorted([
    (cend, branch_out2, "Vm2:3 -> Out2:1 分支"),
    (end, [out2_block], "Out2 元件块"),
    (t0 + 4, term2, "顶层 Terminal{Output,Index 2}"),
], key=lambda x: x[0], reverse=True)

for pos, block, desc in edits:
    lines[pos:pos] = block
    print("已插入 @行%-6d %s" % (pos + 1, desc))
print("已替换 @行2   模型名 -> %s" % NEW_MODEL_NAME)

out = "".join(lines).encode("utf-8")

# 写法校验：必须仍是合法 UTF-8 且以原 DemoSignature 结尾
must(b"DemoSignature" in out, "输出缺少 DemoSignature")
with open(DST, "xb") as f:
    f.write(out)

print("-" * 60)
print("实验副本      :", DST)
print("副本 SHA256   :", hashlib.sha256(open(DST, "rb").read()).hexdigest().upper())
print("副本 字节数   :", os.path.getsize(DST))
print("原模型未改动  :", hashlib.sha256(open(SRC, "rb").read()).hexdigest().upper())
