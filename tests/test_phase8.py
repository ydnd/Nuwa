import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile
from docx import Document
from docx.shared import Pt
from docx.enum.table import WD_ROW_HEIGHT_RULE
from reportlab.pdfgen.canvas import Canvas
from paperword.audit import difference,structure,printed_check,plain
from paperword.calibrate import calibrate
from paperword.model import Page
from paperword.reflow import reflow,same_other_sections,recover_space
from paperword.engine import Options,convert
from paperword.quantity import dark_consensus,ambiguous_neighbor
import numpy as np


def make_form(path,value='',height=None):
    doc=Document()
    table=doc.add_table(2,2)
    cell=table.cell(1,0)
    cell.width=Pt(45)
    if height:
        table.rows[1].height=Pt(height)
        table.rows[1].height_rule=WD_ROW_HEIGHT_RULE.EXACTLY
    cell.text=value
    doc.add_paragraph('after').paragraph_format.space_before=Pt(90)
    doc.save(path)


class Checks(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d=Path(temp.name)

    def test_amount(self):
        self.assertIn('8372.50',difference('金额 8372.50','金额837250')['check_values'])
        self.assertIn('-12',difference('-12','12')['check_values'])
        self.assertFalse(difference('甲乙１２','甲 乙12'))

    def test_deleted_char_or_row(self):
        f=self.d/'orig.pdf'
        can=Canvas(str(f))
        can.drawString(30,650,'total 312.50')
        can.drawString(30,600,'end')
        can.save()
        d=Document()
        d.add_paragraph('total 312.50')
        r=structure(d,f)
        self.assertEqual(r['issues'][0]['missing_count'],3)
        self.assertFalse(r['no_text_layer'])

    def test_overprinted_same_position_only(self):
        f=self.d/'orig.pdf'
        can=Canvas(str(f))
        for y in [650,650,610]:
            can.drawString(30,y,'abc')
        can.save()
        d=Document()
        d.add_paragraph('abc')
        r=structure(d,f)
        self.assertEqual(r['issues'][0]['missing_count'],3)

    def test_hidden_print(self):
        f=self.d/'invisible.pdf'
        can=Canvas(str(f))
        can.drawString(30,650,'visible')
        can.setFillColorRGB(1,1,1)
        can.drawString(30,600,'hidden')
        can.save()
        self.assertTrue(any('hidden' in r.get('text','') for r in printed_check(f)['issues']))

    def test_fixed_row(self):
        f=self.d/'a.docx'
        make_form(f,'非常长的货物名称必须完整显示',12)
        self.assertEqual(structure(Document(f))['issues'][0]['reason'],'fixed-row-risk')
        make_form(f,'非常长的货物名称必须完整显示')
        self.assertFalse(structure(Document(f))['issues'])

    def test_local_edit(self):
        a,b,c=[self.d/s for s in ('a.docx','b.docx','c.docx')]
        make_form(a)
        make_form(b,'超长设备名称带金额123.45')
        orig=b.read_bytes()
        result=reflow(b,c,baseline=a,local=True)
        self.assertGreater(result['adjusted'][1],0)
        self.assertEqual(plain(Document(b)._element.body),plain(Document(c)._element.body))
        self.assertEqual(orig,b.read_bytes())
        with self.assertRaises(ValueError):
            reflow(b,c,baseline=a,local=True)

    def test_local_overflow(self):
        a,b,c=[self.d/s for s in ('a.docx','b.docx','c.docx')]
        make_form(a)
        make_form(b,'多行'*100)
        self.assertTrue(reflow(b,c,baseline=a,local=True)['unchanged'])

    def test_other_sections(self):
        before=([1,2,1],['x','y','z'])
        self.assertTrue(same_other_sections(before,([1,1,1],['x','y','z']),2))
        self.assertFalse(same_other_sections(before,([1,1,1],['x','Y','z']),2))
        self.assertFalse(same_other_sections(before,([1,1,2],['x','y','z']),2))

    def test_pagination_join(self):
        a,b=Page(1,600,800),Page(2,600,800,absorbed=True)
        a.before_join=(Page(1,600,800),Page(2,600,800))
        class Session:
            build='fake'
            def pagination(self,doc,folder,expected):
                return expected==[(0,2)]
        _,r=calibrate('unused',[a,b],'document',Session(),quick=True)
        self.assertEqual(r['spans'],[(0,2)])
        self.assertEqual(r['renders'],0)

    def test_guard_decimal(self):
        a=np.zeros((55,90),dtype=bool)
        a[34:38,53:56]=True
        self.assertTrue(ambiguous_neighbor(a,36,13,14,28,np.where(a,25,255),0,True))

    def test_blank_never_recovered(self):
        blank=np.zeros((40,80),np.uint8)
        self.assertFalse(dark_consensus(blank,[('1',blank),('2',blank)]))

    def test_independent(self):
        src=self.d/'p.pdf'
        c=Canvas(str(src))
        c.drawString(30,600,'123.45')
        c.save()
        with patch('paperword.word.WordSession.__enter__',side_effect=AssertionError):
            data=convert(src,options=Options(audit=True))
        self.assertEqual(data['audit']['checked_pages'],1)
        self.assertNotIn('printed',data['audit'])

    def test_invalid(self):
        with self.assertRaises(ValueError):
            Options(workers=7)
        with self.assertRaises(ValueError):
            Options(quick=True,calibrate=True)

    def test_terminal_table_recovery(self):
        f=self.d/'terminal.docx'
        d=Document()
        d.add_paragraph('Title').paragraph_format.space_before=Pt(60)
        d.add_table(1,2)
        d.save(f)
        with ZipFile(f) as z:
            xml=z.read('word/document.xml')
        self.assertEqual(recover_space(xml,1,0)[1],36)

    def test_terminal_table_does_not_move_pictures(self):
        from docx.oxml import OxmlElement
        f=self.d/'terminal.docx'
        d=Document()
        d.add_paragraph().add_run()._r.append(OxmlElement('w:drawing'))
        d.add_paragraph('Title').paragraph_format.space_before=Pt(60)
        d.add_table(1,2)
        d.save(f)
        with ZipFile(f) as z:
            xml=z.read('word/document.xml')
        self.assertEqual(recover_space(xml,1,0)[1],0)

    def test_compatibility_fallback_does_not_count_twice(self):
        from docx.oxml import parse_xml
        xml=b'<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"><mc:AlternateContent><mc:Choice><w:t>price</w:t></mc:Choice><mc:Fallback><w:t>price</w:t></mc:Fallback></mc:AlternateContent></w:p>'
        self.assertEqual(plain(parse_xml(xml)).strip(),'price')

    def test_default_conversion_checks_structure(self):
        f=self.d/'source.pdf'
        c=Canvas(str(f))
        c.drawString(36,500,'Price 23.30')
        c.save()
        self.assertEqual(convert(f)['audit']['checked_pages'],1)

    def test_page_number_only(self):
        f=self.d/'orphan.pdf'
        c=Canvas(str(f))
        c.drawString(60,500,'body')
        c.showPage()
        c.drawString(220,40,'80')
        c.save()
        self.assertEqual(printed_check(f)['issues'],[dict(page=2,reason='isolated-folio')])

    def test_fill_and_stroke_is_opt_in_and_by_position(self):
        from paperword.engine import read_pages
        path=self.d/'stroke.pdf'
        c=Canvas(str(path))
        c.drawString(45,600,'ABC')
        p=c.beginText(45,440)
        p.setTextRenderMode(2)
        p.textOut('ABC')
        c.drawText(p)
        c.save()
        before=read_pages(path,Options())[0]
        after=read_pages(path,Options(stroke_bold=True))[0]
        self.assertEqual([l.text for l in before.lines],[l.text for l in after.lines])
        self.assertFalse(any(t.bold for l in before.lines for t in l.tokens))
        self.assertFalse(any(t.bold for t in after.lines[0].tokens))
        self.assertTrue(all(t.bold for t in after.lines[1].tokens))
