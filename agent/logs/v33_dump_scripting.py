"""V3.3：导出与 RPC/脚本相关的帮助页原文（只读）。"""
import html
import re
import sqlite3
import zlib

con = sqlite3.connect(r"file:D:\PLECS\onlinehelp\plecshelp.qch?mode=ro", uri=True)
cur = con.cursor()


def blob(fid):
    d = cur.execute("SELECT Data FROM FileDataTable WHERE Id=?", (fid,)).fetchone()[0]
    for f in (lambda x: zlib.decompress(x[4:], -15),
              lambda x: zlib.decompress(x),
              lambda x: zlib.decompress(x[4:])):
        try:
            return f(d)
        except Exception:
            pass
    return b""


def plain(b):
    s = b.decode("utf-8", "replace")
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", "\n", s)
    s = html.unescape(s)
    return "\n".join(l.strip() for l in s.splitlines() if l.strip())


names = [r for r in cur.execute(
    "SELECT FileId, Name, Title FROM FileNameTable").fetchall()
    if re.search(r"script|rpc|server|command|api", r[1], re.I)]
print("候选页面:", [(n, t) for _, n, t in names])
for fid, name, title in names:
    txt = plain(blob(fid))
    print("#" * 72)
    print("PAGE:", name, "|", title, "| 行数", len(txt.splitlines()))
    print(txt[:6000])
