import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt
from pypdf import PdfWriter
from desktop.studio import Studio,digest,mark
from paperword import convert,Options
from paperword.edit import (apply_edits,editable,revise,checked_save,signature,
                            fit_after_edit,relax_rows)
from paperword.model import Box,Cell,Grid,Line,Page,Token
from paperword.money import value,verify_row,roles,review_rows,confirmed_triplet
from paperword.word import Printout
from paperword.writer import write_line

class Amounts(TestCase):
    def setUp(self):
        self.cols=roles(enumerate(['数量','单价（元）','小计（元）']))

    def test_units(self):
        cols=roles(enumerate(['规格','数量','单价（万元）','合价（元）']))
        self.assertTrue(verify_row(['2','0.50','￥10,000.00'],cols))
        self.assertFalse(verify_row(['2','50','￥10,000.00'],cols))
        self.assertIsNone(verify_row(['2','0.5?','10000'],cols))
        for s in ('','12,30','1.095.0','2026年','2.1%','1e5','-2','66000马'):
            self.assertIsNone(value(s))
        self.assertIsNone(roles(enumerate(['数量','单价（美元）','小计（元）'])))
        self.assertIsNone(roles(enumerate(['数量','单价','合计','金额'])))

    def test_consistent_split(self):
        reads=[[('10.0',.99)],[('75500.0',.97)],[('755000.0',.98)]]
        raw=[(1,'台10.075500.0'),(2,'755000.0')]
        self.assertEqual(confirmed_triplet(raw,'台',reads,self.cols),['10.0','75500.0','755000.0'])
        self.assertIsNone(confirmed_triplet(raw,'辆',reads,self.cols))
        self.assertIsNone(confirmed_triplet([(1,'10.075500.0')],'',reads,self.cols))
        self.assertIsNone(confirmed_triplet(raw+[(1,'888')],'台',reads,self.cols))
        reads[0].append(('1.0',.96))
        self.assertIsNone(confirmed_triplet(raw,'台',reads,self.cols))

    def test_mismatch_does_not_edit(self):
        p=Page(1,160,60,'scan')
        cells={}
        for i,row in enumerate([['数量','单价','金额'],['7','1100','77.00']]):
            for j,v in enumerate(row):
                cells[i,j]=Cell(i,j,tokens=[Token(Box(0,0,5,5),v,10)])
        g=Grid([0,40,100,160],[0,30,60],cells,'raster')
        review_rows(p,g)
        self.assertEqual(cells[1,1].text,'1100')
        self.assertEqual(p.review[0]['reason'],'amount-mismatch')
        self.assertIn('≠',mark(dict(key='1/T1/2/2/1/0',text='1100'),p.review)['risk'])
        self.assertFalse(mark(dict(key='1/T1/1/2/1/0',text='1100'),p.review)['risk'])

