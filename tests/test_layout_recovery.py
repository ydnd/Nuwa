"""Small deterministic tests for local layout recovery. No office installation required."""
from unittest import TestCase
from types import SimpleNamespace as NS
from docx.oxml.ns import qn
from paperword.layout_recovery import align_marks, _boundary, reserve_side, panel_plan, recover_column_words
from paperword.model import Token, Line, Page, Box, Cell, Grid
from paperword.writer import build
from paperword.native_zones import _boundaries

def marks(y,delta=7,size=10):
    def char(text,x,dy,sz=10):
        return dict(text=text,x0=x,x1=x+7,top=y+dy,bottom=y+dy+sz,upright=True,size=sz,
                    fontname='test',matrix=(1,0,0,1,x,600-y))
    return [char('文',i*10,0) for i in range(20)]+[char('２',205,delta,size)]

def grid(box,rows=6,cols=3,text='Data'):
    g=Grid([box.left+box.w*i/cols for i in range(cols+1)],
           [box.top+box.h*i/rows for i in range(rows+1)],{})
    for i in range(rows):
        for k in range(cols):g.cells[i,k]=Cell(i,k)
    if text:g.cells[0,0].tokens=[Token(g.bounds(g.cells[0,0]),text,10)]
    return g

def note(y,x=40):
    rect=Box(x,y,x+142,y+10)
    return Line(rect,[Token(rect,'These are editable side notes.',10,'Arial')])

def parallel():
    return Page(1,500,700,tables=[grid(Box(220,100,470,400))],
        lines=[note(32)]+[note(120+i*20) for i in range(9)]+[note(515)])

class Baselines(TestCase):
    def test_repeated_shift_is_corrected_without_mutating_input(self):
        rows=[c for i in range(8) for c in marks(50+i*18)]
        fixed,count=align_marks(rows)
        self.assertEqual(count,8)
        self.assertEqual(fixed[20]['top'],50)
        self.assertEqual(rows[20]['top'],57)
        self.assertEqual([x['text'] for x in rows],[x['text'] for x in fixed])

    def test_one_line_and_superscripts_do_not_trigger(self):
        for rows in ([c for i in range(8) for c in marks(50)], [c for i in range(8) for c in marks(50+i*18,size=6)],
                     [c for i in range(8) for c in marks(50+i*18,delta=2)]):
            self.assertEqual(align_marks(rows)[1],0)

class Spacing(TestCase):
    def test_context_requires_one_match_and_a_real_break(self):
        text,breaks=_boundaries('unusual spacing evidence')
        self.assertTrue(_boundary('unusualspacingX',7,-1,text,breaks))
        self.assertFalse(_boundary('unusualspacingX',7,-1,text*2,breaks))
        self.assertFalse(_boundary('unusualspacingX',7,-1,text,set()))

    def test_fragmented_line_is_not_split_inside_number(self):
        lines=[]
        for j in range(2):
            for i in range(12):
                text=f'Uniquephrase{j}{i:02d}requiresaccuratespacing'
                tokens=[];x=j*245+5
                for k,c in enumerate(text):
                    if k in (13,15,23,31):x+=2.8
                    top=i*14+40
                    tokens.append(Token(Box(x,top,x+4,top+10),c,10,'Arial'))
                    x+=4
                lines.append(Line(tokens[0].box.union(tokens[-1].box),tokens))
        page=Page(1,490,600,lines=lines)
        layout=dict(first=0,end=len(lines),columns=2,cuts=[245])
        raw='\n'.join(f'Uniquephrase{j} {i:02d} requires accurate spacing' for j in range(2) for i in range(12))
        raster=NS(get_textpage=lambda:NS(get_text_bounded=lambda:raw,close=lambda:None))
        recover_column_words(page,layout,raster,NS(chars=[]))
        self.assertIn('00 requires accurate spacing',lines[0].text)
        self.assertNotIn('0 0',lines[0].text)

class ParallelText(TestCase):
    def test_grid_survives_and_side_text_has_one_owner(self):
        p=parallel()
        reserve_side(p)
        self.assertEqual((len(p.labels),len(p.lines)),(9,2))
        doc=build([p])
        self.assertEqual(len(doc.tables),1)
        self.assertEqual(doc.tables[0].cell(0,0).text,'Data')
        text=''.join(n.text or '' for n in doc._element.iter(qn('w:t')))
        self.assertEqual(text.count('editable side notes.'),11)

    def test_reject_side_text_crossing_grid(self):
        for x in (130,219,250):
            p=parallel();p.lines[3]=note(160,x)
            reserve_side(p)
            self.assertFalse(p.labels)
            self.assertEqual(len(p.lines),11)

    def test_a_populated_grid_is_never_an_empty_plot(self):
        b=Box(30,160,230,340)
        right=Box(270,160,470,340)
        p=Page(1,500,700,tables=[grid(b,8,11),grid(right,8,11),grid(Box(20,30,450,110))])
        def rect(r):return dict(fill=True,x0=r.left,top=r.top,x1=r.right,bottom=r.bottom,width=r.w,height=r.h)
        pg=NS(rects=[rect(b),rect(right)],curves=[])
        self.assertIsNone(panel_plan(pg,p))
        for g in p.tables[:2]:g.cells[0,0].tokens.clear()
        kind,kept=panel_plan(pg,p)
        self.assertEqual(kind,'multipanel')
        self.assertEqual(kept,[p.tables[-1]])
