"""Geometrically corroborated reading order for scans with discontinuous columns."""
from dataclasses import replace
from statistics import median
import re
import numpy as np
from .model import Box,Line,Picture,Token

def count(items):
    return sum(len(re.findall('[一-鿿]',t.text)) for t in items)

def ordered(items):
    return sorted(items,key=lambda t:(round(t.box.y/4),t.box.left))

def expand(page,b,n):
    return Box(max(0,b.left-n),max(0,b.top-n),min(page.width,b.right+n),min(page.height,b.bottom+n))

def clip(page,img,b):
    sx,sy=img.shape[1]/page.width,img.shape[0]/page.height
    return img[round(b.top*sy):round(b.bottom*sy),round(b.left*sx):round(b.right*sx)]

def picture(page,img,b,kind):
    from .extract import encode
    return Picture(b,encode(clip(page,img,b)),kind)

def protect_displays(page,img,regions):
    """Keep missed wide numbered equations intact, including their limits."""
    if page.tables or page.labels or any(r['type']=='reading-columns' for r in page.regions):return
    for r in regions:
        b=r.box
        if (r.kind!='display' or r.score<.91 or b.w<.37*page.width or b.h>.1*page.height or
            not b.left<page.width/2<b.right):continue
        labels=[v.box for v in regions if v.kind=='number' and v.score>.9 and
                b.top<v.box.y<b.bottom and v.box.left>b.right and v.box.left>.72*page.width]
        if len(labels)!=1:continue
        rect=expand(page,b.union(labels[0]),1.4)
        previous=[v for v in page.regions if v['type'].startswith('scan-equation')
                  and Box(*v['bbox']).overlap(rect)>.25]
        # A projection often finds only the numbered last line of a system.
        # Never cover an editable equation or a complete retained block.
        if any(v['type']!='scan-equation-image' or rect.overlap(Box(*v['bbox']))>.57
               or Box(*v['bbox']).overlap(rect)<.94 for v in previous):continue
        if any(pic.box.overlap(rect)>.03 and (pic.kind not in ('detail','math-block') or pic.box.overlap(rect)<.78)
               for pic in page.pictures):continue
        rows=[l for l in page.lines if rect.contains(l.box.x,l.box.y)]
        if not rows or any(l.equation or l.box.overlap(rect)<.7 or re.search('[一-鿿]',l.text) for l in rows):continue
        if any(l not in rows and l.box.overlap(rect)>.05 for l in page.lines):continue
        # The usual projection misses wide equations when the number
        # directly follows the last symbol. Require a separate number box
        # and corroborate its value from the original OCR row.
        from .scanmath16 import margin_label
        label=margin_label(regions,b,page.width,[l for l in rows if '=' in l.text])
        if (not previous and label and b.w>.52*page.width and
            b.h<.05*page.height and r.score>=.95 and len(rows)<=3 and
            not any(v.kind in ('image','table','seal') and rect.overlap(v.box)>.08 for v in regions)):
            from .vision import matched_crop,recognize_formula
            import cv2
            size=min(10.,max(8.,min(l.size for l in rows)))
            patch=matched_crop(page,cv2.cvtColor(img,cv2.COLOR_BGR2GRAY),regions,b)
            got=None
            if patch is not None:
                try:got=recognize_formula(patch,size)
                except Exception:page.warnings.append('宽公式识别不可用，按原图保留。')
            if got and got[2]>=.98:
                xml,tex,score=got
                line=Line(b,[Token(b,tex,size)],equation=xml,label=label)
                page.lines=sorted([l for l in page.lines if l not in rows]+[line],key=lambda l:l.box.top)
                page.pictures=[v for v in page.pictures if v.box.overlap(rect)<.78]
                page.regions.append(dict(type='scan-equation',bbox=list(b),label=label,score=score,model='Pix2Text'))
                page.review.append(dict(reason='formula-verify',bbox=list(b),text=tex))
                continue
        pic=picture(page,img,rect,'math-block')
        page.pictures=[v for v in page.pictures if v.box.overlap(rect)<.78]+[pic]
        page.lines=[l for l in page.lines if l not in rows]
        page.regions=[v for v in page.regions if v not in previous]
        page.regions.append(dict(type='scan-equation-image',bbox=list(rect),label=previous[0].get('label','') if previous else ''))
        page.review.append(dict(reason='formula-uncertain',text='宽公式保留原图，请核对。',bbox=list(rect)))

