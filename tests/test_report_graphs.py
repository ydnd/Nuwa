"""Chart labels, graphic masks and math structures must survive conservative rejection."""
from unittest import TestCase
from types import SimpleNamespace as NS
from docx.oxml.ns import qn
from docx import Document
from lxml import etree as ET
import numpy as np

from paperword import chart_data as data,slide_detail as detail,math_columns as equations
from paperword.model import Page,Box,Token
from paperword.engine import Options


class Series(TestCase):
    def setUp(self):
        self.rects=[]
        self.labels=[]
        for i,n in enumerate([4,2,-3,6,5]):
            x=50+i*40
            y=150-10*n
            self.rects.append(dict(x0=x,x1=x+20,width=20,height=abs(n*10),top=min(y,150),bottom=max(y,150),
                                   fill=True,non_stroking_color=(1,0,0)))
            top=y-10 if n>0 else y+2
            self.labels.extend([dict(x0=x+2,x1=x+18,text=str(n)+'%',top=top,bottom=top+8),
                                dict(x0=x+2,x1=x+18,text=str(2010+i),top=200,bottom=212)])

    def test_marks_and_sign(self):
        rows=data.series(self.rects,self.labels)
        self.assertEqual(rows[2],['2012','-3%'])
        self.assertEqual(len(rows),5)
        self.assertFalse(Options().chart_data)
        page=Page(1,600,760)
        doc=Document()
        doc.add_paragraph('source')
        self.assertEqual(data.append(doc,[page]),0)
        self.assertEqual(len(doc.sections),1)
        page.regions.append(dict(type='chart-values',values=rows))
        self.assertEqual(data.append(doc,[page]),5)
        self.assertEqual(doc.tables[0].cell(3,1).text,'-3%')
        self.assertEqual(len(doc.sections),2)

    def test_unreliable_scale(self):
        self.labels[2]['text']='22%'
        self.assertFalse(data.series(self.rects,self.labels))

    def test_sign_mismatch(self):
        self.labels[4]['text']='3%'
        self.assertFalse(data.series(self.rects,self.labels))

    def test_no_year_guess(self):
        self.labels[5]['text']='2014'
        self.assertFalse(data.series(self.rects,self.labels))

    def test_reject_interior_stack(self):
        r=self.rects[1].copy()
        r.update(top=123,bottom=130,height=7)
        self.assertFalse(data.series(self.rects+[r],self.labels))

    def test_ignore_uncertain_last_bar(self):
        self.labels.append(dict(self.labels[-2]))
        rows=data.series(self.rects,self.labels)
        self.assertEqual(len(rows),4)
        self.assertEqual(rows[-1][0],'2013')


class Layers(TestCase):
    def test_no_colour_or_unrelated_text_deleted(self):
        pg=NS(images=[dict(x0=15,x1=224,top=6,bottom=38,width=209,height=32)])
        p=Page(1,400,260)
        toks=[Token(Box(25+k*12,10,35+k*12,30),'H',19) for k in range(10)]
        layer=np.full((260,400,3),255,dtype=np.uint8)
        layer[16:28,27:145]=200
        layer[12:20,177:184]=[173,180,190]
        layer[10:18,191:195]=32
        origin=layer.copy()
        self.assertFalse(detail.shadow_mask(pg,p,toks,layer,origin))
        origin[15:27,25:144]=0
        self.assertEqual(detail.shadow_mask(pg,p,toks,layer,origin),1)
        self.assertEqual(int(layer[18,77,0]),255)
        self.assertEqual(layer[16,179].tolist(),[173,180,190])
        self.assertEqual(int(layer[14,192,0]),32)

    def test_vertical_rotation_must_be_confirmed(self):
        self.assertTrue(detail.is_quarter_turn(NS(chars=[dict(upright=False,matrix=(0,.39,-.39,0,0,0))])))
        self.assertFalse(detail.is_quarter_turn(NS(chars=[dict(upright=False,matrix=(.2,.9,-.9,.2,0,0))])))

    def test_centered_scripts(self):
        def t(x,c,size=10,y=100):
            return Token(Box(x,y-size,x+5,y),c,size,font='CMMI10' if c.isalpha() else 'CMR10',baseline=y)
        a=[t(30,'y'),t(36,'1',7,102),t(42,'='),t(50,'x'),t(56,'2',7,96)]
        tree=ET.fromstring(equations.structure(a,100,10,[]))
        for tag in ('sSub','sSup'):
            self.assertEqual(len(list(tree.iter(qn('m:'+tag)))),1)
        a[-1].text='(cid:308)'
        with self.assertRaises(ValueError):equations.structure(a,100,10,[])
