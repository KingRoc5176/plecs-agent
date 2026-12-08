"""V3.3：在官方帮助(qch=SQLite)中检索 simulate 的 SolverOpts 文档（只读）。"""
import html
import re
import sqlite3
import zlib

QCH = r"file:D:\PLECS\onlinehelp\plecshelp.qch?mode=ro"
con = sqlite3.connect(QCH, uri=True)
cur = con.cursor()
print("表:", [r[0] for r in cur.execute(
    "SELECT name FROM sqlite_master WHERE type='table'").fetchall()])
print("页面数:", cur.execute("SELECT COUNT(*) FROM FileNameTable").fetchone()[0])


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


KEYS = ("StopTime", "SolverOpts", "SimulationScript", "plecs.simulate")
rows = cur.execute("SELECT FileId, Name, Title FROM FileNameTable").fetchall()
hits = []
for fid, name, title in rows:
    try:
        txt = plain(blob(fid))
    except Exception:
        continue
    if any(k in txt for k in KEYS):
        hits.append((name, title, txt))

print("命中页面数:", len(hits))
for name, title, txt in hits:
    print("#" * 72)
    print("PAGE:", name, "|", title)
    for i, line in enumerate(txt.splitlines()):
        if any(k in line for k in KEYS):
            lo = max(0, i - 3)
            print("  ...", " | ".join(txt.splitlines()[lo:i + 4]))
            break