def spread(page,tokens,regions):
    # Require a gutter through the illustration and text layers.
    if page.width<page.height*1.13 or sum(r.kind=='image' for r in regions)<4:return
    if sum(r.kind=='subtitle' for r in regions)<3:return
    for frac in (.5,.49,.51,.48,.52):
        cut=page.width*frac
        if any(t.box.left+1<cut<t.box.right-1 for t in tokens):continue
        if any(r.box.left+5<cut<r.box.right-5 for r in regions if r.kind=='image'):continue
        sides=[[t for t in tokens if (t.box.x<cut)==s] for s in (True,False)]
        if min(map(len,sides))<8 or min(map(count,sides))<30:continue
        return ordered(sides[0])+ordered(sides[1]),page.pictures,dict(kind='spread',columns=2,cut=cut)

def clean_display_edges(page,img,b,words):
    """Trim neighbouring text only across a clear gap with ink crossing the crop."""
    import cv2
    if b.h<24:return b
    sy=img.shape[0]/page.height
    sx=img.shape[1]/page.width
    top,end=round(b.top*sy),round(b.bottom*sy)
    pad=max(3,round(3*sy))
    if top<pad or end+pad>img.shape[0]:return b
    tile=img[top-pad:end+pad,round(b.left*sx):round(b.right*sx)]
    gray=cv2.cvtColor(tile,cv2.COLOR_BGR2GRAY)
    ink=gray<float(np.median(gray))-45
    def trim(edge,reverse):
        rows=ink[::-1] if reverse else ink
        if not any(t.box.x>b.left and t.box.x<b.right and
                   abs((t.box.top if reverse else t.box.bottom)-edge)<=6 and
                   re.search('[一-鿿]',t.text) for t in words):return 0
        hit=rows[pad]&rows[pad-1]
        if hit.sum()<5 or (hit&rows[pad-2]).sum()<3:return 0
        occupied=rows[pad:pad+min(round(6*sy),round((end-top)*.16))+2].any(axis=1)
        gaps=np.flatnonzero(~occupied[:-1] & ~occupied[1:])
        if not len(gaps):return 0
        stop=int(gaps[0])+1
        if not rows[pad+stop:pad+stop+pad*2].any():return 0
        return stop
    upper,lower=trim(b.top,False),trim(b.bottom,True)
    return b._replace(top=(top+upper)/sy if upper else b.top,bottom=(end-lower)/sy if lower else b.bottom)

