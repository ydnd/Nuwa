"""Quality checks, flow layout and per-queue model reuse."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import numpy as np
from docx.oxml.ns import qn
from paperword import Options
from paperword.model import Box,Line,Token,Page,Cell,Grid
from paperword.natural import space
from paperword.ocr import LocalOCR,batch_models,session
from paperword.quality import assess
from paperword.writer import build


class TestQuality(unittest.TestCase):
    def test_localized_table_totals_only_when_unambiguous(self):
        from paperword.money import review_roles,review_values
        for names,price,total in [(('数量','単価','金額'),'¥1,200','2,400円'),
                                  (('Quantity','Unit Price','Amount'),'$10.50','$21.00'),
                                  (('수량','단가','합계'),'₩3,500','7,000원'),
                                  (('Кол-во','Цена','Сумма'),'1 200,50 ₽','2 401,00 ₽')]:
            cols=review_roles(enumerate(names))
            self.assertIsNotNone(cols)
            self.assertTrue(review_values(['2',price,total],cols))
            self.assertFalse(review_values(['3',price,total],cols))
            self.assertIsNone(review_values(['?',price,total],cols))
        english=review_roles(enumerate(('qty','unit price','total')))
        self.assertIsNone(review_values(['1','$10','€10'],english))
        self.assertIsNone(review_roles(enumerate(('qty','unit price','total','amount'))))

    def test_verify_native_once_without_correcting_original(self):
        from paperword.money import review_rows
        cells={}
        for row,values in enumerate([['数量','单价','合计'],['2','8.00','18.00']]):
            for col,value in enumerate(values):
                cells[row,col]=Cell(row,col,tokens=[Token(Box(2,2,30,14),value,10)])
        table=Grid([0,40,80,120],[0,20,40],cells)
        p=Page(2,400,500,tables=[table])
        review_rows(p,table)
        review_rows(p,table)
        self.assertEqual(len(p.review),1)
        self.assertEqual(p.review[0]['reason'],'amount-mismatch')
        self.assertEqual(cells[1,2].text,'18.00')

    def test_selected_pages_and_print_spans(self):
        data=dict(pages=[dict(page=3),dict(page=7),dict(page=12),dict(page=16)],
                  calibration=dict(spans=[(0,1),(1,2),(2,3),(3,5)]),
                  audit=dict(issues=[dict(reason='source-content-review',pages=[3],missing_count=2),
                                     dict(section=3,reason='fixed-row-risk')],
                             printed=dict(pages=5,issues=[dict(reason='blank-glyphs',page=5)])))
        data['pages'][1]['review']=[dict(reason='amount-mismatch'),dict(reason='amount-edge')]
        result=assess(data)
        self.assertTrue(result['printed'])
        self.assertLess(result['score'],100)
        rows={v['page']:v for v in result['flagged']}
        self.assertEqual(rows[7]['index'],1)
        self.assertEqual(rows[7]['issues'],{'amount':2})
        self.assertEqual(rows[3]['issues'],{'missing':1})
        self.assertEqual(rows[12]['issues'],{'table':1})
        self.assertEqual(rows[16]['issues'],{'overflow':1,'overlap':1})

    def test_no_guessed_source_page(self):
        r=assess(dict(pages=[dict(page=3),dict(page=8)],audit=dict(
            printed=dict(pages=3,issues=[dict(page=3,reason='overlapping-glyphs')]))))
        self.assertFalse(r['flagged'])
        self.assertEqual(r['globalIssues'],dict(overflow=1,overlap=1))

    def test_clean_number_no_penalty_and_unverified(self):
        r=assess(dict(pages=[dict(page=2,review=[dict(reason='number',confidence=.99)])]))
        self.assertFalse(r['printed'])
        self.assertEqual(r['score'],100)
        self.assertFalse(r['flagged'])
        r=assess(dict(pages=[dict(page=1,mode='image-only')],audit=dict(no_text_layer=[1])))
        self.assertEqual(r['noText'],1)
        self.assertLess(r['score'],50)


class TestFlowUpgrade(unittest.TestCase):
    def test_letterhead_and_footer_survive_editable_output(self):
        from io import BytesIO
        from PIL import Image
        from paperword.model import Picture
        buf=BytesIO()
        Image.new('RGB',(60,20),'red').save(buf,'PNG')
        b=Box(50,60,340,72)
        pg=Page(1,595,842,lines=[Line(b,[Token(b,'Editable heading',12)])],
            pictures=[Picture(Box(50,80,500,81),buf.getvalue(),'header-rule'),
                      Picture(Box(410,796,443,829),buf.getvalue(),'detail')])
        pg.footer=Line(Box(450,802,530,819),[Token(Box(450,802,530,819),'Scan',10)])
        doc=build([pg],editable=True)
        self.assertEqual(pg.regions[-1]['type'],'natural-flow')
        self.assertEqual(pg.regions[-1]['attached'],2)
        self.assertEqual(len(list(doc._element.body.iter(qn('wp:anchor')))),1)
        footer=doc.sections[0].footer
        self.assertEqual(len(list(footer._element.iter(qn('wp:anchor')))),1)
        self.assertLess(footer.paragraphs[0].paragraph_format.left_indent.pt,450)
        self.assertEqual(next(doc._element.body.iter(qn('wp:positionV'))).get('relativeFrom'),'paragraph')

    def test_stamp_near_table_start_only(self):
        from paperword.model import Picture
        from paperword.natural import can_flow
        pg=Page(1,595,842,tables=[Grid([55,530],[120,680],{(0,0):Cell(0,0)})])
        pg.pictures=[Picture(Box(80,103,160,184),b'','red-ink')]
        self.assertTrue(can_flow(pg))
        pg.pictures[0].box=Box(80,410,160,491)
        self.assertFalse(can_flow(pg))
        pg.pictures[0].kind='signature-appearance'
        self.assertFalse(can_flow(pg))

    def test_model_probes_and_latin_guard(self):
        from paperword.script_ocr import choose
        probes=[np.zeros((30,350,3),np.uint8)]*4
        seen=[]
        def read(lang):
            seen.append(lang)
            return lambda a:([('中华人民共和国办公厅公开文件正文内容',.99)]*len(a),0)
        self.assertEqual(choose(probes,read,latin=True),'zh')
        self.assertEqual(seen,['ja'])
        def reader(lang):
            return lambda a:([('General report of findings',.99)]*len(a),0)
        self.assertEqual(choose(probes,reader,latin=True),'en')
        def russian(lang):
            return (lambda a:([('Перевод текста документа',.96)]*len(a),0)) if lang=='ru' else reader(lang)
        self.assertEqual(choose(probes,russian,latin=True),'ru')

    def test_second_read_rejects_numeric_changes(self):
        from paperword.script_ocr import SecondLook
        reader=Mock(side_effect=[([('本文正确',.61),('金额1200',.65)],0),
                                 ([('本文正确性',.95),('金额1020',.99)],0)])
        check=SecondLook(reader,'zh')
        rows,_=check([np.zeros((20,120,3),np.uint8)]*2)
        self.assertEqual([s for s,c in rows],['本文正确性','金额1200'])
        self.assertEqual(check.recovered,1)

    def test_scan_audit_detects_transposed_digits(self):
        from paperword.audit import scan_difference
        b=Box(40,80,200,90)
        pg=Page(3,595,842,'scan',lines=[Line(b,[Token(b,'金额 1234',10)])])
        self.assertIsNone(scan_difference(pg,'金额 1234'))
        issue=scan_difference(pg,'金额 1324')
        self.assertEqual(issue['check_values'],{'1234':1})
        self.assertEqual(issue['missing_count'],0)
        self.assertGreater(scan_difference(pg,'1234')['missing_count'],0)

    def test_score_prioritizes_poor_pages_and_deduplicates(self):
        review=[dict(reason='low-confidence',confidence=.67,bbox=[10,y,20,y+10]) for y in (10,40,40)]
        data=dict(pages=[dict(page=i,review=review,regions=[dict(type='scan',lines=n)])
                         for i,n in ((2,30),(5,2))])
        rows=assess(data)['flagged']
        self.assertEqual(rows[0]['page'],5)
        self.assertEqual(rows[0]['issues']['ocr'],2)
        self.assertLess(rows[0]['score'],rows[1]['score'])

    def test_estimate_is_replaced_by_printed_evidence(self):
        data=dict(pages=[dict(page=1,regions=[dict(type='natural-flow',estimated_overflow=True)])])
        self.assertEqual(assess(data)['flagged'][0]['issues'],dict(overflow=1))
        data['audit']=dict(printed=dict(pages=1,issues=[]))
        self.assertEqual(assess(data)['flagged'],[])

    def test_red_title_and_black_overlap(self):
        from paperword.ocr import red_mask,needs_red_pass
        im=np.full((150,350,3),255,np.uint8)
        im[10:40,50:310]=(0,0,255)
        rows=[([[50,10],[310,10],[310,40],[50,40]],'红色标题',.97)]
        self.assertFalse(needs_red_pass(im,red_mask(im),rows))
        im[20:30,60:86]=0
        self.assertTrue(needs_red_pass(im,red_mask(im),rows))


class TestColumnAndScriptLayout(unittest.TestCase):
    def test_distinct_column_flows_and_visible_reversed_text(self):
        pg=Page(1,595,842)
        for i in range(22):
            for x,word in [(40,'First'),(320,'Second')]:
                b=Box(x,100+i*22,x+222,112+i*22)
                pg.lines.append(Line(b,[Token(b,word+' example with enough text to cover the column',10,
                                               font='Arial',color='FFFFFF')]))
        doc=build([pg],editable=True)
        self.assertEqual(pg.regions[-1].get('columns'),2)
        self.assertEqual(len(doc.tables),1)
        self.assertNotIn('Second',doc.tables[0].cell(0,0).text)
        self.assertNotIn('First',doc.tables[0].cell(0,1).text)
        self.assertEqual(doc.tables[0].cell(0,0).text.count('First'),22)
        self.assertFalse(any(n.get(qn('w:val'))=='FFFFFF' for n in doc._element.iter(qn('w:color'))))

    def test_bad_hangul_baseline_only(self):
        from paperword.native14 import baseline_chars
        a=dict(text='한',matrix=[1,0,0,1,300,500],top=292.5,bottom=302.5,
               size=10,fontname='KoreanSubset',y1=499.5)
        b=dict(a,text='.',top=284,bottom=294,fontname='Punctuation',y1=508)
        c=dict(a,text='정',top=284,bottom=294,y1=508)
        changed=baseline_chars([a,b,c])
        self.assertAlmostEqual(changed[0]['top'],b['top'])
        self.assertEqual(changed[1:],[b,c])
        self.assertEqual(a['top'],292.5)

    def test_grid_must_have_evidence_of_text_crossing_rulings(self):
        from paperword.flow_columns import brochure_grid
        grid=Grid([20,155,300,570],[20,107,790],{})
        pg=Page(1,595,842)
        body=[Token(Box(x,130+i*23,x+218,142+i*23),'Long readable line in a column',10)
              for i in range(21) for x in (34,310)]
        self.assertTrue(brochure_grid([grid],body,pg))
        grid.xs=[20,300,570]
        self.assertFalse(brochure_grid([grid],body,pg))
        self.assertFalse(brochure_grid([grid,grid],body,pg))

    def test_qr_kept_as_image_without_decoding(self):
        from paperword.vision16 import graphic
        im=np.full((180,180,3),255,np.uint8)
        im[30:150,30:150]=0
        corners=np.array([[[10,10],[170,10],[170,170],[10,170]]],np.float32)
        with patch('paperword.vision16.cv2.QRCodeDetector') as reader:
            reader.return_value.detect.return_value=True,corners
            self.assertEqual(graphic(im),'qr')
            reader.return_value.detectAndDecode.assert_not_called()


class TestNeighbourGuard(unittest.TestCase):
    def test_ignore_tiny_drift_but_reject_new_amount_or_art(self):
        from io import BytesIO
        from reportlab.pdfgen.canvas import Canvas
        import pypdfium2 as pdf
        from paperword.partial import same
        stream=BytesIO()
        c=Canvas(stream,pagesize=(595,842))
        for x,amount,mark in [(72,'8',False),(72.18,'8',False),(72.18,'9',False),
                              (72.18,'8',True),(74,'8',False)]:
            c.drawString(x,450,amount)
            if mark:
                c.rect(85,447,2,2,fill=1)
            c.showPage()
        c.save()
        with pdf.PdfDocument(stream.getvalue()) as doc:
            self.assertTrue(same(doc[0],doc[1]))
            for i in (2,3,4):
                with self.subTest(page=i):
                    self.assertFalse(same(doc[0],doc[i]))


class TestFirstRelease(unittest.TestCase):
    def test_quick_overflow_beats_local_estimate(self):
        report=assess(dict(pages=[dict(page=9,regions=[dict(estimated_overflow=True)]),dict(page=12)],
                           calibration=dict(flow=True,spans=[(0,1),(1,3)])))
        self.assertFalse(report['printed'])
        self.assertEqual([(r['page'],r['issues']) for r in report['flagged']],[(12,{'overflow':1})])

    def test_confirmed_columns_separate_number_tokens(self):
        from paperword.audit import scan_difference
        a=Token(Box(10,10,30,20),'26',10)
        b=Token(Box(60,10,110,20),'2025',10)
        p=Page(3,600,800,mode='scan',lines=[Line(a.box.union(b.box),[a,b])])
        self.assertIsNone(scan_difference(p,'26\n2025'))
        self.assertEqual(scan_difference(p,'26\n2052')['check_values'],{'2025':1})

    def test_leader_requires_multiple_real_dot_runs(self):
        from paperword.leaders import restore
        page=Page(1,300,400,mode='scan')
        gray=np.full((400,300),255,np.uint8)
        for y in (10,50,90,130,170):
            a=Token(Box(10,y,91,y+12),'Chapter A',10)
            b=Token(Box(230,y,245,y+12),'12',10)
            page.lines.append(Line(a.box.union(b.box),[a,b]))
            if y<170:
                for x in range(105,225,6):gray[y+8:y+10,x:x+2]=20
        restore(page,np.full_like(gray,255),Mock())
        self.assertFalse(any(t.leader for l in page.lines for t in l.tokens))
        restore(page,gray,Mock())
        self.assertEqual(page.regions[-1]['entries'],4)
        doc=build([page],editable=True)
        leaders=[t for t in doc._element.iter(qn('w:tab')) if t.get(qn('w:leader'))=='dot']
        self.assertEqual(len(leaders),4)
        self.assertTrue(all(t.get(qn('w:val'))=='right' for t in leaders))
        self.assertEqual(''.join(p.text for p in doc.paragraphs).count('12'),5)

    def test_image_and_body_share_row_without_losing_text(self):
        from io import BytesIO
        from PIL import Image
        from paperword.model import Picture
        from paperword.audit import plain
        stream=BytesIO()
        Image.new('RGB',(30,60),'blue').save(stream,'PNG')
        lines=[]
        for y in (100,122,144):
            b=Box(31,y,280,y+11)
            lines.append(Line(b,[Token(b,'문장'+str(y),11)]))
        page=Page(1,600,840,lines=lines,pictures=[Picture(Box(320,80,565,250),stream.getvalue())])
        doc=build([page],editable=True)
        self.assertEqual(page.regions[-1]['paired_rows'],1)
        self.assertEqual(plain(doc._element.body).count('문장'),3)
        self.assertEqual(len(doc.inline_shapes),1)
        self.assertIn('문장100',doc.tables[0].cell(0,0).text)

    def test_spacing_trial_needs_both_fewer_pages_and_clean_proof(self):
        from paperword.natural import fit_overflow
        b=Box(20,100,500,114)
        p=Page(1,600,820,lines=[Line(b,[Token(b,'Example of plain text',12)])])
        doc=build([p],editable=True)
        first=SimpleNamespace(spans=[(0,2)])
        trial=SimpleNamespace(spans=[(0,1)],path='unused')
        session=Mock()
        session.render.return_value=trial
        with patch('paperword.audit.printed_check',return_value={'issues':[{'reason':'blank-glyphs'}]}):
            self.assertIs(fit_overflow(doc,[p],session,None,first)[0],doc)
        with patch('paperword.audit.printed_check',return_value={'issues':[]}):
            other,proof,count=fit_overflow(doc,[p],session,None,first)
        self.assertEqual(count,2)
        self.assertIs(proof,trial)
        self.assertEqual(other.paragraphs[0].text,doc.paragraphs[0].text)
        self.assertLess(other.sections[0].top_margin,doc.sections[0].top_margin)
        self.assertEqual(fit_overflow(doc,[p],session,None,trial)[2],1)

    def test_coloured_empty_form_is_not_a_photo(self):
        from paperword.tables import empty_photo_grid
        image=np.full((800,600,3),255,np.uint8)
        grid=Grid([12,40,68,96],[22,52,82,112],{})
        region=Box(0,0,600,800)
        image[22:112,12:96]=np.random.default_rng(42).integers(0,255,(90,84,3),dtype=np.uint8)
        self.assertTrue(empty_photo_grid(image,region,grid,[]))
        self.assertFalse(empty_photo_grid(image,region,grid,[Token(Box(15,31,45,38),'label',9)]))
        image[22:112,12:96]=(110,150,210)
        image[22:112:30,12:96]=0
        self.assertFalse(empty_photo_grid(image,region,grid,[]))

    def test_url_does_not_hide_hangul(self):
        from paperword.script_ocr import choose
        crops=[np.zeros((20,410-i,3),np.uint8) for i in range(20)]
        def reader(code):
            def read(images):
                return [('한국어 안내 사항입니다' if code=='ko' and a.shape[1]<400
                         else 'www.example.com/ResourcesForPeople',.99) for a in images],0
            return read
        self.assertEqual(choose(crops,reader,latin=True),'ko')

    def test_mixed_ocr_review_without_duplicate_or_text_changes(self):
        from paperword.quality import script_reviews
        a=Token(Box(10,10,100,22),'плaтить',10,confidence=.99)
        b=Token(Box(10,40,200,52),'nyc.gov/ABC90',10,confidence=.99)
        c=Token(Box(10,80,110,92),'текст IRS',10,confidence=.99)
        pg=Page(1,400,800,mode='scan',lines=[Line(t.box,[t]) for t in (a,b,c)],
                regions=[dict(type='scan',language='ru')])
        script_reviews(pg)
        script_reviews(pg)
        self.assertEqual([r['reason'] for r in pg.review],['mixed-script','link-review'])
        self.assertEqual([a.text,b.text],['плaтить','nyc.gov/ABC90'])

    def test_short_vertical_words_must_reach_consensus(self):
        from paperword.vertical import short_upright
        img=np.full((160,260,3),255,np.uint8)
        rows=[]
        for x in range(20,231,40):
            rows.append(([[x,10],[x+18,10],[x+18,63],[x,63]],'a',.45))
            for y in (12,30,48):img[y:y+13,x+2:x+16]=0
        ocr=Mock()
        ocr.read_cells.side_effect=lambda images:[('도서관',.95)]*len(images)
        corrected,n=short_upright(ocr,img,rows)
        self.assertEqual(n,len(rows))
        self.assertEqual(corrected[0][1],'도서관')
        ocr.read_cells.side_effect=lambda images:[('XYZ',.99)]*len(images)
        self.assertIsNone(short_upright(ocr,img,rows))

    def test_banner_is_not_a_small_seal(self):
        from paperword.ocr import reversed_banner
        mask=np.zeros((600,450),bool)
        words=[([[24,544],[420,544],[420,565],[24,565]],'Publication info',.94)]
        mask[525:580,20:78]=True
        self.assertFalse(reversed_banner(mask,words))
        mask[530:580]=True
        self.assertTrue(reversed_banner(mask,words))


class TestEditingGoal(unittest.TestCase):
    def test_paragraph_join_and_table(self):
        def line(y,text):
            b=Box(45,y,530,y+11)
            return Line(b,[Token(b,text,11)])
        pg=Page(1,600,800,lines=[line(40,'A long paragraph goes'),line(57,'on for more text.')])
        pg.tables=[Grid([45,180,530],[90,126],{(0,0):Cell(0,0,across=2,tokens=[
            Token(Box(47,95,157,110),'Merged cell',11)])})]
        fixed=build([pg])
        self.assertTrue(list(fixed._element.body.iter(qn('w:br'))))
        free=build([pg],editable=True)
        self.assertIn('A long paragraph goes on for more text.',[p.text for p in free.paragraphs])
        self.assertEqual(free.tables[0].cell(0,1).text,'Merged cell')
        self.assertFalse(list(free._element.body.iter(qn('w:br'))))
        self.assertEqual(pg.regions[-1]['type'],'natural-flow')

    def test_spaces_and_fallback(self):
        self.assertEqual(space('中','文'),'')
        self.assertEqual(space('word','wrap'),' ')
        self.assertEqual(space('слово','второе'),' ')
        self.assertEqual(Options().goal,'faithful')
        with self.assertRaises(ValueError):Options(goal='unknown')
        page=Page(1,595,842)
        build([page],editable=True)
        self.assertEqual(page.regions[-1]['type'],'flow-fallback')

    def test_reused_session_has_bounded_lifetime(self):
        ctor=Mock(side_effect=object)
        with batch_models():
            one=session('model',ctor)
            self.assertIs(session('model',ctor),one)
        self.assertIsNot(session('model',ctor),one)

    def test_auto_image_cache_restores_profile_and_copies_rows(self):
        ocr=LocalOCR(language='auto')
        ocr.profiles=SimpleNamespace(active=True,select=Mock())
        ocr.language='ru'
        model=Mock(return_value=([[1,'Тест',.96]],0))
        img=np.zeros((12,20,3),dtype=np.uint8)
        with patch.object(ocr,'ensure_model',return_value=model):
            ocr.read(img)[0][1]='edited'
            ocr.language='ko'
            self.assertEqual(ocr.read(img)[0][1],'Тест')
        ocr.profiles.select.assert_called_once_with('ru')
        self.assertEqual(ocr.hits,1)
        model.assert_called_once()
