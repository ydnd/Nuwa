import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
from collections import Counter
from docx import Document
from docx.enum.table import WD_ROW_HEIGHT_RULE
from docx.shared import Pt
from docx.oxml.ns import qn
from paperword.repair import repair,restore,constraints,plain,_risks
from paperword.calibrate import style_variants,style_guards,Quality
from paperword.model import Page,Token,Line,Box,Grid,Cell
from paperword.writer import build


def form(value):
    d=Document()
    d.add_paragraph('这是用于测试采购文件中付款时间与材料完整性的资格要求表格，所有条款请以正式文本为准。')
    t=d.add_table(2,2)
    t.cell(0,0).text='项目一'
    t.cell(1,1).text=value
    return d


class Repair(unittest.TestCase):
    def test_growth_excludes_untouched_table_normalized_by_word(self):
        from paperword.reflow import edited_growth,groups,height
        empty,filled=form(''),form('长名称'*10)
        for doc in (empty,filled):
            doc.tables[0].cell(1,1).width=Pt(52)
            doc.add_table(1,1).cell(0,0).text='未改的附注'
        filled.tables[1].cell(0,0).paragraphs[0].paragraph_format.line_spacing=Pt(80)
        a,b=[next(groups(d)) for d in (empty,filled)]
        self.assertGreater(edited_growth(a,b),0)
        self.assertLess(edited_growth(a,b),height(b)-height(a)-50)

    def test_recover_amount_exactly(self):
        target=form('837.50')
        r=restore(target,form('8372.50'))
        self.assertEqual(r['restored'][0]['text'],'2')
        self.assertEqual(target.tables[0].cell(1,1).text,'8372.50')

    def test_missing_decimal(self):
        target=form('837250')
        restore(target,form('8372.50'))
        self.assertEqual(target.tables[0].cell(1,1).text,'8372.50')

    def test_empty_simple_cell(self):
        target=form('')
        restore(target,form('金额'))
        self.assertEqual(target.tables[0].cell(1,1).text,'金额')

    def test_rollback_other_edit_in_section(self):
        target=form('900元')
        target.tables[0].cell(0,0).text='项一'
        ref=form('100元')
        before=target._element.xml
        self.assertFalse(restore(target,ref)['restored'])
        self.assertEqual(before,target._element.xml)

    def test_changed_merge_or_structure(self):
        d=form('金额')
        d.tables[0].cell(0,0).merge(d.tables[0].cell(0,1))
        self.assertTrue(restore(d,form('金额5'))['skipped'])

    def test_soft_breaks_at_same_position(self):
        d=form('上行')
        d.tables[0].cell(1,1).add_paragraph('下行5')
        r=restore(d,form('上行\n下行50'))
        self.assertEqual(len(r['restored']),1)
        self.assertEqual(d.tables[0].cell(1,1).text,'上行\n下行50')

    def test_reject_shifted_line(self):
        d=form('上行下')
        d.tables[0].cell(1,1).add_paragraph('行5')
        r=restore(d,form('上行\n下行50'))
        self.assertFalse(r['restored'])

    def test_no_context(self):
        d=Document()
        d.add_paragraph('30')
        ref=Document()
        ref.add_paragraph('300')
        self.assertFalse(restore(d,ref)['restored'])

    def test_release_both_constraints_without_touching_text(self):
        d=form('项目' * 8)
        row=d.tables[0].rows[1]
        row.height_rule=WD_ROW_HEIGHT_RULE.EXACTLY
        row.height=Pt(12)
        c=row.cells[1]
        c.width=Pt(36)
        c.paragraphs[0].paragraph_format.line_spacing=Pt(2)
        before=plain(d._element.body)
        edits=constraints(d,True)
        self.assertEqual([x['reason'] for x in edits],['compressed-line','fixed-row'])
        self.assertEqual(before,plain(d._element.body))
        self.assertEqual(row.height_rule,WD_ROW_HEIGHT_RULE.AT_LEAST)
        self.assertFalse(constraints(d,True))

    def test_default_never_restores_and_no_overwrite(self):
        with TemporaryDirectory() as t:
            a,b,c=(Path(t)/(name+'.docx') for name in 'abc')
            form('837.50').save(a)
            form('8372.50').save(c)
            self.assertFalse(repair(a,b)['changed'])
            self.assertEqual(a.read_bytes(),b.read_bytes())
            with self.assertRaises(ValueError):
                repair(a,b,restore_from=c)
            out=a.with_name('restored.docx')
            self.assertTrue(repair(a,out,restore_from=c)['changed'])
            self.assertEqual(Document(out).tables[0].cell(1,1).text,'8372.50')
            self.assertEqual(Document(a).tables[0].cell(1,1).text,'837.50')

    def test_verification_rejects_new_missing_number(self):
        def r(key):
            return {'issues':[dict(reason='print-content-review',check_values={key:1})]}
        self.assertTrue(_risks(r('5.22'))-_risks(r('5.21')))


class Layout(unittest.TestCase):
    def test_shared_tokens_only_in_trial_copy(self):
        b=Box(20,20,35,32)
        words=[Token(b,str(i),12) for i in range(3)]
        p=Page(7,400,600,lines=[Line(b,words)],stroke_candidates=words)
        variants,_=style_variants([p],{})
        self.assertTrue(all(t.bold for t in variants[0].lines[0].tokens))
        self.assertFalse(any(t.bold for t in p.lines[0].tokens))
        p.absorbed=True
        self.assertFalse(style_variants([p],{})[0])

    def test_position_trial_keeps_merged_text(self):
        c=Cell(0,0,across=2,tokens=[Token(Box(40,24,52,36),'好',12)])
        g=Grid([20,80,120],[20,70],{(0,0):c})
        p=Page(9,400,600,tables=[g],try_cell_positions=True)
        variants,plans=style_variants([p],{})
        trial=build(variants,plans)
        self.assertEqual(variants[0].number,-9)
        self.assertEqual(trial.tables[0].cell(0,1).text,'好')
        self.assertEqual(next(trial._element.iter(qn('w:gridSpan'))).get(qn('w:val')),'2')

    def test_swapped_numbers_rejected_even_with_better_score(self):
        a,b=form('23'),form('32')
        q=Quality(1,.3,Counter('23'),.4)
        r=Quality(1,.2,Counter('23'),.3)
        self.assertTrue(style_guards([],a,b,None,{1:q},{1:r},{1:1}))

    def test_reject_overlap_and_neighbor_regression(self):
        a=form('23')
        p=Page(1,400,600)
        q=Quality(1,.3,Counter('23'),.4)
        r=Quality(1,.2,Counter('23'),.3)
        rendered=Mock(spans=[(0,1)])
        with patch('paperword.audit.printed_check',return_value={'issues':[dict(page=1,reason='overlapping-glyphs')]}):
            self.assertEqual(style_guards([p],a,a,rendered,{1:q},{1:r},{1:1}),[1])
        self.assertEqual(style_guards([p],a,a,rendered,{1:q,2:r},{1:r,2:q},{1:1}),[2])

if __name__=='__main__':
    unittest.main()