def journal(page,img,tokens,regions,art):
    displays=[r.box for r in regions if r.kind=='display' and r.score>.88]
    if len(displays)<2 or art.w<.46*page.width:return
    captions=[r.box for r in regions if r.kind=='caption' and abs(r.box.top-art.bottom)<.04*page.height]
    texts=[r.box for r in regions if r.kind=='text' and r.box.w>.25*page.width]
    if not captions or len(texts)<4:return
    left=[b.right for b in texts if b.x<.45*page.width]
    right=[b.left for b in texts if b.x>.55*page.width]
    if not left or not right or max(left)>=min(right):return
    cut=(max(left)+min(right))/2
    if any(b.left<cut<b.right for b in displays):return
    boxes=[(expand(page,art,1),'illustration')]
    for b in displays:
        for r in regions:
            if (r.kind=='number' and b.top<r.box.y<b.bottom and 0<r.box.left-b.right<.09*page.width
                and (r.box.x<cut)==(b.x<cut)):b=b.union(r.box)
        boxes.append((expand(page,b,1.5),'math-block'))
    if any(p.kind=='red-ink' and p.box.overlap(boxes[0][0])<.8 for p in page.pictures):return
    rows=[[] for _ in range(7)]
    bottom=max(b.bottom for b in captions)+2
    for t in tokens:
        b=t.box
        if any(rect.contains(b.x,b.y) and b.overlap(rect)>.5 for rect,_ in boxes):continue
        if any(r.kind in ('header','footer','folio') and r.box.contains(b.x,b.y,1) for r in regions):
            row=0 if b.y<art.y else 6
        elif art.bottom-1<=b.y<=bottom:row=3
        else:
            if b.left<cut-1 and b.right>cut+1:return
            row=(1 if b.y<art.top else 4)+int(b.x>cut)
        rows[row].append(t)
    if any(not rows[i] for i in (1,2,4,5)):return
    result=[t for row in rows for t in ordered(row)]
    if count(result)<.95*count(tokens):return
    pics=[picture(page,img,clean_display_edges(page,img,b,result) if k=='math-block' else b,k)
          for b,k in boxes]
    return result,pics,dict(kind='journal',columns=2,cut=cut)

def read_column(page,img,b,ocr,pitch):
    from .extract import safe_text
    from .reread18 import traces
    crop=clip(page,img,b)
    scale=[b.w/crop.shape[1],b.h/crop.shape[0]]
    words=[]
    for pts,text,score in ocr.read(np.ascontiguousarray(crop),classify=False):
        text=safe_text(text).strip()
        pts=np.asarray(pts)*scale+[b.left,b.top]
        rect=Box(*map(float,[*pts.min(0),*pts.max(0)]))
        if not text or rect.w<2 or rect.h<2 or score<.55:continue
        size=min(rect.h*.88,rect.w/sum(1 if ord(c)>255 else .55 for c in text))
        words.append(Token(rect,text,max(5,size),confidence=float(score)))
    # On curved newsprint a detector can miss entire groups of baselines.
    # Confirm only missing rows with the recognizer, without another full detection.
    if len(words)*pitch*1.45<b.h:
        local=[replace(t,box=t.box.offset(-b.left,-b.top)) for t in words]
        missing=list(traces(crop,Box(0,0,b.w,b.h),local,pitch_px=.95*pitch/scale[0]))[:28]
        for (rect,_),(text,score) in zip(missing,ocr.read_cells([v for _,v in missing])):
            rect=rect.offset(b.left,b.top)
            text=safe_text(text).strip()
            if (score<.85 or len(re.findall('[一-鿿]',text))<5 or
                any(abs(t.box.y-rect.y)<pitch*.63 for t in words)):continue
            words.append(Token(rect,text,pitch,confidence=float(score)))
    return ordered(words)

