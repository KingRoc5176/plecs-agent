"""V3.3：定位官方帮助中 SolverOpts / 停止时间 的定义（只读）。"""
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


PATS = ("SolverOpts", "StopTime", "StartTime", "XML-RPC", "loglevel")
for fid, name, title in cur.execute(
        "SELECT FileId, Name, Title FROM FileNameTable").fetchall():
    if not (name or "").endswith((".html", ".htm")):
        continue
    try:
        txt = plain(blob(fid))
    except Exception:
        continue
    if not any(p in txt for p in PATS):
        continue
    lines = txt.splitlines()
    print("#" * 74)
    print("PAGE:", name, "|", title)
    for i, line in enumerate(lines):
        if any(p in line for p in ("SolverOpts", "StopTime")):
            print("  >>> 行", i)
            print("\n".join("      " + l for l in lines[max(0, i - 6):i + 14]))
            print()
