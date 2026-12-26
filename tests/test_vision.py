import unittest
from unittest.mock import patch,Mock
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from pathlib import Path
import numpy as np
from docx import Document
from docx.oxml.ns import qn
from lxml import etree as ET

from paperword.model import Page,Line,Token,Box
from paperword.ocr import LocalOCR
from paperword.vision import Region,matched_crop,recognize_formula
from paperword.scanlayout import arrange,protect_displays
from paperword.partial import eligible,crop,refit
from paperword.writer import build,tag
from paperword.word import Printout
from paperword.office import LibreOffice

class LocalRecognition(unittest.TestCase):
    def test_memo_isolation(self):
        a=np.zeros((8,20,3),np.uint8)
        engine=LocalOCR()
        engine.model=Mock(return_value=([[[[1,2]],'三',.99]],None))
        first=engine.read(a)
        first[0][1]='改'
        self.assertEqual(engine.read(a.copy())[0][1],'三')
        engine.read(a,False)
        a[0,0]=255
        engine.read(a)
        self.assertEqual((engine.calls,engine.hits),(3,1))
        self.assertFalse(LocalOCR().recent)
        for n in range(130):engine.remember(n,[])
        self.assertEqual(len(engine.recent),80)

    def test_batch_cells(self):
        a=np.zeros((12,30,3),np.uint8)
        b=a.copy()
        b[0,1]=1
        o=LocalOCR()
        o.model=SimpleNamespace(text_rec=Mock(return_value=([('甲',.97),('乙',.99)],None)))
        self.assertEqual([t for t,_ in o.read_cells([a,b,a])],['甲','乙','甲'])
        self.assertEqual([t for t,_ in o.read_cells([b,a])],['乙','甲'])
        self.assertEqual(o.model.text_rec.call_count,1)
        self.assertEqual(len(o.model.text_rec.call_args.args[0]),2)

    def test_formula_consensus(self):
        im=np.full((45,120),255,np.uint8)
        reader=Mock()
        reader.read.side_effect=[(r'x=\cfrac{a}{b}',.98,.78),(r'x=\frac{a}{b}',.99,.89)]
        xml,_,_=recognize_formula(im,11,reader)
        self.assertIsNotNone(ET.fromstring(xml).find(qn('m:f')))
        for tex in [r'x=\rho_0',r'x=\unsupported{y}',r'x=\mathrm{Int}',r'x=\frac{a}',r'Y']:
            reader=Mock()
            reader.read.return_value=(tex,.99,.82)
            self.assertIsNone(recognize_formula(im,10,reader))
        reader=Mock()
        reader.read.side_effect=[('x='+str(i),.99,.9) for i in range(4)]
        self.assertIsNone(recognize_formula(im,10,reader))

    def test_long_equation_punctuation(self):
        from paperword.scanmath16 import parse
        root=ET.fromstring(parse(r'\widetilde{\mathbf{z}}=g(\boldsymbol{\epsilon};\mathbf{x})',11))
        self.assertIsNotNone(root.find(qn('m:acc')))
        self.assertIn('ε;x',''.join(root.itertext()))

    def test_crop_rejects_ambiguous_art(self):
        page=Page(1,150,60,'scan')
        b=Box(27,10,95,28)
        im=np.full((60,150),255,np.uint8)
        im[12:25,30:89]=0
        im[15:24,116:123]=0
        region=Region('display',b,.96)
        self.assertEqual(matched_crop(page,im,[region],b).shape,(13,59))
        self.assertIsNone(matched_crop(page,im,[region,region],b))
        self.assertIsNone(matched_crop(page,im,[Region('image',b,.99)],b))

    def test_display_owns_isolated_upper_limit(self):
        from paperword.scanmath16 import restore_scan
        page=Page(1,200,100,'scan')
        im=np.full((100,200,3),255,np.uint8)
        im[10:35,60:139]=0
        b=Box(60,18,140,35)
        top=Box(75,10,80,16)
        row=Line(b,[Token(b,'a=xy',11)])
        page.lines=[Line(top,[Token(top,'T',9)]),row]
        got=(b'xml',r'x=\prod_{i=1}^T a_i',.99)
        with patch('paperword.scanmath16.candidates',return_value=[([row],b,'',im[:,:,0])]), \
             patch('paperword.vision.recognize_formula',return_value=got), \
             patch('paperword.scanmath16.model',side_effect=AssertionError('unneeded fallback')):
            restore_scan(page,im,[Region('display',b.union(top),.96)])
        self.assertEqual([l.equation for l in page.lines],[b'xml'])
        self.assertEqual(page.lines[0].box.top,10)