def news(page,img,tokens,regions,art,ocr):
    # Cluster narrow text by the *left* edge. The last column can widen below a vertical title.
    narrow=[r.box for r in regions if r.kind=='text' and r.score>.9 and
            .085*page.width<r.box.w<.28*page.width and r.box.top>.14*page.height]
    if len(narrow)<20 or not any(r.kind in ('title','vertical') and r.box.h>4*r.box.w for r in regions):return
    groups=[]
    for b in sorted(narrow,key=lambda b:b.left):
        if not groups or b.left-groups[-1][0].left>page.width*.02:groups.append([])
        groups[-1].append(b)
    if not 4<=len(groups)<=9 or any(len(g)<2 for g in groups):return
    bounds=[]
    for g in groups:
        b=g[0]
        for item in g[1:]:b=b.union(item)
        if b.overlap(art)>.01 or (bounds and bounds[-1].right>b.left+1):return
        bounds.append(b)
    if any(p.kind=='red-ink' and p.box.overlap(art)<.5 for p in page.pictures
           if not any(r.kind=='header_image' and p.box.overlap(r.box)>.6 for r in regions)):return
    result=[]
    columns=[]
    widths=[t.box.w/len(t.text) for t in tokens if len(re.findall('[一-鿿]',t.text))>=8 and
            any(t.box.overlap(b)>.88 for b in bounds)]
    if len(widths)<8:return
    pitch=median(widths)
    for b in bounds:
        lines=read_column(page,img,expand(page,b,1),ocr,pitch)
        old=[t for t in tokens if b.contains(t.box.x,t.box.y,1) and t.box.overlap(b)>.88]
        if not lines or count(lines)<.94*count(old) or median(t.confidence for t in lines)<.83:return
        columns.append(lines)
    for t in tokens:
        b=t.box
        if b.overlap(art)>.6 or sum(b.overlap(r) for r in bounds)>.36:continue
        result.append(t)
    # Do not place the vertical title after its own article.
    vertical=[t for t in result if t.box.h>3*t.box.w]
    words=ordered(t for t in result if t not in vertical)
    for b,lines in zip(bounds,columns):
        words.extend(t for t in vertical if b.left<t.box.x<=b.right)
        words.extend(lines)
    words.extend(t for t in vertical if not any(b.left<t.box.x<=b.right for b in bounds))
    if count(words)<count(tokens):return
    pics=[picture(page,img,expand(page,art,.7),'illustration')]
    for r in regions:
        if r.kind=='header_image' and r.score>.87 and r.box.bottom<.2*page.height:
            rect=expand(page,r.box,1.8)
            if any(0<t.box.overlap(rect)<.7 for t in words):continue
            words=[t for t in words if t.box.overlap(rect)<.7]
            pics.append(picture(page,img,rect,'masthead'))
    return words,pics,dict(kind='news',columns=len(columns))

def arrange(page,img,regions,ocr):
    if (page.tables or page.labels or page.rotation or page.mode!='scan' or
        any(r.kind in ('seal','table','chart') for r in regions) or
        any(p.kind not in ('detail','red-ink') for p in page.pictures)):return
    tokens=[t for line in page.lines for t in line.tokens if t.text.strip()]
    if len(tokens)<16:return
    result=spread(page,tokens,regions)
    if not result:
        images=[r.box for r in regions if r.kind=='image' and r.score>.87
                and r.box.w>.26*page.width and r.box.h>.11*page.height]
        if len(images)!=1 or sum(r.kind=='image' for r in regions)!=1:return
        result=journal(page,img,tokens,regions,images[0]) or news(page,img,tokens,regions,images[0],ocr)
    if not result:return
    words,pics,layout=result
    if layout['kind']=='journal':
        from .figure_text import release
        import cv2
        try:
            art,labels=release(page,img,pics[0],tokens,ocr)
        except (RuntimeError,OSError,ValueError,cv2.error):
            page.warnings.append('图内文字复读失败，保留整张原图。')
        else:
            if labels:
                pics[0]=art
                page.labels.extend(labels)
                layout['editable_labels']=len(labels)
                for l in labels:
                    page.review.append(dict(reason='figure-label',text=l.text,bbox=list(l.box)))
                page.warnings.append(f'图内 {len(labels)} 处文字已转为可编辑文本框，请核对拼写和位置。')
    if layout['kind']=='news':
        for t in words:
            if t.confidence is not None and (t.confidence<.86 or re.search(r'\d',t.text)):
                page.review.append(dict(reason='column-review',bbox=list(t.box),text=t.text[:80],
                                        confidence=round(t.confidence,3)))
    page.lines=[Line(t.box,[t]) for t in words]
    page.pictures=pics
    for pic in pics:
        if pic.kind=='math-block':
            page.regions.append(dict(type='scan-equation-image',bbox=list(pic.box)))
            page.review.append(dict(reason='formula-uncertain',bbox=list(pic.box),text='多栏公式保留原图，请核对。'))
    page.warnings.append('已按分栏顺序定位文字，未确认的图内标签按图保留。大段增删后请检查相邻行。')
    return dict(type='vision-frames',**layout)

