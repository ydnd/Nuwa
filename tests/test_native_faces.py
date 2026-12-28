"""Regression tests for editable emphasis and false chart grids."""
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from docx import Document
from docx.oxml.ns import qn
from paperword import native_faces as faces,plot_layers as charts,writer
from paperword.model import Box,Cell,Grid,Line,Page,Token,Picture
import numpy as np


class FontEvidence(TestCase):
    def test_names(self):
        self.assertEqual(faces.face('GJKVFD+NimbusRomNo9L-Medi'),('Times New Roman',True,False))
        self.assertEqual(faces.face('NimbusRomNo9L-MediItal'),('Times New Roman',True,True))
        self.assertEqual(faces.face('NimbusRomNo9L-ReguItal'),('Times New Roman',False,True))
        self.assertTrue(faces.face('CMBX12')[1])
        self.assertTrue(faces.face('Arial-BoldItalicMT')[2])
        self.assertTrue(faces.face('CMTI10')[2])
        self.assertFalse(faces.face('Roboto-Medium')[1])
        self.assertFalse(faces.face('MediaSans-Regular')[1])
        self.assertFalse(faces.face('NimbusRomNo9L-Regu')[1])

    @staticmethod
    def make():
        pg=Page(1,550,700)
        chars=[]
        for y,sz,role,text in [(40,14,'Medi','A Budget'),(85,10,'Regu','This is the ordinary paragraph.'),
                             (110,10,'ReguItal','A readable italic section here.'),
                             (140,10,'Regu','Ordinary body without emphasis.')]:
            x=54
            tokens=[]
            for c in text:
                w=sz if y==40 and c==' ' else sz*.5
                tokens.append(Token(Box(x,y,x+w,y+sz),c,sz,'NimbusRomNo9L'))
                if c!=' ':chars.append(dict(text=c,x0=x,top=y,fontname='ABCDEF+NimbusRomNo9L-'+role))
                x+=w
            pg.lines.append(Line(Box(54,y,x,y+sz),tokens))
        return pg,chars

    def test_round_trip(self):
        page,chars=self.make()
        with patch.object(faces,'_sample',return_value=700):
            faces.restore(page,NS(get_textpage=lambda:NS(close=lambda:None)),chars)
        with TemporaryDirectory() as d:
            out=Path(d)/'headings.docx'
            writer.build([page]).save(out)
            doc=Document(out)
            title=next(p for p in doc.paragraphs if 'Budget' in p.text)
            self.assertEqual(title.text,'A\tBudget')
            self.assertEqual(title._p.xpath('w:pPr/w:outlineLvl/@w:val'),['0'])
            self.assertTrue(all(r.bold for r in title.runs))
            self.assertTrue(all(r.font.size.pt==14 for r in title.runs if r.text.strip()))
            body=next(p for p in doc.paragraphs if 'ordinary paragraph' in p.text)
            self.assertFalse(any(r.bold for r in body.runs if 'ordinary' in r.text))
            self.assertTrue(any(r.italic for p in doc.paragraphs for r in p.runs if 'readable' in r.text))

    def test_explicit_weight_is_required_for_ambiguous_medium(self):
        for weight,expected in [(500,False),(700,True)]:
            page,chars=self.make()
            for ch in chars:ch['fontname']='Example-Medium'
            with patch.object(faces,'_sample',return_value=weight):
                faces.restore(page,NS(get_textpage=lambda:NS(close=lambda:None)),chars)
            self.assertEqual(page.lines[0].tokens[0].bold,expected)

    def test_no_style_inference_from_scan(self):
        p,chars=self.make()
        p.mode='scan'
        faces.restore(p,None,chars)
        self.assertFalse(p.lines[0].tokens[0].bold)


def grid(x=60):
    g=Grid([x,x+60,x+120,x+180],[100+i*16 for i in range(9)],{})
    for i in range(g.rows):
        for j in range(g.cols):
            g.cells[i,j]=Cell(i,j)
    return g

