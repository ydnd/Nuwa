"""Local synthetic tests for faithful partial conversion and explicit editing."""
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from docx import Document
from docx.oxml.ns import qn
from paperword import arabic_tex as ar,tex_display as eq,native_zones as zones
from paperword.model import Box,Token,Grid,Cell,Line,Page
from paperword import writer
import numpy as np

def glyph(text,x,y=20,size=10,font='CMR10'):
    return Token(Box(x,y-size,x+4,y),text,size,font,baseline=y)

class Math(TestCase):
    def test_compound(self):
        # x = sum_{i=1}^N y / sqrt(sum_{i=1}^N z)
        def total(x,y,letter):
            return [glyph('(cid:80)',x,y-5,font='CMEX10'),glyph('N',x+5,y-4,7),
                    *[glyph(c,x+5+i*4,y+4,7) for i,c in enumerate('i=1')],glyph(letter,x+19,y)]
        seq=[glyph('x',1),glyph('=',7),*total(30,11,'y'),glyph('(cid:113)',20,20,font='CMEX10'),
             *total(24,31,'z')]
        rules=[dict(x0=20,x1=55,top=18,width=35),dict(x0=24,x1=55,top=20,width=31)]
        math=eq.node('oMath',*eq._parse(seq,20,10,rules))
        self.assertEqual(len(list(math.iter(qn('m:nary')))),2)
        self.assertEqual(len(list(math.iter(qn('m:rad')))),1)
        self.assertEqual(len(list(math.iter(qn('m:f')))),1)
        with self.assertRaises(ValueError):eq._parse(seq,20,10,rules[:1])
        with self.assertRaises(ValueError):eq._parse(seq,20,10,[rules[0],dict(rules[1],x0=31)])

    def test_unknown_math_does_not_invent_a_character(self):
        with self.assertRaises(ValueError):eq._run(glyph('(cid:92)',0,font='CMEX10'),10)
        with self.assertRaises(ValueError):eq._expression([glyph('a',1),glyph('z',50,16,7)],20,10)
        run=eq._run(glyph('T',0,font='MSBM10'),10)
        self.assertEqual(next(run.iter(qn('m:scr'))).get(qn('m:val')),'double-struck')
        self.assertEqual(next(run.iter(qn('m:t'))).text,'T')

    def test_both_sub_and_superscript(self):
        sub=eq._expression([glyph('A',10),glyph('k',14,16,7),glyph('i',14,23,7)],20,10)[0]
        self.assertEqual(sub.tag,qn('m:sSubSup'))
        self.assertEqual(sub.find('.//'+qn('m:sub')+'/'+qn('m:r')+'/'+qn('m:t')).text,'i')
        self.assertEqual(sub.find('.//'+qn('m:sup')+'/'+qn('m:r')+'/'+qn('m:t')).text,'k')

class Arabic(TestCase):
    def page(self):
        glyphs=[]
        for i,code in enumerate([75,65,75,65]):
            x=124-5*i
            for val,base in [(code,110)]+([(46,113)] if code==75 else []):
                glyphs.append(dict(fontname='ABCDEF+xnsh14',text=f'(cid:{val})',upright=True,
                    x0=x,x1=x+5,size=14,matrix=(1,0,0,1,0,700-base)))
        return NS(chars=glyphs+[dict(c,matrix=(1,0,0,1,0,c['matrix'][5]-28)) for c in glyphs],height=700)

    def test_logical_rtl_order_and_roundtrip(self):
        lines=ar.transcribe(self.page())
        self.assertEqual([l.text for l in lines],['بابا','بابا'])
        doc=writer.build([Page(1,480,700,labels=lines)])
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/'rtl.docx';doc.save(p)
            loaded=Document(p)
            for tag in ('w:bidi','w:rtl'):
                self.assertEqual(len(list(loaded._element.iter(qn(tag)))),2)
            self.assertEqual([t.text for t in loaded._element.iter(qn('w:t'))],['بابا','بابا'])

    def test_unsupported_or_unowned_mark_rejects_all(self):
        p=self.page();p.chars[1]['text']='(cid:999)'
        self.assertEqual(ar.transcribe(p),[])
        p=self.page();p.chars[1]['x0']=4;p.chars[1]['x1']=8
        self.assertEqual(ar.transcribe(p),[])
        self.assertEqual(ar.glyph(66,13,True),'لإ')
        self.assertEqual(ar.glyph(66,13,False),'لأ')
        self.assertEqual(ar.glyph(74,10),'ي')

class Regions(TestCase):
    def test_word_gaps(self):
        ts=[glyph(c,4*i+(2 if i>=5 else 0)) for i,c in enumerate('theseitems')]
        self.assertEqual(''.join(t.text for t in zones._space(ts,zones._boundaries('these items'))),'these items')
        self.assertEqual(''.join(t.text for t in zones._space(ts,zones._boundaries('theseitems'))),'theseitems')

    def test_empty_coordinate_grids_vs_data(self):
        pg=NS(rects=[],curves=[dict(stroke=True,pts=list(range(50)),width=130,height=70,
                   x0=i,x1=i+130,top=80,bottom=150) for i in (40,300)])
        tables=[Grid([x,x+45,x+90,x+135],[45,85,125,165],{(0,0):Cell(0,0)}) for x in (40,300)]
        p=Page(1,600,400,tables=tables)
        self.assertEqual(zones._painted_grid(pg,p),'chart-slide')
        tables[0].cells[0,0].tokens.append(glyph('Total',42))
        self.assertIsNone(zones._painted_grid(pg,p))

    def test_do_not_embed_a_full_page(self):
        self.assertFalse(zones._islands(np.zeros((300,200,3),dtype=np.uint8),Page(1,200,300),bytes))

    def test_rotation_and_scan_are_not_touched(self):
        with patch.object(zones,'_repair') as f:
            for p in [Page(1,600,800,mode='scan'),Page(1,600,800,rotation=90)]:
                p.lines=[Line(Box(0,0,1,1),[glyph('test',0)])]
                zones.recover(NS(),None,p,[],200,None,None)
            f.assert_not_called()
