import pymupdf

src = r"C:\Users\21567\Downloads\Powlicon-PL89032.pdf"
doc = pymupdf.open(src)
for pno in (1, 10, 13, 15):
    page = doc[pno - 1]
    pix = page.get_pixmap(dpi=300)
    out = r"D:\PLECS_AGENT\server\_t_ds_p%d.png" % pno
    pix.save(out)
    print(pno, pix.width, "x", pix.height, out)
