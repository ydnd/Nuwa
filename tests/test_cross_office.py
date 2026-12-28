from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt

from paperword.engine import Options
from paperword.model import Page,Line,Box,Token
from paperword.calibrate import Quality
from paperword.cross_office import preference,consistent,CrossOffice
from paperword.evidence_layout import fixed_pitch
from paperword.office import marked_doc
from paperword.quality import assess
from paperword.writer import blocks
from desktop.worker import select_mode


def q(count=1,error=.3,text='104',colour=.05):
    return Quality(count,error,Counter(text),error,colour)


class Paired(TestCase):
    def test_cross_options(self):
        self.assertTrue(Options(cross=True).calibrate)
        self.assertFalse(Options().cross)
        for kw in ({'efficient':True},{'independent':True},{'quick':True}):
            with self.assertRaises(ValueError):Options(cross=True,**kw)

    def test_requires_two_proofs(self):
        self.assertIsNone(preference([q()],[q(error=.1)]))
        self.assertIsNone(preference([q(),q()],[q(),q()]))
        a=preference([q(),q()],[q(error=.15),q()])
        b=preference([q(),q()],[q(),q(error=.15)])
        self.assertIsNotNone(a)
        self.assertEqual(a,b)

    def test_secondary_can_veto(self):
        for bad in (q(count=2),q(text='10'),q(text='105'),q(colour=.75),q(error=.32)):
            self.assertIsNone(preference([q(),q()],[q(error=.10),bad]))

    def test_prefer_fewer_spills(self):
        base=[q(count=2),q()]
        self.assertLess(preference(base,[q(),q()]),preference(base,[q(count=2,error=.02),q(error=.03)]))

    def test_conflict_even_when_totals_match(self):
        data=dict(pages=[dict(page=i,mode='text') for i in (4,8,9)],audit={},
                  calibration=dict(disagreement=[4,8],spans=[(0,2),(2,3),(3,4)],
                                   secondary_spans=[(0,1),(1,3),(3,4)]))
        alerts=assess(data)['flagged']
        self.assertEqual({t['page'] for t in alerts},{4,8})
        self.assertTrue(all(t['issues']=={'overflow':1} for t in alerts))

    def test_section_marker_precedes_text(self):
        doc=Document()
        para=doc.add_paragraph('Leading content')
        para.paragraph_format.space_before=Pt(5)
        prior=doc._element.xml
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'printed.docx'
            marked_doc(doc,path,1)
            tags=[t.tag for t in Document(path).paragraphs[0]._p]
            self.assertEqual(tags[:4],[qn('w:'+s)for s in ('pPr','bookmarkStart','bookmarkEnd','r')])
        self.assertEqual(prior,doc._element.xml)

    def test_desktop_fallback(self):
        with patch.object(CrossOffice,'__enter__',side_effect=RuntimeError('missing')),ExitStack() as stack:
            self.assertEqual(select_mode('cross',stack),('local',None))
        for name,expected in [('Microsoft Word','efficient'),('LibreOffice','independent')]:
            app=NS(name=name)
            with patch.object(CrossOffice,'__enter__',return_value=NS(sessions=[app])),ExitStack() as stack:
                self.assertEqual(select_mode('cross',stack),(expected,app))


def sample(font):
    lines=[]
    for i in range(16):
        y=50+i*11
        tokens=[Token(Box(25+j*6,y,31+j*6,y+10),c,10,font)
                for j,c in enumerate(('GDP     1.0     2.1     3.0     4.0     '*2))]
        lines.append(Line(tokens[0].box.union(tokens[-1].box),tokens))
    return Page(1,520,780,lines=lines)


class FixedPitch(TestCase):
    def test_measured_fixed_width_rows(self):
        p=sample('CourierNewPSMT')
        before=[l.text for l in p.lines]
        fixed_pitch(p)
        self.assertEqual([l.text for l in p.lines],before)
        self.assertEqual(len(list(blocks(p))),len(p.lines))
        self.assertTrue(all(t.font=='Courier New' and t.measured_advance for l in p.lines for t in l.tokens))

    def test_do_not_touch_proportional_or_ocr_text(self):
        a=sample('Times New Roman')
        b=sample('Courier New')
        for l in b.lines:l.tokens[3].confidence=.9
        for page in (a,b):
            fixed_pitch(page)
            self.assertFalse(page.regions)
