from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch

import numpy as np
from docx import Document
from pypdf import PdfWriter
from paperword import Options
from paperword.cli import main
from paperword.audit import difference
from paperword.office import spans_from_pdf,marked_doc
from paperword.refine import trailing_ink,split_cell_lines
from paperword.reread import check_prices
from paperword.model import Box,Cell,Grid,Page,Token


class ScanRetry(TestCase):
    def setUp(self):
        self.page=Page(1,120,60,'scan')
        self.area=Box(0,0,120,60)
        self.img=np.full((180,360,3),255,np.uint8)
        self.img[45:66,152:165]=0
        self.table=Grid([0,60,120],[0,60],{(0,c):Cell(0,c) for c in (0,1)},origin='raster')
        self.ocr=Mock()

    def trailing(self,text,alt=None):
        t=Token(Box(8,12,47,26),'空调制',11,confidence=.95)
        self.ocr.read_cells.return_value=[(text,.99),(alt or text,.98)]
        trailing_ink(self.ocr,self.img,self.area,[self.table],[t],self.page)
        return t.text

    def test_consensus_and_residual_required(self):
        self.assertEqual(self.trailing('空调制冷'),'空调制冷')
        self.assertEqual(self.page.review[0]['reason'],'cell-end-recovered')
        self.assertEqual(self.trailing('空调制≤'),'空调制≤')
        self.img[:]=255
        self.assertEqual(self.trailing('空调制冷'),'空调制')

    def test_no_new_amount_or_conflicting_letter(self):
        for text in ['空调制0','空调制一','空调制冷量','室内制冷']:
            self.assertEqual(self.trailing(text),'空调制')
        self.assertEqual(self.trailing('空调制冷','空调制玲'),'空调制')

    def split(self,right):
        self.ocr.read_cells.side_effect=[[('单价',.99),('123',.78)],[('单价',.96),(right,.99)]]
        words=[Token(Box(12,12,104,26),'单价123',12,confidence=.99)]
        split_cell_lines(self.ocr,self.img,self.area,[self.table],words,self.page)
        return [t.text for t in words]

    def test_border_retry(self):
        self.assertEqual(self.split('123'),['单价','123'])
        self.assertEqual(self.split('128'),['单价123'])
        self.assertEqual(self.page.review[-1]['reason'],'cross-cell-review')

    def price(self,original='10.25X东',amount='30.75',second='10.25'):
        g=Grid([0,40,80,120],[0,15,30,45,60],
               {(r,c):Cell(r,c) for r in range(4) for c in range(3)},origin='raster')
        words=[]
        for r,row in enumerate([('数量','单价（元）','总价'),('1','10.25','10.25'),('3',original,amount)]):
            for c,value in enumerate(row):
                box=Box(c*40+13,r*15+2,c*40+27,r*15+13)
                words.append(Token(box,value,9,confidence=.85 if value==original else .99))
        self.ocr.read_cells.return_value=[('10.25',.99),(second,.99)]
        check_prices(self.ocr,self.img,self.area,[g],words,self.page)
        return words[7].text

    def test_price_needs_independent_agreement(self):
        self.assertEqual(self.price(),'10.25')
        self.assertEqual(self.price(amount='30.70'),'10.25X东')
        self.assertEqual(self.price(second='1025'),'10.25X东')
        for orig in ['10.25元','10.25USD','10.25X元','1025','-10.25X东','10.25%']:
            self.assertEqual(self.price(orig),orig)


class IndependentProof(TestCase):
    def test_repeated_header_must_fit_before_footer(self):
        from paperword.tables import stitch
        from paperword.model import Line
        def sheet(n,ys,values):
            grid=Grid([20,80,160],ys,{})
            for i,value in enumerate(values):
                for j,word in enumerate((value,'项目')):
                    cell=grid.cells[i,j]=Cell(i,j)
                    cell.tokens=[Token(grid.bounds(cell),word,10)]
            return Page(n,200,300,tables=[grid],footer=Line(Box(90,277,108,289),[]))
        first=sheet(1,[30,60,250],['序号','2'])
        first.tables[0].repeat=1
        second=sheet(2,[30,150,265],['3','4'])
        stitch([first,second])
        self.assertFalse(second.absorbed)
        self.assertEqual(len(second.tables),1)

    def test_watermark_reclassified_only_with_repeated_evidence(self):
        from paperword.reread import diagonal_labels
        from paperword.extract import encode
        img=np.full((100,330,3),255,np.uint8)
        page=Page(1,330,100,mode='scan')
        for pos in (0,110,220):
            for i in range(10,90):
                img[i,pos+95-i:pos+100-i]=0
        words=[Token(Box(x,0,x+100,100),'水印',13,confidence=.99) for x in (0,110,220)]
        region=Box(0,0,330,100)
        diagonal_labels(img,region,[],words[:2],page,encode,[])
        self.assertFalse(page.pictures)
        diagonal_labels(img,region,[],words,page,encode,[])
        self.assertEqual(len(page.pictures),3)
        self.assertEqual(words,[])

    def test_markers_do_not_leak(self):
        doc=Document()
        doc.add_paragraph('示例')
        doc.add_section()
        doc.add_paragraph('第二页')
        initial=doc._element.xml
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'proof.docx'
            marked_doc(doc,path,2)
            self.assertIn('pwsec2',Document(path)._element.xml)
            self.assertEqual(doc._element.xml,initial)
            with self.assertRaises(ValueError):
                marked_doc(doc,path,3)
            self.assertEqual(doc._element.xml,initial)

    def test_spans_preserve_overflow(self):
        with TemporaryDirectory() as tmp:
            f=Path(tmp)/'proof.pdf'
            pdf=PdfWriter()
            for _ in range(3):
                pdf.add_blank_page(210,297)
            pdf.add_named_destination('pwsec1',0)
            pdf.write(f)
            with self.assertRaises(ValueError):
                spans_from_pdf(f,2)
            pdf.add_named_destination('pwsec2',2)
            pdf.write(f)
            self.assertEqual(spans_from_pdf(f,2),[(0,2),(2,3)])

    def test_mode_selection(self):
        self.assertTrue(Options(independent=True).calibrate)
        self.assertTrue(Options(efficient=True).calibrate)
        with self.assertRaises(ValueError):
            Options(efficient=True,independent=True)
        with self.assertRaises(SystemExit),redirect_stderr(StringIO()):
            main(['a.pdf','--calibrate','--independent'])

    def test_percentage_break(self):
        self.assertIsNone(difference('0.5 %','0.5%'))
        self.assertIsNone(difference('0.5%','0.5\n％'))
        self.assertTrue(difference('0.5%','0.5'))
        self.assertTrue(difference('0.5 %','5%'))

    def test_reject_changed_table_while_fast_calibrating(self):
        from paperword.efficient import fast_calibrate
        doc=Document()
        doc.add_table(rows=1,cols=2).cell(0,0).text='123'
        bad=Document()
        bad.add_table(rows=1,cols=2).cell(0,1).text='123'
        session=Mock()
        session.render.return_value=SimpleNamespace(spans=[(0,1)],build='demo',lanes=1)
        score=Mock()
        score.summary.return_value={}
        with patch('paperword.efficient.evaluate',return_value=({1:score},{1:{}})), \
             patch('paperword.efficient.better',return_value=True), \
             patch('paperword.efficient.build',return_value=bad):
            out,record=fast_calibrate(None,[Page(1,210,297)],doc,session,None)
        self.assertIs(out,doc)
        self.assertTrue(record['rollback'])
        self.assertEqual(record['corrected'],0)
