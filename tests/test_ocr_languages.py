"""Offline tests. Never download a model or require local Office installations."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch, Mock
from io import BytesIO
from xml.etree import ElementTree
from docx.oxml.ns import qn
import numpy as np

from paperword import Options, languages
from paperword.ocr import CheckRotation, LocalOCR, vertical_script
from paperword.model import Box, Token, Page
from paperword.scanlayout import vertical_page
from paperword.writer import build, width, run_properties


class LanguageTests(TestCase):
    def test_profiles_and_conflicts(self):
        self.assertEqual(Options().ocr_language, 'zh')
        self.assertIsNone(LocalOCR().recognizer)
        for key in languages.MODELS:
            self.assertEqual(Options(ocr_language=key).ocr_language, key)
            for custom in ['recognizer', 'fast_recognizer']:
                with self.assertRaises(ValueError):
                    Options(ocr_language=key, **{custom:'other.onnx'})
        with self.assertRaises(ValueError):
            Options(ocr_language='unexpected')

    def test_missing_or_damaged_weight_is_not_used(self):
        with TemporaryDirectory() as folder:
            d=Path(folder)
            for code,(name,_) in languages.MODELS.items():
                with self.assertRaises(FileNotFoundError):
                    languages.profile(code,d)
                path=d/name
                path.write_bytes(b'incomplete')
                with self.assertRaisesRegex(ValueError,name):
                    languages.profile(code,d)
                with patch('urllib.request.urlopen',return_value=BytesIO(b'truncated')):
                    with self.assertRaises(ValueError):
                        languages.install(code,d)
                self.assertEqual(path.read_bytes(),b'incomplete')

    def test_setup_and_cache_isolation(self):
        with TemporaryDirectory() as folder, patch('paperword.vision.root',return_value=Path(folder)):
            d=Path(folder)
            cache=set()
            for code,(name,_) in languages.MODELS.items():
                data=code.encode()
                digest=sha256(data).hexdigest()
                with patch.dict(languages.MODELS,{code:(name,digest)}), \
                        patch('urllib.request.urlopen',return_value=BytesIO(data)) as url:
                    self.assertEqual(languages.install(code,d),d/name)
                    self.assertEqual(languages.install(code,d),d/name)
                    url.assert_called_once()
                    reader=LocalOCR(cache=d,language=code)
                    self.assertEqual(reader.recognizer,d/name)
                    self.assertEqual(reader.cache,d/digest)
                    cache.add(reader.cache)
            self.assertEqual(len(cache),3)

    def test_upside_down_and_misclassified_upright_lines(self):
        cls=Mock(return_value=(['bad','correct','untouched'],[['180',.98],['180',.99],['0',1]],.02))
        cls.cls_thresh=.9
        reader=Mock(return_value=([('한국어',.99),('?',.4),('?',.2),('교실',.98)],.06))
        check=CheckRotation(SimpleNamespace(text_cls=cls,text_rec=reader))
        images,labels,_=check(['upright','flipped','untouched'])
        self.assertEqual(images,['upright','correct','untouched'])
        self.assertEqual([p[0] for p in labels],['0','180','0'])
        reader.assert_called_once_with(['upright','flipped','bad','correct'])

    def test_vertical_evidence_and_column_order(self):
        rows=[([[x,0],[x+10,0],[x+10,70],[x,70]],'図書館です',.98) for x in (0,25,50,75)]
        self.assertTrue(vertical_script('ja',rows))
        for key in ('zh','ru','ko'):
            self.assertFalse(vertical_script(key,rows))
        self.assertFalse(vertical_script('ja',rows[:2]))
        self.assertFalse(vertical_script('ja',[(b,'test',.99) for b,_,_ in rows]))
        page=Page(1,600,820,mode='scan')
        vertical_page(page,[Token(Box(x,y,x+12,y+70),txt,10,'Meiryo') for x,y,txt in
                            [(20,5,'あした'),(68,80,'えきへ'),(67,5,'きょう')]])
        self.assertEqual([line.text for line in page.lines],['きょう','えきへ','あした'])
        doc=build([page])
        self.assertEqual(''.join(p.text for p in doc.paragraphs).replace('\n',''),'きょうえきへあした')

    def test_script_fonts(self):
        for font,locale in [('Malgun Gothic','ko-KR'),('Meiryo','ja-JP')]:
            pr=run_properties(font,False,'000000','',20,100)
            self.assertEqual(pr.rFonts.get(qn('w:eastAsia')),font)
            self.assertEqual(pr.find(qn('w:lang')).get(qn('w:eastAsia')),locale)
        self.assertLess(width(Token(Box(0,0,100,12),'Москва',10,'Arial')),40)

    def test_desktop_profiles(self):
        desktop=Path(__file__).resolve().parents[1]/'desktop'
        combo=next(el for el in ElementTree.parse(desktop/'Main.xaml').iter() if el.get('Name')=='OcrLanguage')
        self.assertEqual([i.get('Tag') for i in combo],['zh',*languages.MODELS,'auto'])
        build=(desktop/'build.ps1').read_text('utf-8-sig')
        for name,_ in languages.MODELS.values():
            self.assertIn(name,build)

    def test_rules_need_evidence_to_suppress_a_grid(self):
        from paperword.tables import diagram_grid
        from paperword.model import Cell,Grid
        axis=list(range(10,251,40))
        grid=Grid(axis,axis,{(r,c): Cell(r,c) for r in range(6) for c in range(6)},'raster')
        bounds=Box(0,0,260,260)
        image=np.full((260,260,3),255,'uint8')
        image[[10,250],10:251]=0
        image[10:251,[10,250]]=0
        self.assertTrue(diagram_grid(image,bounds,grid,[]))
        words=[Token(Box(x+4,y+5,x+20,y+20),'вес',9) for x in axis[:-1] for y in axis[:-1]]
        self.assertFalse(diagram_grid(image,bounds,grid,words))
        image[axis,10:251]=0
        image[10:251,axis]=0
        self.assertFalse(diagram_grid(image,bounds,grid,[]))
