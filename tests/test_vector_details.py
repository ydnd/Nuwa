"""Offline native drawing regressions. Fixtures use a temporary directory."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pypdfium2 as pdf
from reportlab.pdfgen.canvas import Canvas

from paperword import Options
from paperword.engine import read_pages
from paperword.extract import render, encode
from paperword.model import Box, Cell, Grid, Line, Page, Token
from paperword.vector_details import recover


class PathDetails(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'drawing.pdf'

    def start(self):
        c = Canvas(str(self.path), pagesize=(480, 640))
        c.setFont('Helvetica', 12)
        c.drawString(48, 580, 'Example 2026')
        c.drawString(48, 160, 'Editable text 124.80')
        return c

    def read(self, goal='faithful'):
        return read_pages(self.path, Options(goal=goal, ocr='off'))[0]

    def test_repeated_bullets_are_tied_to_text(self):
        c = self.start()
        for y in (500, 455, 400):
            c.circle(60, y + 4, 2, fill=1, stroke=0)
        c.drawString(70, 500, 'First item')
        c.drawString(70, 455, 'Second item')
        c.save()
        page = self.read()
        self.assertEqual(len(page.pictures), 2)
        self.assertTrue(all(p.box.w < 8 for p in page.pictures))
        self.assertFalse(self.read('editable').pictures)
        self.assertIn('First item', [line.text for line in page.lines])

    def test_closed_outline_and_header_rule(self):
        c = self.start()
        c.line(40, 609, 433, 609)
        c.line(40, 430, 404, 430)
        c.line(40, 260, 404, 260)
        c.line(40, 260, 40, 430)
        c.line(404, 260, 404, 430)
        c.drawString(90, 400, 'Text in the box')
        c.save()
        p = self.read()
        self.assertCountEqual([i.kind for i in p.pictures], ['header-rule', 'vector-background'])
        self.assertIn('Text in the box', [line.text for line in p.lines])

    def test_paths_with_header_rule(self):
        c = self.start()
        c.line(40, 609, 433, 609)
        path = c.beginPath()
        path.moveTo(60, 430)
        for i in range(1, 71):
            path.lineTo(60 + 5*i, 430 + (i % 5)*8)
        c.drawPath(path)
        c.save()
        p = self.read()
        self.assertCountEqual([i.kind for i in p.pictures], ['header-rule', 'vector-background'])
        self.assertIn('Editable text 124.80', [line.text for line in p.lines])

    def test_writing_rules_alone_do_not_trigger_rasterization(self):
        c = self.start()
        for y in range(230, 501, 20):
            c.line(60, y, 414, y)
        c.save()
        with patch('paperword.extract.render', side_effect=AssertionError('unnecessary render')):
            self.assertFalse(self.read().pictures)

    def plot(self, populated=False):
        from types import SimpleNamespace
        c = self.start()
        c.rect(44, 250, 395, 200, fill=0, stroke=1)
        c.drawString(100, 405, '2019')
        c.save()
        page = Page(1, 480, 640)
        box = Box(100, 225, 126, 237)
        text = Token(box, '2019', 12)
        axis = Token(Box(68, 240, 78, 268), 'Volume', 11, rotated=True)
        rest = Token(Box(40, 430, 156, 442), 'Editable text', 12)
        page.lines = [Line(box,[text]), Line(axis.box,[axis]*4), Line(rest.box,[rest])]
        grid = Grid([100, 180, 310], [256, 280, 320], {(0,0):Cell(0,0)})
        if populated:
            grid.cells[0,0].tokens.append(text)
        page.tables = [grid]
        curves = [dict(pts=range(40), stroke=True, x0=102, x1=305, top=y,
                       bottom=y+25, width=203, height=25) for y in (256, 263)]
        pg = SimpleNamespace(curves=curves, rects=[dict(x0=44, x1=439, top=190, bottom=390,
            width=395, height=200)], images=[], rotation=0, cropbox=(0,0,480,640), mediabox=(0,0,480,640))
        with pdf.PdfDocument(self.path) as src:
            raster = src[0]
            try:
                recover(pg, page, raster, 180, render, encode)
            finally:
                raster.close()
        return page

    def test_chart_axes_and_live_labels(self):
        page = self.plot()
        self.assertEqual([l.text for l in page.labels], ['2019'])
        self.assertEqual([l.text for l in page.lines], ['Editable text'])
        self.assertFalse(page.tables)
        self.assertEqual(page.regions[0]['type'], 'axis-chart')

    def test_table_content_and_partial_recovery_block_replacement(self):
        self.assertTrue(self.plot(populated=True).tables)
        with patch('paperword.labels17.draw', return_value=True):
            page = self.plot()
            self.assertTrue(page.tables)
            self.assertFalse(page.pictures)
            self.assertEqual(len(page.lines), 3)

    def test_tracking_only_inside_tight_native_frame(self):
        from docx.oxml.ns import qn
        from paperword import writer
        text = '框内中文说明文字不会越过边界'
        lines = []
        for top in (90, 220, 480):
            tokens = [Token(Box(52+i*10,top,62+i*10,top+10),c,10) for i,c in enumerate(text)]
            lines.append(Line(tokens[0].box.union(tokens[-1].box), tokens))
        page = Page(1, 480, 640, lines=lines)
        page.regions.append(dict(type='vector-background', callout=[45,200,52+len(text)*10+3,400]))
        doc = writer.build([page])
        runs = [r for p in doc.paragraphs for r in p.runs if r.text==text]
        self.assertEqual(len(runs),3)
        self.assertEqual([r._r.rPr.find(qn('w:spacing')) is not None for r in runs], [False,True,False])
        self.assertEqual(runs[1]._r.rPr.find(qn('w:w')).get(qn('w:val')), '99')