def vertical_page(page,tokens):
    """Keep fragments of a column together, including columns interrupted by punctuation."""
    groups=[]
    for t in sorted(tokens,key=lambda t:-t.box.x):
        b=t.box
        if groups and abs(groups[-1][0].box.x-b.x) < .52*min(b.w,groups[-1][0].box.w):
            groups[-1].append(t)
        else:
            groups.append([t])
    page.lines=[Line(t.box,[t]) for g in groups for t in sorted(g,key=lambda t:t.box.top)]
    page.regions.append(dict(type='vision-frames',kind='vertical',columns=len(groups)))
    page.warnings.append('按竖排从右向左还原。请核对旧字形、标点及图文交界处。')


def write_column(doc,token,text):
    # One movable paragraph per detected line avoids hundreds of floating objects.
    from docx.shared import Pt
    from .writer import tag,twips,styled
    b=token.box
    pitch=b.h/len(text)
    size=max(3,min(52,pitch*.84,b.w*.88))
    p=doc.add_paragraph()
    width=max(size*1.3,b.w)
    p._p.get_or_add_pPr().append(tag('framePr',w=twips(width),hAnchor='page',vAnchor='page',
        x=twips(max(0,b.x-width/2)),y=twips(max(0,b.top)),wrap='around',vSpace=0,hSpace=0,anchorLock=1))
    p.alignment=1
    p.paragraph_format.line_spacing=Pt(max(3,pitch))
    styled(p.add_run('\n'.join(text)),token,size)


def write(doc,page):
    """Native paragraphs in logical order. Page-relative frames retain the original coordinates."""
    from docx.shared import Pt
    from .writer import tag,twips,write_line
    if any(r.get('kind') in ('native-script','parallel-script') for r in page.regions):
        from .multiscript_layout import write as write_script
        return write_script(doc,page)
    columns=any(r.get("kind")=="vertical" for r in page.regions)
    for line in page.lines:
        token=line.tokens[0]
        vertical=token.box.h>3*token.box.w and len(token.text)>2
        text=''.join(token.text.split()) if vertical else token.text
        b=token.box
        if columns and text and b.h>1.45*b.w and len(text)>1:
            write_column(doc,token,text)
            continue
        if vertical and text:
            pitch=b.h/len(text)
            parts=[(Box(b.left,b.top+i*pitch,b.right,b.top+(i+1)*pitch),c) for i,c in enumerate(text)]
        else:parts=[(b,text)]
        for b,txt in parts:
            units=sum(.55 if ord(c)<256 or 0x400<=ord(c)<=0x52f else 1 for c in txt)
            size=max(4,min(b.h*.82,(b.w+.5)/max(1,units),52))
            size=round(size*2)/2
            t=replace(token,box=b,text=txt,size=size)
            p=doc.add_paragraph()
            x=max(0,b.left)
            # LibreOffice substitutes wider glyphs in mixed CJK/Latin runs.
            # Allow the extra width only where it cannot reach another column.
            slack=1.7
            if not vertical and re.search('[A-Za-z0-9%]',txt):
                gap=min([u.box.left-b.right for u in page.lines if u.box.left>=b.right and
                         abs(u.box.y-b.y)<b.h*.6]+[page.width-b.right])
                slack=max(slack,min(gap*.85,size*1.75))
            w=max(2,min(page.width-x-.5,b.w+slack))
            y=max(0,b.y-.58*size)
            p._p.get_or_add_pPr().append(tag('framePr',w=twips(w),hAnchor='page',vAnchor='page',
                x=twips(x),y=twips(y),wrap='around',vSpace=0,hSpace=0,anchorLock=1))
            p.paragraph_format.line_spacing=Pt(size*1.14)
            write_line(p,Line(b,[t]),w,True,stretch=.96)
