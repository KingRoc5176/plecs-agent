import sys
from pypdf import PdfReader

src = r"C:\Users\21567\Downloads\Powlicon-PL89032.pdf"
out = r"D:\PLECS_AGENT\server\_t_pl89032.txt"

r = PdfReader(src)
print("pages:", len(r.pages))
with open(out, "w", encoding="utf-8") as f:
    for i, p in enumerate(r.pages, 1):
        f.write("\n\n===== PAGE %d =====\n" % i)
        try:
            f.write(p.extract_text() or "")
        except Exception as e:
            f.write("[extract error: %s]" % e)
print("wrote", out)
