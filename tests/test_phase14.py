import unittest
from unittest.mock import Mock
from paperword import Options
from paperword.native14 import baseline_chars,tex_recover
from paperword.model import Page,Token,Box,Line
from paperword.columns import detect
from paperword.writer import build
from paperword.hybrid import needs_check,RoutedRecognition
from paperword.poster import plan
from desktop.studio import priority,next_review


class Digital(unittest.TestCase):
    def test_identical_baseline_only(self):
        def ch(text,top=20,base=700):
            return dict(text=text,matrix=(1,0,0,1,10,base),size=10,top=top,bottom=top+10)
        glyphs=[ch('文') for _ in range(5)]+[ch('F',26),ch('1',26,705),ch('2',23)]
        aligned=baseline_chars(glyphs)
        self.assertEqual([t['top'] for t in aligned[-3:]],[20,26,23])
        self.assertEqual(glyphs[5]['top'],26)
        self.assertEqual(aligned[5]['bottom'],30)
        self.assertEqual(baseline_chars(glyphs[1:]),glyphs[1:])

    def test_ot1_requires_matching_cmap(self):
        from pdfminer.psparser import LIT
        font='ABCDEF+CMR10'
        pdf=Mock()
        obj=Mock()
        pdf.page_obj.resources={'Font':{'F1':{'BaseFont':LIT(font),'ToUnicode':obj}}}
        chars=[dict(text=chr(i+0x6700),fontname=font) for i in [65,11,14,123]]
        page=Page(1,500,700)
        obj.get_data.return_value=b'other'
        self.assertEqual(tex_recover(pdf,chars,page),chars)
        obj.get_data.return_value=b'/TeX-Uni67-0 1 beginbfrange <00> <FF> <6700> endbfrange'
        self.assertEqual([c['text'] for c in tex_recover(pdf,chars,page)],['A','ff','ffi','–'])
        self.assertEqual(page.regions[0]['glyphs'],4)

    @staticmethod
    def page(columns=2):
        page=Page(1,600,760)
        for n in range(28):
            y=130+19*n
            row=[Token(Box(40+270*i,y,280+270*i,y+10),f'{i}分栏的正文和第{n}行的文字',10) for i in range(columns)]
            page.lines.append(Line(row[0].box.union(row[-1].box),row))
        return page

    def test_two_columns_are_independently_editable(self):
        p=self.page()
        layout=detect(p)
        self.assertEqual(layout['columns'],2)
        p.regions.append(layout)
        doc=build([p])
        table=doc.tables[0]
        for i in range(2):
            cell=table.cell(0,i)
            self.assertEqual([q.text for q in cell.paragraphs],[l.tokens[i].text for l in p.lines])
        table.cell(0,0).paragraphs[0].text='修订'
        self.assertEqual(table.cell(0,1).paragraphs[0].text,p.lines[0].tokens[1].text)

    def test_no_columns_on_forms_scans_and_single_column(self):
        self.assertIsNone(detect(self.page(1)))
        p=self.page()
        p.lines[1].tokens[0].confidence=.99
        self.assertIsNone(detect(p))
        p.lines[1].tokens[0].confidence=None
        p.lines[1].tokens[0].field_fill='eeeeee'
        self.assertIsNone(detect(p))

    def test_scale_large_page_without_mutation(self):
        p=self.page()
        self.assertFalse(plan(p))
        p.width=2030
        self.assertTrue(plan(p))
        doc=build([p])
        self.assertLessEqual(doc.sections[0].page_width.pt,1584)
        self.assertEqual(p.width,2030)
        self.assertCountEqual([q.text for q in doc.paragraphs if q.text],[t.text for l in p.lines for t in l.tokens])
        self.assertEqual(len(doc._element.xpath('//w:framePr')),56)


class Recognition(unittest.TestCase):
    def test_recheck_digit_and_confidence(self):
        for txt,c in [('５',1.),('￥',.99),('',1.),('短',.96),('abcde',float('nan')),('320.0',.99)]:
            self.assertTrue(needs_check(txt,c))
        self.assertFalse(needs_check('这一行是普通正文',.97))

    def test_order_and_counts(self):
        quick=Mock(return_value=([('一行普通正文',.99),('l00',.995),('低',.7)],2))
        full=Mock(return_value=([('100',.999),('底',.98)],3))
        routed=RoutedRecognition(quick,full)
        result,t=routed([1,2,3])
        full.assert_called_once_with([2,3],False)
        self.assertEqual((t,routed.total,routed.checked),(5,3,2))
        self.assertEqual([v[0] for v in result],['一行普通正文','100','底'])

    def test_failed_mini_batch_falls_back(self):
        full=Mock(return_value=([('a',1.),('b',1.)],2))
        route=RoutedRecognition(Mock(return_value=([],1)),full)
        self.assertEqual(route([1,2])[0],full.return_value[0])
        full.assert_called_once_with([1,2],False)

    def test_mutually_exclusive_options(self):
        for arg in ('cache','recognizer'):
            with self.assertRaises(ValueError):
                Options(fast_recognizer='tiny',**{arg:'other'})

    def test_next_priority_skips_routine(self):
        flag=dict(reason='number',confidence=.99)
        self.assertFalse(priority(flag))
        self.assertTrue(priority(dict(flag,confidence=.88)))
        self.assertTrue(priority(dict(flag,suggested='25')))
        self.assertTrue(priority(dict(reason='price-split')))
        self.assertEqual(next_review([{},dict(review=[flag]),dict(review=[dict(reason='stamp')])],0),2)
