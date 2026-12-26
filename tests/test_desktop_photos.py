"""Desktop photo ingestion and original-text mapping, without Office or model downloads."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import os
import subprocess
import sys

import numpy as np
import pypdfium2 as pdf
from docx import Document
from PIL import Image

from desktop.photos import document, read_photo
from desktop.studio import Studio, digest, locate, next_review
from paperword.extract import photo_quality
from paperword.model import Box, Token


class DesktopPhotos(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        cache=TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        environment=patch.dict(os.environ,PAPERWORD_SESSION_DIR=cache.name)
        environment.start()
        self.addCleanup(environment.stop)

    def test_orientation_hash_and_temporary_file(self):
        photo=self.folder/'旋转 90.JPEG'
        img=Image.new('RGB',(120,64),'white')
        img.paste('red',(0,0,60,64))
        exif=Image.Exif()
        exif[274]=6
        img.save(photo,exif=exif)
        before=digest(photo)
        with document(photo) as src, pdf.PdfDocument(src) as doc:
            p=doc[0]
            w,h=p.get_size()
            self.assertAlmostEqual(w/h,64/120,places=4)
            pic=p.render().to_pil()
            self.assertLess(pic.getpixel((100,100))[1],15)
            self.assertGreater(pic.getpixel((100,700))[1],235)
        self.assertFalse(src.exists())
        self.assertEqual(digest(photo),before)

    def test_alpha_and_cleanup_on_error(self):
        f=self.folder/'透明.png'
        Image.new('RGBA',(110,120),(0,0,0,0)).save(f)
        self.assertEqual(read_photo(f).getpixel((50,50)),(255,255,255))
        with self.assertRaises(RuntimeError),document(f) as wrapper:
            raise RuntimeError('conversion failed')
        self.assertFalse(wrapper.exists())

    def test_reject_multiframe_and_damaged_input(self):
        f=self.folder/'animated.png'
        Image.new('RGB',(110,120),'red').save(f,save_all=True,
                       append_images=[Image.new('RGB',(110,120),'blue')])
        with self.assertRaisesRegex(ValueError,'多帧'):
            read_photo(f)
        f.write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError,'无法读取照片'):
            read_photo(f)

    def test_quality_cues_and_page_navigation(self):
        region=Box(0,0,600,800)
        img=np.full((800,600,3),30,np.uint8)
        self.assertIn('偏暗',photo_quality(img,region,[]))
        self.assertIn('对比',photo_quality(255-img,region,[]))
        word=Token(Box(30,10,130,30),'5000',12,confidence=.97)
        self.assertEqual(photo_quality(img,region,[word]),'')
        word.box=Box(0,10,130,30)
        self.assertIn('边缘',photo_quality(img,region,[word]))
        pages=[{},dict(review=[dict(reason='photo-quality',text='偏暗')])]
        self.assertEqual(next_review(pages,0),1)

    def test_preserve_uncorrected_photo_when_no_text(self):
        from paperword import convert,Options
        from io import BytesIO
        from zipfile import ZipFile
        f=self.folder/'照片.png'
        Image.new('RGB',(130,170),(24,21,29)).save(f)
        target=self.folder/'out.docx'
        def corrected(img):
            return np.full_like(img,255),dict(type='photo-rectified')
        def read(img,b,page,rotate):
            return img,b,[],{}
        with document(f) as src,patch('paperword.artwork15.photo_paper',side_effect=corrected), \
                patch('paperword.ocr.LocalOCR.recognize',side_effect=read), \
                patch('paperword.reread18.supplement'):
            data=convert(src,target,options=Options(photo=True,vision=False))
        self.assertEqual(data['pages'][0]['mode'],'image-only')
        with ZipFile(target) as z:
            raw=z.read(next(n for n in z.namelist() if n.startswith('word/media/')))
            with Image.open(BytesIO(raw)) as img:
                self.assertLess(max(img.getpixel((100,100))[:3]),45)

    def test_image_page_range_and_resume(self):
        photo=self.folder/'拍 照.PNG'
        Image.new('RGB',(240,360),'white').save(photo)
        broken=self.folder/'broken.jpg'
        broken.write_bytes(b'no image')
        batch=''.join(json.dumps([str(f),str(self.folder)])+'\n' for f in (broken,photo,photo))
        r=subprocess.run([sys.executable,'-B','-X','utf8','-m','desktop.worker','--batch',
                          '--ocr','off','--pages','3-4'],input=batch.encode(),capture_output=True,check=True,timeout=60)
        rows=[json.loads(s) for s in r.stdout.splitlines() if s.startswith(b'{')]
        error,ok,again=[a for a in rows if a['event'] in ('done','error')]
        self.assertIn('照片',error['message'])
        self.assertEqual((ok['total'],ok['imagesOnly']),(1,1))
        self.assertNotEqual(ok['file'],again['file'])
        self.assertFalse(list(self.folder.glob('*.pdf')))
        self.assertEqual({p.suffix.lower() for p in self.folder.iterdir()},{'.png','.jpg','.docx'})
        with ExitStack() as stack:
            studio=Studio(photo,ok['file'],ok['report'],stack,render=False)
            self.assertEqual(studio.data['source'],photo.name)
            self.assertEqual(studio.data['source_hash'],digest(photo))
            pg=studio.page(0)
            self.assertIn('不可编辑',pg['alert'])
            self.assertTrue(Path(pg['source']).is_file())
            photo.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'原件已变化'):
                studio.validate()

    def test_skip_geometry_keeps_ocr_quality_checks(self):
        from paperword import convert,Options
        f=self.folder/'dark.png'
        Image.new('RGB',(240,360),(40,40,40)).save(f)
        def read(img,b,page,rotate):
            return img,b,[],{}
        with document(f) as src,patch('paperword.artwork15.photo_paper') as rectify, \
                patch('paperword.ocr.LocalOCR.recognize',side_effect=read), \
                patch('paperword.reread18.supplement') as supplement:
            data=convert(src,self.folder/'out.docx',options=Options(photo=True,rectify_photo=False,vision=False))
        rectify.assert_not_called()
        supplement.assert_called_once()
        self.assertTrue(any(r['reason']=='photo-quality' and '偏暗' in r['text']
                            for r in data['pages'][0]['review']))

    def test_anchors_on_reopen_after_edit(self):
        photo=self.folder/'原件.jpg'
        Image.new('RGB',(200,300),'white').save(photo)
        file=self.folder/'成稿.docx'
        d=Document()
        d.add_paragraph('8000')
        d.save(file)
        report=file.with_suffix('.json')
        page=dict(page=1,width_pt=200,height_pt=300,warnings=[],mode='scan',
                  review=[dict(text='8000',reason='number',bbox=[20,60,50,90])])
        report.write_text(json.dumps(dict(source=photo.name,source_hash=digest(photo),
            output=file.name,output_hash=digest(file),pages=[page])),encoding='utf8')
        with ExitStack() as stack:
            s=Studio(photo,file,report,stack,render=False)
            item=s.page(0)['items'][0]
            self.assertEqual(item['anchor'],[.1,.2,.25,.3])
            s.save([dict(key=item['key'],before='8000',after='8100')],0)
            edited,metadata=s.file,s.report
            self.assertNotEqual(metadata.parent,self.folder)
            self.assertEqual(set(self.folder.iterdir()),{photo,file,report,edited})
        with ExitStack() as stack:
            pg=Studio(photo,edited,metadata,stack,render=False).page(0)
            self.assertEqual(pg['items'][0]['text'],'8100')
            self.assertEqual(pg['items'][0]['anchor'],item['anchor'])

    def test_ambiguous_and_warped_anchors_are_hidden(self):
        first=dict(text='9',reason='number',bbox=[1,1,2,2])
        page=dict(width_pt=100,height_pt=100,review=[first])
        item=dict(text='9',key='1/P1/0')
        for override in (dict(regions=[dict(type='photo-rectified')]),dict(clockwise=90),
                         dict(regions=[dict(type='scan',deskew=.9)]),
                         dict(review=[first,dict(first,bbox=[5,1,6,2])])):
            locate([item],page|override,{})
            self.assertNotIn('anchor',item)
        locate([item,dict(item,key='1/P2/0')],page,{})
        self.assertNotIn('anchor',item)
        locate([item],page,{})
        self.assertEqual(item['anchor'],[.01,.01,.02,.02])