class Revision(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.source=self.root/'成稿.docx'
        d=Document()
        p=d.add_paragraph()
        p.add_run('总额').bold=True
        p.add_run('1100').italic=True
        p.add_run('元')
        t=d.add_table(3,2)
        t.cell(0,0).text='单价'
        t.cell(0,1).text='金额'
        t.cell(1,0).text=t.cell(1,1).text='1100'
        d.save(self.source)
        self.target=self.root/'修订.docx'
        self.items=[a for a,p,n in editable(d)]
        self.changes=[dict(key=self.items[3]['key'],before='1100',after='11.00')]

    def test_specific_cell(self):
        before=digest(self.source)
        revise(self.source,self.target,self.changes)
        d=Document(self.target)
        self.assertEqual(d.tables[0].cell(1,0).text,'11.00')
        self.assertEqual(d.tables[0].cell(1,1).text,'1100')
        self.assertEqual(digest(self.source),before)
        with self.assertRaises(ValueError):
            revise(self.source,self.target,self.changes)

    def test_format_and_blank(self):
        changes=[dict(key=self.items[0]['key'],before='总额1100元',after='总额11.00元'),
                 dict(key=self.items[-1]['key'],before='',after='备注')]
        revise(self.source,self.target,changes)
        d=Document(self.target)
        self.assertTrue(d.paragraphs[0].runs[0].bold)
        self.assertTrue(d.paragraphs[0].runs[1].italic)
        self.assertEqual(d.paragraphs[0].text,'总额11.00元')
        self.assertEqual(d.tables[0].cell(2,1).text,'备注')

    def test_reject_stale_and_duplicate(self):
        for changes in (self.changes*2,[],[dict(self.changes[0],before='12')],[dict(self.changes[0],after='a\nb')]):
            with self.assertRaises(ValueError):
                revise(self.source,self.target,changes)
            self.assertFalse(self.target.exists())

    def test_tab_stop_bound(self):
        p=Document().add_paragraph()
        for i in range(150):
            n=(i//2+1)*7+50
            write_line(p,Line(Box(0,0,n+5,9),[Token(Box(0,0,5,9),'甲',9),Token(Box(n,0,n+5,9),'乙',9)]),650)
        self.assertEqual(len(p.paragraph_format.tab_stops),64)
        self.assertEqual(p.text.count('\t'),150)
        self.assertEqual(p.text.count('乙'),150)

    def test_rollback_if_new_print_risk(self):
        from docx.enum.table import WD_ROW_HEIGHT_RULE
        d=Document(self.source)
        for r in d.tables[0].rows:
            r.height=Pt(30)
            r.height_rule=WD_ROW_HEIGHT_RULE.AT_LEAST
        apply_edits(d,self.changes)
        tmp=self.root/'raw.docx'
        checked_save(self.source,tmp,d)
        class Fake:
            def render(_,doc,folder,stem,sections):
                return Printout(Path(stem),[(0,2 if 'edited' in stem else 1)],'test')
        def checked(path,doc):
            return {'issues':[] if 'edited' in str(path) else [{'reason':'blank-glyphs'}]}
        with patch('paperword.edit.printed_check',side_effect=checked):
            proof,stats=fit_after_edit(self.source,tmp,self.target,Fake(),self.root)
        self.assertFalse(stats['selected'])
        self.assertEqual(stats['after'],[2])
        self.assertEqual(signature(Document(self.target)),signature(d))
        self.assertEqual(Document(self.target).tables[0].rows[1].height.pt,30)

    def test_no_office_edit_and_validation(self):
        src=self.root/'原件.pdf'
        pdf=PdfWriter()
        pdf.add_blank_page(210,290)
        pdf.write(src)
        meta=self.source.with_suffix('.json')
        meta.write_text(json.dumps(dict(source=src.name,output=self.source.name,source_hash=digest(src),
             output_hash=digest(self.source),pages=[dict(page=1,review=[],warnings=[])])),encoding='utf8')
        with ExitStack() as stack:
            s=Studio(src,self.source,meta,stack,render=False)
            page=s.request(dict(op='page',index=0))
            self.assertEqual(page['output'],'')
            self.assertTrue(Path(page['source']).exists())
            with TemporaryDirectory() as private,patch.dict('os.environ',PAPERWORD_SESSION_DIR=private):
                res=s.request(dict(op='save',changes=self.changes,index=0))
            self.assertNotEqual(res['docx'],str(self.source))
            self.assertEqual(res['items'][3]['text'],'11.00')
            Path(res['docx']).write_bytes(b'changed')
            with self.assertRaises(ValueError):
                s.request(dict(op='save',changes=self.changes,index=0))

    def test_proof_only_for_calibration(self):
        src=self.root/'empty.pdf'
        pdf=PdfWriter()
        pdf.add_blank_page(210,290)
        pdf.write(src)
        with self.assertRaises(ValueError):
            convert(src,self.target,options=Options(),proof_output=self.root/'print.pdf')
        self.assertFalse(self.target.exists())
