"""Local PDFium + DOCX checks. No Office or external samples required."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np
import pypdfium2 as pdf
from docx import Document
from docx.oxml.ns import qn
from reportlab.pdfgen.canvas import Canvas

from paperword import convert, Options
from paperword.engine import read_pages
from paperword.extract import render
from paperword.model import Token, Box
from paperword.vector_background import regions, _font_for_light_text


class VectorBackground(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.file=self.root/'native.pdf'

    def draw(self, *, plain=False, full=False):
        c=Canvas(str(self.file),pagesize=(480,640))
        if not plain:
            c.setFillColorRGB(0,.2,.5)
            if full:
                c.rect(0,0,480,640,fill=1,stroke=0)
            else:
                c.rect(40,495,390,92,fill=1,stroke=0)
                c.setStrokeColorRGB(.1,.1,.1)
                for y in (300,280,260):
                    c.line(50,y,290,y)
        c.setFillColorRGB(1,1,1)
        c.setFont('Helvetica',18)
        c.drawString(65,538,'Section 1')
        c.drawString(120,604,'Margin')
        c.setFillColorRGB(0,0,0)
        c.drawString(50,390,'Visible number 8159.42')
        c.save()

    def parse(self, **settings):
        return read_pages(self.file,Options(ocr='off',**settings))[0]

    def test_reverse_text_and_writing_rules(self):
        self.draw()
        page=self.parse()
        panels=[p for p in page.pictures if p.kind=='vector-background']
        self.assertEqual(len(panels),4)
        self.assertTrue(all(p.box.w*p.box.h < page.width*page.height*.34 for p in panels))
        title=next(l for l in page.lines if 'Section' in l.text)
        self.assertTrue(all(t.color=='FFFFFF' for t in title.tokens if t.text.strip()))
        margin=next(l for l in page.lines if 'Margin' in l.text)
        self.assertTrue(all(t.color!='FFFFFF' for t in margin.tokens if t.text.strip()))
        # The underlying solid panel must not include a second copy of the title.
        pic=max(panels,key=lambda p:p.box.h)
        pixels=cv2.imdecode(np.frombuffer(pic.data,np.uint8),cv2.IMREAD_COLOR)
        self.assertLess(int(pixels[12:-12,12:-12].max()),180)

    def test_docx_body_stays_native(self):
        self.draw()
        out=self.root/'output.docx'
        convert(self.file,out,options=Options(ocr='off'))
        doc=Document(out)
        text=''.join(node.text or '' for node in doc._element.body.iter(qn('w:t')))
        self.assertEqual(text.count('Section 1'),1)
        self.assertEqual(text.count('8159.42'),1)
        anchors=list(doc._element.body.iter(qn('wp:anchor')))
        self.assertEqual(len(anchors),4)
        self.assertTrue(all(x.get('behindDoc')=='1' for x in anchors))
        self.assertEqual({p.name for p in self.root.iterdir()},{'native.pdf','output.docx'})

    def test_plain_and_flow_modes_unchanged(self):
        self.draw()
        self.assertFalse(any(p.kind=='vector-background' for p in self.parse(goal='editable').pictures))
        self.draw(plain=True)
        self.assertFalse(any(p.kind=='vector-background' for p in self.parse().pictures))

    def test_full_sheet_backdrop_not_embedded(self):
        self.draw(full=True)
        self.assertFalse(any(p.kind=='vector-background' for p in self.parse().pictures))
        self.assertFalse(regions(np.zeros((800,600,3),dtype=np.uint8),600,800))

    @patch('paperword.vector_background._windows_fonts', return_value={'calibri', 'opensans'})
    def test_fallback_only_for_missing_western_sans(self, _):
        token=Token(Box(5,8,24,20),'A',11,'Open Sans')
        self.assertEqual(_font_for_light_text(token),'Open Sans')
        token.font='UnavailableSans'
        self.assertEqual(_font_for_light_text(token),'Calibri')
        token.text='银'
        self.assertEqual(_font_for_light_text(token),'UnavailableSans')
        token.font='ExampleSerif'
        token.text='A'
        self.assertEqual(_font_for_light_text(token),'ExampleSerif')

    def test_one_swatch_for_the_whole_run(self):
        c=Canvas(str(self.file),pagesize=(480,640))
        c.setFillColorRGB(.1,.25,.7)
        c.rect(50,550,385,60,fill=1,stroke=0)
        c.drawString(40,490,'Total due 38,150.42')
        c.save()
        with patch('paperword.vector_background.glyph_color',return_value='1858A2') as lookup:
            page=self.parse()
        self.assertEqual({t.color for line in page.lines for t in line.tokens},{'1858A2'})
        self.assertEqual(lookup.call_count,1)

    def test_failed_background_does_not_hide_text(self):
        self.draw()
        with patch('paperword.vector_background.palette_for',side_effect=ValueError('fixture')):
            page=self.parse()
        self.assertFalse(any(p.kind=='vector-background' for p in page.pictures))
        self.assertTrue(any('底图' in s for s in page.warnings))
        line=next(l for l in page.lines if 'Section' in l.text)
        self.assertFalse(any(t.color=='FFFFFF' for t in line.tokens if t.text.strip()))

    def test_strict_restores_text_when_bitmap_fails(self):
        self.draw()
        with pdf.PdfDocument(self.file) as d:
            pg=d[0]
            try:
                first=render(pg,144)
                with patch.object(pg,'render',side_effect=RuntimeError('bitmap')):
                    with self.assertRaises(RuntimeError):render(pg,144,hide_text=True,strict_hide=True)
                self.assertTrue(np.array_equal(first,render(pg,144)))
            finally:pg.close()