class PlotTests(TestCase):
    def test_crossing_strokes_are_not_enough_to_erase_a_data_table(self):
        g=grid()
        p=Page(1,520,720,tables=[g])
        paths=[dict(x0=62,x1=228,top=109+i,bottom=192,width=166,height=83-i,pts=list(range(76)),
                    stroke=True) for i in (2,7)]
        src=NS(curves=paths,rects=[])
        self.assertEqual(charts.plan(src,p),('line-plots',[]))
        for c in g.cells.values():
            c.tokens=[Token(g.bounds(c),'USD',10)]
        self.assertIsNone(charts.plan(src,p))

    def test_repeated_filled_bars(self):
        g=grid()
        rects=[dict(width=15,height=4,top=102+i*12,x0=x,x1=x+15,fill=True,
                    non_stroking_color=x) for x in (77,92) for i in range(8)]
        src=NS(curves=[],rects=rects)
        self.assertTrue(charts._horizontal_series(src,g))
        g.cells[0,0].tokens=[Token(g.box,'Item',10)]
        self.assertFalse(charts._horizontal_series(src,g))

    def test_plain_photo_is_not_a_paper_colour(self):
        p=Page(1,520,720)
        layer=np.full((220,140,3),245,dtype=np.uint8)
        self.assertIsNone(charts.paper_colour(NS(rects=[]),p,layer))
        pg=NS(rects=[dict(width=520,height=720,fill=True)])
        self.assertEqual(charts.paper_colour(pg,p,layer),(245,245,245))
        layer[:]=150
        self.assertIsNone(charts.paper_colour(pg,p,layer))

    def test_tint_never_covers_the_series(self):
        p=Page(1,500,760)
        content=[Picture(Box(10,10,250,145),b'x'),Picture(Box(100,170,400,550),b'y')]
        fills=charts.fill_gaps(p,content,b'z')
        self.assertTrue(fills)
        self.assertTrue(all(x.box.overlap(y.box)==0 for x in fills for y in content))
        self.assertEqual(sum(x.box.w*x.box.h for x in content+fills),500*760)

    def test_two_label_rows_beside_a_tall_caption(self):
        labels=[Token(Box(5,99,30,115),'body',16)]
        for n,top in [('12%',100),('13%',108)]:
            labels.extend(Token(Box(x,top,x+3,top+6),ch,6) for x,ch in zip((70,73,76),n))
        groups=list(charts.plot_labels(labels,{}))
        self.assertCountEqual([line.text for line in groups],['body','12%','13%'])

    def test_vertical_label_uses_source_direction(self):
        tokens=[Token(Box(80,120-i*5,90,125-i*5),t,10) for i,t in enumerate('Price')]
        faces={(t.box.left,t.box.top):{'matrix':(0,1,-1,0,0,0)} for t in tokens}
        result=list(charts.plot_labels(tokens,faces))
        self.assertEqual([(l.text,l.axis_rotation) for l in result],[('Price',-90)])
        doc=writer.build([Page(1,500,720,labels=result)])
        self.assertIn('mso-layout-flow-alt:bottom-to-top',doc._element.xml)
        self.assertEqual(doc._element.xml.count('>Price<'),1)

    def test_numeric_subcolumns_use_editable_tab_stops(self):
        g=grid()
        for i in range(3):
            c=g.cells[i,0]
            c.tokens=[Token(Box(x,101+16*i,x+4,111+16*i),str(j),10,'Calibri')
                      for j,x in enumerate((64,84,104),1)]
        charts.align_columns(g)
        doc=writer.build([Page(1,500,720,tables=[g])])
        self.assertEqual(len(doc.tables),1)
        self.assertEqual(doc.tables[0].cell(0,0).text,'1\t2\t3')

    def test_chart_caption_icon_is_preserved_next_to_native_table(self):
        chart=grid();table=grid(270)
        chart.cells[1,2].pictures.append(Picture(Box(220,118,230,125),b'icon'))
        page=Page(1,520,720,tables=[chart,table])
        pg=NS(rects=[],curves=[dict(x0=62,x1=228,top=109+i,bottom=192,width=166,height=83-i,
                                   pts=list(range(76)),stroke=True) for i in (2,7)])
        self.assertIsNone(charts.plan(pg,page))
