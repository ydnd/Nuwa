"""Optional PDF Oxide front end for ordinary, unrotated text-only pages."""
from collections import Counter
from math import isfinite
from unicodedata import normalize

import pypdfium2 as pdf
from pdfminer.pdfinterp import PDFResourceManager
from pdfminer.pdftypes import resolve1


def counts(value):
    return Counter(c for c in normalize("NFKC",value) if not c.isspace() and c.isprintable())


class FastText:
    """Keep PDFMiner's font descent convention. Defer ambiguous geometry to the full parser."""
    def __init__(self,source):
        self.source=source
        self.document=None
        self.disabled=False
        self.resources=PDFResourceManager()

    def extract(self,pg,raster):
        if self.disabled or pg.rotation or pg.cropbox!=pg.mediabox or any(pg.cropbox[:2]):
            return
        raw=pdf.raw
        if next(raster.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE,raw.FPDF_PAGEOBJ_FORM,
                raw.FPDF_PAGEOBJ_PATH,raw.FPDF_PAGEOBJ_SHADING]),None) is not None:
            return
        if self.document is None:
            try:
                from pdf_oxide import PdfDocument
                self.document=PdfDocument(str(self.source))
            except Exception:
                self.disabled=True
                return
        try:
            return self._chars(pg,raster)
        except Exception:
            # This optional path must not turn a supported PDF into an error.
            return

    def _chars(self,pg,raster):
        fonts={}
        for ref in resolve1(pg.page_obj.resources["Font"]).values():
            font=self.resources.get_font(getattr(ref,"objid",None),resolve1(ref))
            if font.is_vertical():
                return
            descent=font.get_descent()
            if not -.65<=descent<=0 or fonts.get(font.fontname,descent)!=descent:
                return
            fonts[font.fontname]=descent
        chars=[]
        for ch in self.document.extract_chars(pg.page_number-1):
            name=ch.font_name
            text=ch.char
            size=round(ch.font_size,4)
            x=round(ch.origin_x,4)
            w=round(ch.advance_width,4)
            if (name not in fonts or ch.rotation_degrees or not .1<=size<=300 or
                    len(text)!=1 or text=="\ufffd" or w<=0 or not isfinite(x+w+ch.origin_y)):
                return
            bottom=pg.height-round(ch.origin_y,4)-size*fonts[name]
            top=bottom-size
            if x<-.01 or x+w>pg.width+.01 or top<-.01 or bottom>pg.height+.01:
                return
            chars.append(dict(text=text,x0=x,x1=x+w,top=top,bottom=bottom,doctop=top,
                size=size,upright=True,fontname=name,non_stroking_color=ch.color,matrix=(1,0,0,1,x,ch.origin_y)))
        if not chars:
            return
        tp=raster.get_textpage()
        try:
            ref=counts(tp.get_text_bounded())
        finally:
            tp.close()
        if not ref or ref!=counts("".join(c["text"] for c in chars)):
            return
        return chars
