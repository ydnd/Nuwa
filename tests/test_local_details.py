"""Offline guards for the independent, high-fidelity path."""
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace as NS
from paperword import local_details as local
from paperword.model import Box,Token,Line,Page,Grid,Cell
from paperword.writer import build
from paperword.columns import column_leading
from docx.oxml.ns import qn


def glyph(value,x,y,size=11,font='Example'):
    box=Box(x,y,x+size,y+size)
    return Token(box,value,size,font)


def row(toks):
    box=toks[0].box
    for t in toks[1:]:box=box.union(t.box)
    return Line(box,toks)


def chars():
    items=[]
    for k in range(10):
        y=40+k*24
        for i,c in enumerate('数值应当保留在句中２０'):
            mark=c.isdecimal()
            top=y+(10 if mark else 0)
            items.append(dict(fontname='Digit' if mark else 'Han',text=c,
                x0=40+i*10,x1=50+i*10,width=10,size=10,top=top,bottom=top+10,
                matrix=(1,0,0,1,0,600-y-8-int(mark))))
    return items


class Baseline(TestCase):
    def test_dense_columns_can_obey_a_measured_pitch(self):
        groups=[[row([glyph('word',x,40+11*i,size=10)]) for i in range(60)]
                for x in (60,300)]
        page=Page(1,540,760,lines=groups[0]+groups[1],footer=row([glyph('4',250,709)]))
        layout={'end':120}
        self.assertAlmostEqual(column_leading(page,layout,groups),1.092)
        page.footer=row([glyph('4',250,735)])
        self.assertEqual(column_leading(page,layout,groups),1.14)
        page.footer=row([glyph('4',250,690)])
        self.assertEqual(column_leading(page,layout,groups),1.14)

    def test_no_compression_on_scanned_columns(self):
        groups=[[row([glyph('word',x,40+11*i,size=10)]) for i in range(60)]
                for x in (60,300)]
        page=Page(1,540,760,mode='scan',lines=groups[0]+groups[1],footer=row([glyph('4',250,709)]))
        self.assertEqual(column_leading(page,{'end':120,'scan':True},groups),1.14)

    def test_verify_ink_before_moving_numbers(self):
        original=chars()
        for shift,expected in [(0,20),(18,0)]:
            lookups={}
            def lookup(x,y,*args):
                idx=len(lookups);lookups[idx]=(x,y+shift)
                return idx
            def bbox(i):
                x,y=lookups[i]
                return x-2,y-4,x+2,y+4
            text=NS(get_index=lookup,get_charbox=bbox,close=lambda:None)
            raster=NS(get_height=lambda:600,get_textpage=lambda:text)
            with patch.object(local.pdf.raw,'FPDFText_GetUnicode',side_effect=lambda obj,i:ord('２０'[i%2])):
                rows,n=local.displaced_numbers(original,raster)
            self.assertEqual(n,expected)
            self.assertEqual(original[9]['top'],50)
            self.assertEqual(rows[9]['top'],40 if expected else 50)
            self.assertEqual([c['text'] for c in rows],[c['text'] for c in original])

    def test_same_line_is_insufficient(self):
        items=chars()
        for c in items:
            if c['text'].isdecimal() and c['top']>51:c['text']='A'
        self.assertEqual(local.displaced_numbers(items,NS(get_height=lambda:600))[1],0)

    def test_numeric_footer_has_single_owner(self):
        p=Page(1,400,600,lines=[row([glyph('正文',35,40)]),row([glyph('—',150,550),glyph('—',190,550)])],
               footer=row([glyph('３',170,560)]))
        local.numbered_page(p)
        self.assertEqual(p.footer.text,'—３—')
        self.assertEqual(len(p.lines),1)

    def test_unrelated_rule_is_not_a_folio(self):
        p=Page(1,400,600,lines=[row([glyph('—',150,550),glyph('—',190,550)])],
               footer=row([glyph('３',280,560)]))
        local.numbered_page(p)
        self.assertEqual(p.footer.text,'３')
        self.assertEqual(len(p.lines),1)


class Structure(TestCase):
    def grid(self):
        grid=Grid([30,130,230],[50,70,250],{})
        grid.cells[0,0]=Cell(0,0,across=2,tokens=[glyph('Table 1',35,52)])
        for col in (0,1):
            grid.cells[1,col]=Cell(1,col,tokens=[glyph(f'v{col}{i}',40+col*100,74+i*30) for i in range(6)])
        pg=NS(lines=[],rects=[dict(x0=x,x1=x+98,top=y,height=1) for x in (31,131) for y in range(100,240,30)])
        return pg,grid

    def test_common_separators_restore_native_rows(self):
        pg,grid=self.grid()
        fixed=local._split_data_rows(pg,grid)
        self.assertEqual(fixed.rows,7)
        self.assertEqual(fixed.cells[0,0].across,2)
        self.assertEqual(fixed.cells[4,1].text,'v13')
        self.assertEqual(grid.rows,2)
        table=build([Page(1,300,500,tables=[fixed])]).tables[0]
        self.assertEqual(table.cell(4,1).text,'v13')
        self.assertEqual(len(table.rows),7)

    def test_partial_or_empty_grid_does_not_split(self):
        pg,grid=self.grid()
        pg.rects=pg.rects[:5]
        self.assertIsNone(local._split_data_rows(pg,grid))
        pg,grid=self.grid()
        grid.cells[1,0].tokens.pop()
        self.assertIsNone(local._split_data_rows(pg,grid))

    def test_same_axis_can_hold_disjoint_labels(self):
        chars=[];tokens=[]
        for top,text in ((120,'Alpha'),(240,'Beta')):
            for i,c in enumerate(text):
                y=top-i*6
                tokens.append(Token(Box(44,y,54,y+6),c,6,'Arial',rotated=True))
                chars.append(dict(x0=44,top=y,matrix=(0,1,-1,0,44,y)))
        labels,owned=local._vertical(Page(1,250,350,lines=[row(tokens)]),chars)
        self.assertCountEqual([l.text for l in labels],['Alpha','Beta'])
        self.assertEqual(len(owned),9)
        doc=build([Page(1,250,350,labels=labels)])
        self.assertEqual(len(list(doc._element.body.iter(qn('w:txbxContent')))),2)

    def test_ordinary_duplicate_letters_do_not_trigger_math(self):
        tokens=[glyph('ii',30+i*8,40,font='CambriaMath') for i in range(10)]
        self.assertFalse(local._math_faces(Page(1,600,800,lines=[row(tokens)])))

    def test_ocr_must_not_be_reclassified(self):
        t=glyph('A',50,50);t.confidence=.9
        page=Page(1,600,800,lines=[row([t]) for i in range(8)])
        with patch.object(local,'_restore') as fn:
            local.restore(None,None,page,[],144,None,None)
            fn.assert_not_called()
