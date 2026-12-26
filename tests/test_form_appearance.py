"""Synthetic form widgets and multi-line cells. No real documents or Office needed."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from PIL import Image
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from pypdf import PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                           NameObject, NumberObject, RectangleObject, TextStringObject)

from desktop.studio import Studio, digest
from paperword import convert, Options
from paperword.engine import read_pages
from paperword.extract import font_name
from paperword.model import Box, Cell, Grid, Page, Token
from paperword.writer import build


def widget(path, flags=4, angle=0, appearance=True, kind='/Sig'):
    writer=PdfWriter()
    page=writer.add_blank_page(300,420)
    page.cropbox=RectangleObject([20,10,280,410])
    if angle:page.rotate(angle)
    name=NameObject
    field=DictionaryObject({
        name('/Type'):name('/Annot'),name('/Subtype'):name('/Widget'),
        name('/T'):TextStringObject('test'),name('/FT'):name(kind),
        name('/F'):NumberObject(flags),name('/Rect'):RectangleObject([50,120,130,160])
    })
    if appearance:
        ap=DecodedStreamObject()
        ap.set_data(b'0 0 1 rg 10 5 30 15 re f')
        ap.update({name('/Type'):name('/XObject'),name('/Subtype'):name('/Form'),
                   name('/BBox'):RectangleObject([0,0,80,40]),name('/Resources'):DictionaryObject()})
        field[name('/AP')]=DictionaryObject({name('/N'):writer._add_object(ap)})
    ref=writer._add_object(field)
    page[name('/Annots')]=ArrayObject([ref])
    writer.root_object[name('/AcroForm')]=DictionaryObject({name('/Fields'):ArrayObject([ref])})
    writer.write(path)


class FormAppearance(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.f=Path(tmp.name)/'test.pdf'

    def test_visible_form_and_studio_original(self):
        import json
        widget(self.f)
        before=digest(self.f)
        out=self.f.with_suffix('.docx')
        data=convert(self.f,out)
        self.assertEqual(digest(self.f),before)
        pg=data['pages'][0]
        self.assertEqual([x['type'] for x in pg['images']],['signature-appearance'])
        self.assertEqual(pg['images'][0]['bbox'],[30,250,110,290])
        self.assertTrue(any('数字签名' in warning for warning in pg['warnings']))
        doc=Document(out)
        anchor,=doc._element.xpath('//wp:anchor')
        self.assertEqual(anchor.get('behindDoc'),'0')
        self.assertEqual([int(e.text) for e in doc._element.xpath('//wp:posOffset')],[30*12700,250*12700])
        data.update(source_hash=before,output_hash=digest(out))
        report=self.f.with_suffix('.json')
        report.write_text(json.dumps(data),encoding='utf8')
        with ExitStack() as stack:
            studio=Studio(self.f,out,report,stack,render=False)
            with Image.open(studio.page(0)['source']) as img:
                pixels=np.asarray(img.convert('RGB'))
                self.assertGreater(np.count_nonzero((pixels[:,:,2]>240)&(pixels[:,:,0]<10)),100)

    def test_rotated_crop_box(self):
        widget(self.f,angle=90)
        page=read_pages(self.f,Options())[0]
        self.assertEqual(len(page.pictures),1)
        self.assertEqual(page.pictures[0].box,Box(110,30,150,110))

    def test_hidden_blank_and_unrelated_widgets(self):
        for options in [dict(flags=2),dict(flags=32),dict(appearance=False),dict(kind='/Tx')]:
            with self.subTest(options=options):
                widget(self.f,**options)
                self.assertFalse(read_pages(self.f,Options())[0].pictures)

    def test_indented_cell_retains_left_aligned_terminal_punctuation(self):
        rows=[(60,280,'第一行缩进'),(40,280,'第二行正文'),(40,236,'第三行正文'),(40,50,'。')]
        c=Cell(0,0,across=2)
        for i,(x,x1,s) in enumerate(rows):
            c.tokens.append(Token(Box(x,25+i*17,x1,35+i*17),s,10))
        g=Grid([12,120,310],[10,180],{(0,0):c})
        doc=build([Page(1,340,210,tables=[g])])
        tc=doc.tables[0].cell(0,0)
        para,=tc.paragraphs
        self.assertEqual(para.text.splitlines(),[s for _,_,s in rows])
        self.assertEqual(para.alignment,WD_ALIGN_PARAGRAPH.LEFT)
        self.assertEqual(para.paragraph_format.left_indent.pt,26.5)
        self.assertEqual(para.paragraph_format.first_line_indent.pt,20)
        self.assertEqual(para.paragraph_format.line_spacing.pt,17)
        self.assertEqual(tc._tc.tcPr.find(qn('w:vAlign')).get(qn('w:val')),'top')
        self.assertEqual(font_name('ABCDEF+song'),'SimSun')
