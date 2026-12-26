"""Automatic OCR routing, real stage events, and multi-column layout."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from docx import Document
from paperword import Options,convert
from paperword.model import Box,Token
from paperword.multiscript_layout import native_words,columns,order
from paperword.script_ocr import infer,Batches
from paperword.vertical import mixed_column


class LanguageRouting(unittest.TestCase):
    def test_script_or_default(self):
        samples=[np.zeros((30,270,3),np.uint8)]
        for code,token in [('ja','今日は、よろしくお願いします。'),('ru','Проверка текста'),
                           ('ko','안녕하세요 만나서 반갑습니다'),('zh','中文说明'),('zh','Simple English 2026')]:
            def reader(lang):
                return lambda crops: ([(token,.98)] if lang==code else [('123',.99)],0)
            self.assertEqual(infer(samples,reader),code)
        self.assertEqual(infer(samples,lambda lang:None),'zh')
        self.assertEqual(infer([],lambda lang:None),'zh')
        self.assertEqual(infer(samples,lambda lang:lambda s:([('안녕하세요',.21)],0)),'zh')
        with self.assertRaises(ValueError):
            Options(ocr_language='auto',fast_recognizer='tiny')

    def test_batches_publish_work_in_order(self):
        class Reader:
            rec_batch_num=6
            def __call__(self,crops,boxes):
                return [(int(a[0,0]),1.) for a in crops],.2
        steps=[]
        batch=Batches(Reader(),lambda *s:steps.append(s))
        a=[np.full((12,200-i),i,np.uint8) for i in range(52)]
        self.assertEqual([i for i,c in batch(a)[0]],list(range(len(a))))
        self.assertEqual(steps[0],('lines',0,0,52))
        self.assertEqual(steps[-1],('lines',0,52,52))
        self.assertTrue(all(u[2]<v[2] for u,v in zip(steps,steps[1:])))
        self.assertGreater(len(steps),4)

    def test_native_korean_tabs(self):
        tokens=[Token(Box(10*i,20,10*i+10,30),text,10) for i,text in enumerate('서울\t시청')]
        self.assertEqual(native_words(tokens,'ko')[0].text,'서울 시청')

    def test_staggered_columns_cannot_join_neighbouring_rows(self):
        tokens=[Token(Box(x+6*i,y,x+6*i+6,y+10),c,10)
                for x,y,line in [(12,10,'Один'),(200,14,'Три'),(12,18,'Два')]
                for i,c in enumerate(line)]
        self.assertEqual([t.text for t in native_words(tokens,'ru')],['Один','Три','Два'])

    def test_parallel_columns(self):
        for lefts in ((37,315),(38,220,402)):
            runs=[]
            for i,left in enumerate(lefts):
                for n in range(30):
                    y=85+n*18
                    runs.append(Token(Box(left,y,left+(171 if len(lefts)==3 else 252),y+10),str(i)+' абвгдежзийклмно',9))
            cuts=columns(runs,612,792)
            self.assertEqual(len(cuts),len(lefts)-1)
            self.assertEqual([t.text for t in order(runs[::-1],cuts)],[t.text for t in runs])
        self.assertIsNone(columns(runs[:30],612,792))

    def test_split_does_not_stretch_across_the_column_gap(self):
        from paperword.multiscript_layout import split_gutters
        from paperword.model import Page
        class Reader:
            def read_cells(self,crops):
                return [('abcdefghijkl',.95),('mnopqrstuv',.98)]
        image=np.full((200,300,3),255,np.uint8)
        image[98:105,30:130]=0
        image[98:105,168:262]=0
        words=[Token(Box(25,96,267,110),'abcdefghijklmnopqrstuv',9)]
        split_gutters(words,[150],Page(1,300,200),image,Reader())
        self.assertEqual([t.text for t in words],['abcdefghijkl','mnopqrstuv'])
        self.assertGreater(words[1].box.left-words[0].box.right,32)

    def test_hangul_and_hanja_require_agreement(self):
        hangul=[('',.1),('',.2),('학',.93),('교',.96)]
        self.assertIsNone(mixed_column(hangul,[('A',.8)]*4))
        result=mixed_column(hangul,[('新',.98),('文',.9),('中',.33),('',.1)])
        self.assertEqual(result[0],'新文학교')

    def test_restore_only_when_aligned_with_known_glyphs(self):
        from paperword.vertical import restore_hangul
        parts=[np.zeros((10,10,3),np.uint8)]*7
        ko=[(c,.95) for c in '0이름2한다0']
        han=[(c,.96) for c in '文00000字']
        def restore(text):
            return restore_hangul(parts,ko,han,lambda imgs:[(text,.85)]*len(imgs))
        self.assertEqual(restore('이름ㄹ한다')[3][0],'ㄹ')
        self.assertEqual(restore('이름ㄹ하게'),ko)
        self.assertEqual(restore('이름한다'),ko)

    def test_old_form_requires_consistent_readings(self):
        from paperword.vertical import japanese_votes
        before=('風のこと',.89)
        good=('國のこと',.87)
        self.assertEqual(japanese_votes(before,[good,good])[0],good[0])
        self.assertEqual(japanese_votes(before,[good,('国のこと',.99)]),before)
        self.assertEqual(japanese_votes(before,[good,('國のこと',.2)]),before)

    def test_stages_and_single_output(self):
        from reportlab.pdfgen.canvas import Canvas
        with TemporaryDirectory() as temp:
            path=Path(temp)/'local.pdf'
            c=Canvas(str(path))
            c.drawString(64,670,'A simple selectable line of English text')
            c.save()
            steps=[]
            report=convert(path,options=Options(ocr_language='auto',workers=1),
                           stage=lambda *values:steps.append(values[0]))
            self.assertEqual(steps,['page','compose','audit','save'])
            self.assertEqual(report['ocr_language'],'auto')
            self.assertTrue(Document(path.with_suffix('.docx')).paragraphs)
            self.assertEqual({item.suffix for item in path.parent.iterdir()},{'.pdf','.docx'})
