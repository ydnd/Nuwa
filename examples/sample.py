"""Create a synthetic Chinese PDF with a raster price list and a native table."""
from io import BytesIO
from pathlib import Path


def fixture(path):
    """A reproducible mixed page with an image of a price list and two small raster icons."""
    import pypdfium2 as pdf
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    font="STSong-Light"

    def png(draw,size):
        f=BytesIO()
        s=Canvas(f,pagesize=size)
        draw(s)
        s.save()
        with pdf.PdfDocument(f.getvalue()) as doc:
            pg=doc[0]
            bm=pg.render(scale=3)
            image=bm.to_pil().copy()
            bm.close()
            pg.close()
        return ImageReader(image)

    def grid(s):
        for x in (8,158,248,348,448):
            s.line(x,8,x,168)
        for y in range(8,169,40):
            s.line(8,y,448,y)
        # PDFium substitutes the unembedded CID font differently across
        # Windows installations. Embed the same glyphs for OCR amounts.
        from reportlab.pdfbase.ttfonts import TTFont
        import reportlab
        vera = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
        pdfmetrics.registerFont(TTFont("SampleDigits", str(vera)))
        for i,row in enumerate([("设备名称","数量","单价","合计"),("网络设备","12","1250","15000"),
                                 ("服务器","3","8000","24000"),("投影仪","5","2000","10000")]):
            for x,text in zip((83,203,298,398),row):
                if text.isdecimal():
                    s.setFont("SampleDigits", 16)
                else:
                    s.setFont(font, 15)
                s.drawCentredString(x,143-40*i,text)

    def icon(s):
        s.setFillColorRGB(.08,.39,.45)
        s.roundRect(1,1,52,52,12,fill=1,stroke=0)
        s.setStrokeColorRGB(.98,.95,.67)
        s.setLineWidth(5)
        s.line(12,25,24,14)
        s.line(22,14,41,38)

    path.parent.mkdir(parents=True,exist_ok=True)
    s=Canvas(str(path),pagesize=(595,842),invariant=1)
    logo=png(icon,(54,54))
    s.drawImage(logo,71,721,54,54)
    s.setFont(font,22)
    s.drawString(147,742,"采购明细核对单")
    s.setFont(font,13)
    s.drawString(75,678,"下面是一张插入电子文档的表格截图，金额单位为元。")
    s.drawImage(png(grid,(456,176)),67,464,456,176)
    s.drawString(75,420,"以下是原生表格，右侧单元格内有一张图标。")
    for y in (260,325,390):
        s.line(75,y,515,y)
    for x in (75,345,515):
        s.line(x,260,x,390)
    s.drawString(90,353,"项目名称")
    s.drawString(360,353,"核对状态")
    s.drawString(90,289,"第一批设备")
    s.drawImage(logo,411,273,39,39)
    s.drawString(75,217,"请复核数量与单价后提交。")
    s.save()


def check_conversion(path):
    """Check the original table shapes and every numeric cell of the sample."""
    from docx import Document
    doc = Document(path)
    shapes = [(len(t.rows), len(t.columns)) for t in doc.tables]
    if shapes != [(4, 4), (2, 2)]:
        raise AssertionError(f"Expected a 4x4 OCR table and a 2x2 native table, got {shapes}")
    expected = [["12", "1250", "15000"], ["3", "8000", "24000"], ["5", "2000", "10000"]]
    actual = [[cell.text for cell in row.cells[1:]] for row in doc.tables[0].rows[1:]]
    if actual != expected:
        raise AssertionError(f"Sample OCR values differ: expected {expected}, got {actual}")
    print("Both sample tables and all nine numeric cells verified.")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path, default=Path("sample.pdf"))
    args = parser.parse_args()
    if args.output.suffix.lower() != ".pdf" or args.output.exists() or args.output.is_symlink():
        parser.error("Choose a new .pdf path")
    fixture(args.output)
    print(args.output)
