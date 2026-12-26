from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from docx import Document
from reportlab.pdfgen.canvas import Canvas

from paperword.audit import plain,groups
from paperword.edit import editable,apply_edits
from paperword.extract import font_name,recover_fields
from paperword.model import Page,Box,Token,Grid,Cell,Line
from paperword.precision import fit,format_runs,revert,rejected_pages
from paperword.word import Printout
from paperword.writer import write_line,cell_text


def rule(x,y,w,h=.6,color=0):
    return dict(x0=x,top=y,x1=x+w,bottom=y+h,height=h,width=w,fill=True,
                non_stroking_color=color,stroke=False,object_type='rect')


def recover(page,tokens,rects):
    pg=SimpleNamespace(lines=[],rects=rects)
    recover_fields(pg,lambda r:Box(r['x0'],r['top'],r['x1'],r['bottom']),page,tokens)


class Fields(TestCase):
    def test_bytes(self):
        self.assertEqual(font_name(r"b'ABCDEE+\xcb\xce\xcc\xe5'"),'宋体')
        self.assertEqual(font_name(r"b'ABCDEE+\xb7\xc2\xcb\xce'"),'仿宋')
        self.assertEqual(font_name('ABC+SimHei'),'黑体')

    def test_only_empty_label(self):
        for occupied,col,expected in [(False,0,1),(True,0,0),(False,1,0)]:
            p=Page(1,600,800)
            tokens=[Token(Box(100,100,110,110),'：',10)]
            if occupied:
                tokens.append(Token(Box(115,100,125,110),'1',10))
            recover(p,tokens,[rule(110,110,54,color=col)]*2)
            self.assertEqual(sum(bool(t.field_fill) for t in tokens),expected)
            self.assertEqual(p.fields,expected)

    def test_percent_inside_one_cell(self):
        for x,y,count in [(110,130,1),(110,150,0),(80,130,0)]:
            p=Page(1,600,800)
            p.tables=[Grid([20,100,210],[80,150],{(0,j):Cell(0,j) for j in range(2)})]
            tokens=[Token(Box(x+41,y-10,x+51,y),'%',10)]
            recover(p,tokens,[rule(x,y,40)])
            self.assertEqual(p.fields,count)

    def test_spacing_after_date(self):
        tokens=[Token(Box(i*8,10,i*8+8,20),c,10) for i,c in enumerate('日      期：')]
        tokens.append(Token(Box(72,10,140,20),' ',10,field_fill='FFFFFF'))
        line=Line(Box(0,10,140,20),tokens)
        p=Document().add_paragraph()
        write_line(p,line,200)
        self.assertTrue(p.text.startswith('日\t期：'))
        self.assertTrue(p.runs[-1].underline)
        self.assertEqual(line.text,'日      期：')


class Fit(TestCase):
    def test_dense_cell_with_paragraph_indents(self):
        c=Cell(0,0)
        for i in range(5):
            indent=24 if i in (0,3) else 4
            c.tokens.append(Token(Box(indent,8+21*i,117,18+21*i),'采购要求及相关证明材料',10))
        result=[]
        for position in (False,True):
            cell=Document().add_table(rows=1,cols=1).cell(0,0)
            cell_text(cell.paragraphs[0],c,Box(0,0,120,106),tight=.95,flow=True,position=position)
            result.append(cell)
        self.assertEqual(len(result[0].paragraphs),1)
        self.assertEqual(len(result[1].paragraphs),5)
        self.assertEqual(result[0].text,result[1].text)
        self.assertGreater(result[1].paragraphs[0].paragraph_format.left_indent.pt,20)

    def test_pitch_errors_do_not_accumulate(self):
        s='项目采购报价明细表'
        src,out=SimpleNamespace(h=700),SimpleNamespace(h=700)
        with patch('paperword.precision.origins',side_effect=[[(10.5*i,600.) for i in range(len(s))],
                                                             [(10.8*i,599.5) for i in range(len(s))]]):
            dy,dx=fit(s,src,out)
        self.assertAlmostEqual(dy,.5)
        for i in range(len(s)):
            self.assertLess(abs(.3*i+sum(dx[:i])/20),.301)
        self.assertIsNone(fit('1,000.00',src,out))

    def test_edit_across_tracking(self):
        doc=Document()
        p=doc.add_paragraph('项目金额 12.30 元')
        p.runs[0].bold=True
        before=p.text
        info,par,nodes=next(editable(doc))
        format_runs(nodes,1,[0,-12,0,-12]+[0]*(len(before)-4))
        self.assertEqual(plain(par).strip(),before)
        self.assertTrue(all(r.bold for r in p.runs))
        expected='项目总金额 12.00 元'
        apply_edits(doc,[dict(key=info['key'],before=before,after=expected)])
        self.assertEqual(p.text,expected)

    def test_revert_one_section(self):
        def sample():
            d=Document()
            d.add_paragraph('原文')
            d.add_section()
            d.add_table(rows=1,cols=1).cell(0,0).text='表格'
            return d
        a,b=sample(),sample()
        b.paragraphs[0].runs[0].bold=True
        b.tables[0].cell(0,0).paragraphs[0].runs[0].bold=True
        revert(a,b,[Page(4,600,800),Page(8,600,800)],{4})
        self.assertFalse(b.paragraphs[0].runs[0].bold)
        self.assertTrue(b.tables[0].cell(0,0).paragraphs[0].runs[0].bold)
        self.assertEqual(len(list(groups(b))),2)

    def test_lost_decimal_rejected(self):
        with TemporaryDirectory() as t:
            def proof(text):
                file=Path(t)/(text+'.pdf')
                c=Canvas(str(file))
                c.drawString(80,600,'Total: '+text)
                c.save()
                return Printout(file,[(0,1)],'test')
            before,after=proof('199.00'),proof('19900')
            page=[Page(5,600,800)]
            self.assertEqual(rejected_pages(page,before,after,{5}),{5})
            self.assertFalse(rejected_pages(page,before,before,{5}))
