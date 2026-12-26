from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from docx import Document
from pypdf import PdfWriter
from reportlab.pdfgen.canvas import Canvas

from desktop.worker import QueueSession
from desktop.studio import current_prices,mark
from paperword import convert,Options
from paperword.diagnostics import weights
from paperword.edit import editable
from paperword.model import Page,Box,Token
from paperword.native14 import overlapping_prices


class TestPreview(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)

    def test_price_collision_in_pdf(self):
        f=self.folder/'test.pdf'
        p=Canvas(str(f))
        p.setFont('Helvetica',10)
        caption='Invoice amount:'
        p.drawString(40,620,caption)
        p.drawString(40+p.stringWidth(caption,'Helvetica',10)-7,620,'29.99 EUR')
        p.save()
        data=convert(f,options=Options(fast_text=False))
        text=''.join(p.text for p in Document(f.with_suffix('.docx')).paragraphs)
        self.assertIn('amount: 29.99 EUR',text)
        self.assertEqual(sum(r['reason']=='overlap-price' for r in data['pages'][0]['review']),1)

    def test_non_price_and_different_baselines_are_untouched(self):
        for field,y in [('12:42',0),('29.993',0),('29.99',20)]:
            page=Page(1,600,800)
            ts=[Token(Box(i*6,0,i*6+6,10),s,10) for i,s in enumerate('Amount:')]
            ts.extend(Token(Box(34+i*6,y,40+i*6,y+10),s,10) for i,s in enumerate(field))
            before=repr(ts)
            overlapping_prices(page,ts)
            self.assertEqual(repr(ts),before)
            self.assertFalse(page.review)

    def test_cell_flags_only_for_wrong_table_and_clear_after_edit(self):
        d=Document()
        for total in ('23.00','24.00'):
            table=d.add_table(2,3)
            for i,s in enumerate(['数量','单价','合计','3','8.00',total]):
                table.cell(*divmod(i,3)).text=s
        def fields():return [item for item,_,_ in editable(d)]
        risk=current_prices(fields())
        self.assertEqual(len(risk),1)
        self.assertEqual([x['text'] for x in fields() if mark(x,risk)['priority']],['3','8.00','23.00'])
        d.tables[0].cell(1,2).text='24.00'
        self.assertEqual(current_prices(fields()),[])

    def test_ambiguous_amounts_skip(self):
        d=Document()
        table=d.add_table(2,3)
        for i,s in enumerate(['数量','单价','合计','3','8.00','23.00']):
            table.cell(*divmod(i,3)).text=s
        table.cell(1,1).add_paragraph('含税')
        self.assertFalse(current_prices([a for a,_,_ in editable(d)]))

    def test_session_discards_failed_renderer(self):
        with patch('paperword.word.WordSession') as word:
            q=QueueSession('efficient')
            self.addCleanup(q.close)
            with q.borrow() as first:pass
            with q.borrow() as second:self.assertIs(first,second)
            with self.assertRaises(RuntimeError),q.borrow():
                raise RuntimeError('export failed')
            self.assertEqual(word.return_value.__exit__.call_count,1)
            with q.borrow():pass
            self.assertEqual(word.call_count,2)

    def test_worker_batch_with_invalid_files(self):
        source=self.folder/'单页 样例.pdf'
        pdf=Canvas(str(source))
        pdf.drawString(72,750,'PaperWord')
        pdf.save()
        locked=self.folder/'locked.pdf'
        w=PdfWriter()
        w.add_blank_page(210,290)
        w.encrypt('demo')
        w.write(locked)
        bad=self.folder/'bad.pdf'
        bad.write_bytes(b'not a pdf')
        stream=''.join(json.dumps([str(s),str(self.folder)],ensure_ascii=False)+'\n'
                       for s in (source,bad,locked,source))
        with TemporaryDirectory() as private:
            out=subprocess.run([sys.executable,'-B','-X','utf8','-m','desktop.worker','--batch'],
                               env=dict(os.environ,PAPERWORD_SESSION_DIR=private),
                               input=stream.encode(),capture_output=True,timeout=60,check=True)
        rows=[json.loads(l) for l in out.stdout.splitlines() if l.startswith(b'{')]
        ok,broken,password,again=[r for r in rows if r['event'] in ('done','error')]
        self.assertIn('损坏',broken['message'])
        self.assertIn('密码',password['message'])
        self.assertNotEqual(ok['file'],again['file'])
        self.assertEqual(Path(ok['file']).name,'单页 样例.docx')
        self.assertEqual(Path(again['file']).name,'单页 样例 (1).docx')
        self.assertEqual({p.name for p in self.folder.iterdir()},
                         {source.name,bad.name,locked.name,'单页 样例.docx','单页 样例 (1).docx'})
        for r in (ok,again):
            self.assertIn('PaperWord',''.join(p.text for p in Document(r['file']).paragraphs))

    def test_diagnose_missing_and_mismatched_models(self):
        spec={'reader.onnx':sha256(b'data').hexdigest()}
        self.assertIn('缺少',weights(self.folder,spec))
        path=self.folder/'reader.onnx'
        path.write_bytes(b'bad')
        self.assertIn('不通过',weights(self.folder,spec))
        path.write_bytes(b'data')
        self.assertEqual('文件校验通过',weights(self.folder,spec))