class Layout(unittest.TestCase):
    def test_gutter_and_fallback(self):
        p=Page(1,800,600,'scan')
        for i in range(10):
            for x,t in [(50,'左边正文'),(450,'右侧说明')]:
                b=Box(x,50+i*14,x+100,63+i*14)
                p.lines.append(Line(b,[Token(b,t,11)]))
        regs=[Region(kind,Box(50,250+n*20,300,270+n*20),.96)
              for n,kind in enumerate(['image']*4+['subtitle']*3)]
        self.assertIsNone(arrange(p,None,regs+[Region('table',regs[0].box,.9)],None))
        self.assertIsNone(arrange(p,None,regs+[Region('image',Box(100,20,660,100),.98)],None))
        p.regions.append(arrange(p,None,regs,None))
        doc=build([p])
        self.assertEqual([v.text for v in doc.paragraphs if v.text],['左边正文']*10+['右侧说明']*10)
        self.assertEqual(len(doc._element.xpath('//w:framePr')),20)
        self.assertFalse(eligible(doc))

    def test_protected_picture_requires_number(self):
        p=Page(1,500,600,'scan')
        im=np.full((600,500,3),200,np.uint8)
        b=Box(100,100,340,120)
        p.lines=[Line(b,[Token(b,'a=?",',10)])]
        regs=[Region('display',b,.96)]
        protect_displays(p,im,regs)
        self.assertFalse(p.pictures)
        regs.append(Region('number',Box(410,100,430,120),.98))
        protect_displays(p,im,regs)
        protect_displays(p,im,regs)
        self.assertEqual([v.kind for v in p.pictures],['math-block'])
        self.assertFalse(p.lines)
        self.assertEqual(p.review[0]['reason'],'formula-uncertain')

class LocalProof(unittest.TestCase):
    def test_fixed_frames_skip_noop_render(self):
        from paperword.efficient import fast_calibrate
        p=Page(1,600,800,regions=[dict(type='vision-frames')])
        office=Mock()
        office.render.return_value=SimpleNamespace(spans=[(0,1)],build='demo',lanes=1)
        with patch('paperword.efficient.evaluate',return_value=({1:Mock()},{1:dict(shift=5)})):
            _,stats=fast_calibrate(None,[p],Document(),office,None)
        self.assertEqual(stats['renders'],1)
        self.assertEqual(stats['corrected'],0)

    def test_closed_pipe_requires_valid_proof(self):
        for valid in [True,False]:
            office=LibreOffice()
            office.attempted=True
            office.helper=Mock()
            def stop():office.helper=None
            with patch.object(office,'_stop',side_effect=stop), \
                 patch.object(office,'_response',return_value='PWEXPORTED'), \
                 patch('paperword.office.spans_from_pdf',side_effect=None if valid else ValueError()), \
                 patch.object(office,'_run') as cli:
                office._export(Path('source.docx'),Path('proof.pdf'),1)
                self.assertFalse(office.attempted)
                self.assertEqual(cli.called,not valid)

    def test_dependencies(self):
        d=Document()
        sec=d.sections[0]
        self.assertTrue(eligible(d))
        field=tag('fldSimple',instr='PAGE')
        sec.footer.paragraphs[0]._p.append(field)
        self.assertFalse(eligible(d))
        sec._sectPr.append(tag('pgNumType',start=8))
        self.assertTrue(eligible(d))
        field.set(qn('w:instr'),'NUMPAGES')
        self.assertFalse(eligible(d))

    def test_crop_boundaries(self):
        for lo,hi in [(0,2),(1,4),(3,5)]:
            doc=Document()
            for i in range(5):
                if i:doc.add_section()
                doc.add_paragraph('sec'+str(i))
            with TemporaryDirectory() as t:
                dest=Path(t)/'part.docx'
                crop(doc,lo,hi,dest)
                part=Document(dest)
                self.assertEqual(len(part.sections),hi-lo)
                self.assertEqual([p.text for p in part.paragraphs if p.text],['sec'+str(i) for i in range(lo,hi)])

    def test_skip_stale_and_multiple_edits(self):
        office=SimpleNamespace(name='LibreOffice',build='tested')
        old=Printout(Path('unused'),[(i,i+1) for i in range(10)],'previous')
        with patch('paperword.edit.fit_after_edit',return_value='safe') as full:
            self.assertEqual(refit(None,None,None,office,None,None,old,[3]),'safe')
            office.build='previous'
            self.assertEqual(refit(None,None,None,office,None,None,old,[3,4]),'safe')
            self.assertEqual(full.call_count,2)

    def test_prepare_once_and_fallback(self):
        office=LibreOffice()
        def fail():
            office.attempted=True
            raise RuntimeError()
        with patch.object(office,'_connect',side_effect=fail) as connect:
            office.prepare()
            office.prepare()
        self.assertEqual(connect.call_count,1)
        self.assertEqual(office.fallback,'RuntimeError')

    def test_reconnect_bounded(self):
        office=LibreOffice()
        def connect():
            office.attempted=True
            office.helper=Mock()
        def stop():office.helper=None
        with patch.object(office,'_connect',side_effect=connect) as opened, \
             patch.object(office,'_stop',side_effect=stop), \
             patch.object(office,'_response',side_effect=RuntimeError), \
             patch.object(office,'_run') as cli:
            office._export(Path('test.docx'),Path('missing-proof.pdf'),1)
            self.assertEqual(opened.call_count,2)
            self.assertEqual(cli.call_count,1)
            self.assertEqual(office.restarts,1)
