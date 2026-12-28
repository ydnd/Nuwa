"""Guard chart packaging, uncertain mappings and content-aware selection."""
from unittest import TestCase
from types import SimpleNamespace as NS
from zipfile import ZipFile
from io import BytesIO
from collections import Counter
from lxml import etree as ET
from docx import Document
from paperword import chart_data,native_chart
from paperword.calibrate import Quality,better,failed_sections,chromatic_loss
from paperword.math_columns import canonical
from paperword.partition import row_tracks
from paperword.model import Token,Box,Grid,Cell,Page
from paperword.engine import Options
import numpy as np


class NativeSeriesTests(TestCase):
    def setUp(self):
        self.values=[['2021','1.5%'],['2022','-8%'],['2023','3.0%'],['2024','0.01%']]

    def test_native_workbook_and_cache(self):
        doc=Document()
        doc.add_paragraph('Title')
        for _ in range(2):native_chart.insert(doc,self.values)
        output=BytesIO()
        doc.save(output)
        with ZipFile(output) as z:
            self.assertFalse(z.testzip())
            for k in (1,2):
                ns={'c':native_chart.C}
                chart=ET.fromstring(z.read(f'word/charts/chart{k}.xml'))
                self.assertEqual(chart.xpath('//c:numRef/c:f/text()',namespaces=ns),['Data!$B$2:$B$5'])
                marks=chart.xpath('//c:numRef//c:v/text()',namespaces=ns)
                self.assertEqual(marks,['0.015','-0.08','0.03','0.0001'])
                link=ET.fromstring(z.read(f'word/charts/_rels/chart{k}.xml.rels'))[0]
                self.assertEqual(link.get('Target'),f'../embeddings/ChartData{k}.xlsx')
                self.assertNotIn('TargetMode',link.attrib)
                with ZipFile(BytesIO(z.read(f'word/embeddings/ChartData{k}.xlsx'))) as sheet:
                    self.assertEqual(len(sheet.namelist()),6)
                    cells=ET.fromstring(sheet.read('xl/worksheets/sheet1.xml'))
                    self.assertEqual(cells.xpath('//*[local-name()="v"]/text()'),marks)
                    self.assertFalse(cells.xpath('//*[local-name()="f"]'))

    def test_accept_only_checked_numeric_labels(self):
        for invalid in [['2023','=SUM(A1)'],['2022','3%'],['2023','NaN%'],['2023','1%<x>']]:
            vals=self.values.copy()
            vals[2]=invalid
            with self.assertRaises(ValueError):native_chart.checked(vals)

    def test_opt_in_and_skip_missing(self):
        self.assertFalse(Options().native_chart)
        doc=Document()
        doc.add_paragraph('Text')
        self.assertEqual(chart_data.append(doc,[Page(1,600,800)],native=True),0)
        self.assertEqual(len(doc.sections),1)


class ColourTests(TestCase):
    def test_failed_series_blocks_false_improvement(self):
        base=Quality(1,.3,Counter('100%'),.29,.04)
        trial=Quality(1,.1,Counter('100%'),.1,.64)
        self.assertFalse(better(base,trial))
        self.assertEqual(failed_sections({1:base},{1:trial},set()),[1])
        trial.colour_loss=.045
        self.assertTrue(better(base,trial))

    def test_missing_colour_is_not_an_empty_match(self):
        a=np.ones((3,4),np.float32)
        self.assertIsNone(chromatic_loss(None,None))
        self.assertEqual(chromatic_loss(a,None),1)
        self.assertEqual(chromatic_loss(a,a),0)


class RecoveryTests(TestCase):
    def test_split_only_when_header_data_align(self):
        def make():
            c={(1,j):Cell(1,j) for j in range(4)}
            for i in range(2,12):
                c[i,0]=Cell(i,0,across=4,tokens=[Token(Box(j*40+3,10*i,j*40+11,10*i+9),str(j),9)
                                                for j in range(4)])
            return Page(1,500,700,tables=[Grid([0,40,80,120,160],list(range(0,130,10)),c)])
        page=make()
        row_tracks(page)
        self.assertEqual([x.text for x in page.tables[0].row(3)],list('0123'))
        page=make()
        page.tables[0].cells[3,0].tokens[0].box=Box(30,30,47,39)
        row_tracks(page)
        self.assertEqual(len(page.tables[0].row(3)),1)

    def test_negated_relation_must_overlap(self):
        token=Token(Box(10,10,17,20),'(cid:54)',10,'CMSY10',baseline=19)
        eq=Token(Box(10,10,17,20),'=',10,'CMR10',baseline=19)
        self.assertEqual([v.text for v in canonical([token,eq])],['≠'])
        eq.box=Box(17,10,25,20)
        with self.assertRaises(ValueError):canonical([token,eq])
        token.font='Arial'
        self.assertEqual(canonical([token])[0].text,'(cid:54)')
