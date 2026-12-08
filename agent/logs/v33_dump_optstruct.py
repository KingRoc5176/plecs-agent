"""V3.3：导出官方帮助中 optStruct / SolverOpts 字段定义（只读）。"""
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


fid = cur.execute(
    "SELECT FileId FROM FileNameTable WHERE Name='scripting.html'").fetchone()[0]
lines = plain(blob(fid)).splitlines()
open(r"D:\PLECS\PLECS_AGENT\agent\logs\v33_scripting_full.txt",
     "w", encoding="utf-8").write("\n".join(lines))
print("总行数:", len(lines))
start = next(i for i, l in enumerate(lines) if l == "optStruct")
print("\n".join("%4d| %s" % (i, l) for i, l in enumerate(lines[start - 20:start + 130], start - 20)))
