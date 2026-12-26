"""Editable position frames for Hangul vector brochures and dense parallel columns."""
from dataclasses import replace
from functools import lru_cache
import re
from statistics import median

import numpy as np
from .geometry import as_lines
from .model import Line,Picture


def columns(words,width,height):
    """Require repeated long lines on each side and few lines crossing the gutter."""
    body=[t for t in words if len(t.text.strip())>=11 and t.box.w>=.16*width
          and .08*height<t.box.y<.93*height]
    if len(body)<26:return
    for count in (3,2):
        step=width/count
        # The printable area has its own margins. A third of the physical
        # page can lie inside the first column rather than in the gutter.
        axes=[]
        for j in range(1,count):
            def crossings(x):
                return (sum(t.box.left+1<x<t.box.right-1 for t in body),abs(x-step*j))
            axes.append(min(np.linspace(step*j-.065*width,step*j+.065*width,43),key=crossings))
        groups=[[] for _ in range(count)]
        for t in body:
            if not any(t.box.left+3<cut<t.box.right-3 for cut in axes):
                groups[sum(t.box.x>cut for cut in axes)].append(t)
        if (sum(map(len,groups))<len(body)*.76 or min(map(len,groups))<10 or
            any(max(t.box.y for t in g)-min(t.box.y for t in g)<.28*height for g in groups)):
            continue
        # Find the actual whitespace between aligned starts rather than snapping
        # to the mathematical centre (asymmetric margins and three columns).
        cuts=[]
        for a,b in zip(groups,groups[1:]):
            left=float(np.percentile([t.box.right for t in a],86))
            right=float(np.percentile([t.box.left for t in b],14))
            if left>right+2:break
            cuts.append((left+right)/2)
        if len(cuts)==len(axes):return cuts


def order(words,cuts):
    if not cuts:return [t for line in as_lines(words) for t in line.tokens]
    body=[t for t in words if not any(t.box.left+2<c<t.box.right-2 for c in cuts)]
    runs=[[] for _ in range(len(cuts)+1)]
    out=[]
    def flush():
        for g in runs:
            out.extend(t for line in as_lines(g) for t in line.tokens)
            g.clear()
    ids={id(t) for t in body}
    for t in sorted(words,key=lambda t:(t.box.y,t.box.left)):
        if id(t) not in ids:
            flush()
            out.append(t)
        else:runs[sum(t.box.x>c for c in cuts)].append(t)
    flush()
    return out


def frames(page,words,cuts,kind):
    page.lines=[Line(t.box,[t]) for t in order(words,cuts)]
    page.regions.append(dict(type='vision-frames',kind=kind,columns=1+len(cuts)))
    page.warnings.append('已保留插图和定位文字。大段增删后请检查邻行和列序。')


def _native_rows(tokens):
    """A neighbouring column with staggered baselines must not bridge two rows."""
    row=[]
    for token in sorted(tokens,key=lambda t:t.box.y):
        if row and abs(token.box.y-row[0].box.y)>max(.6,.22*token.size):
            yield sorted(row,key=lambda t:t.box.left)
            row=[]
        row.append(token)
    if row:yield sorted(row,key=lambda t:t.box.left)


def native_words(tokens,language):
    out=[]
    # Small two-line labels beside large titles otherwise share a line box.
    sizes={}
    for token in tokens:sizes.setdefault(round(token.size*2),[]).append(token)
    for line in (line for same in sizes.values() for line in _native_rows(same)):
        group=[]
        def emit():
            if not group:return
            text=re.sub(r'[\t\n\r]+',' ',''.join(t.text for t in group))
            if text.strip():
                t=next(u for u in group if u.text.strip())
                b=group[0].box
                for u in group[1:]:b=b.union(u.box)
                out.append(replace(t,box=b,text=text,font='Malgun Gothic' if language=='ko' else 'Arial',
                                   size=median(u.size for u in group)))
            group.clear()
        for t in line:
            if group:
                last=group[-1]
                gap=t.box.left-last.box.right
                if (gap>max(4,t.size*.85) or abs(t.size-last.size)>1.8 or
                    (last.color!=t.color and t.text.strip() and last.text.strip())):
                    emit()
                elif gap>.2*t.size and not last.text.endswith(' ') and not t.text.startswith(' '):
                    group.append(replace(t,box=type(t.box)(last.box.right,t.box.top,t.box.left,t.box.bottom),text=' '))
            group.append(t)
        emit()
    return out


def native(page,pg,raster,tokens,options,bounds,render,encode):
    if (max(page.width,page.height)>1584 or not 80<=len(tokens)<=18000 or
        pg.rotation):
        return False
    text=''.join(t.text for t in tokens)
    if len(re.findall('[가-힣]',text))>=40:language='ko'
    elif len(re.findall('[А-Яа-яЁё]',text))>=180:language='ru'
    else:return False
    if (any(t.rotated or t.field_fill for t in tokens) or
        any(getattr(a.get('data',{}).get('Subtype'),'name','')!='Link' for a in pg.annots)):
        return False
    illustrated=language=='ko' and len(pg.curves)>=40
    if not illustrated and len(text)<900:return False
    if len(pg.lines)>35 and not illustrated:return False
    words=native_words(tokens,language)
    if not 2<=len(words)<=480:return False
    cuts=columns(words,page.width,page.height)
    if not illustrated and not cuts:return False
    # Preserve true editable tables. A collection of decorative shapes may
    # contain rectangles but does not have a matrix of populated cells.
    from .tables import vector_tables
    for grid in vector_tables(pg,*pg.cropbox[:2],[],raster):
        if grid.cols>=2 and grid.rows>=2:
            filled=sum(any(grid.bounds(c).contains(t.box.x,t.box.y) for t in words) for c in grid.cells.values())
            if filled>=max(3,len(grid.cells)*.4):return False
    bg=render(raster,min(165,options.dpi),hide_text=True)
    # PDF spot colours and indexed palettes may decode as white in PDFMiner.
    # Compare the ink and paper at the same coordinates, including reversed titles.
    original=render(raster,min(165,options.dpi))
    for t in words:
        x,y,r,b=(round(v*s) for v,s in zip(t.box,[bg.shape[1]/page.width,bg.shape[0]/page.height]*2))
        crop=np.s_[max(y,0):b,max(x,0):r]
        pixels=original[crop]
        if not pixels.size:continue
        delta=np.abs(pixels.astype(np.int16)-bg[crop]).max(2)
        high=delta.max()
        if high>=24:
            ink=np.median(pixels[delta>=.88*high],axis=0)
            t.color=''.join(f'{round(channel):02X}' for channel in ink[::-1])
    if (bg<236).any():
        page.pictures.append(Picture(bounds,encode(bg),'vector-illustration'))
    page.mode='mixed'
    frames(page,words,cuts or [],'native-script')
    page.regions.append(dict(type='native-script',language=language))
    return True


def split_gutters(words,cuts,page,img,ocr):
    """Re-read joined OCR lines only where a clean gutter crosses the text box."""
    from .model import Box
    h,w=img.shape[:2]
    sx,sy=w/page.width,h/page.height
    crops=[]
    proposals=[]
    for i,t in enumerate(words):
        b=t.box
        if not .09*page.height<b.y<.95*page.height or len(t.text)<20:continue
        edges=[x for x in cuts if b.left+12<x<b.right-12]
        if not edges:continue
        top,bot=max(0,round(b.top*sy)),min(h,round(b.bottom*sy))
        if bot-top<7:continue
        if any((img[top:bot,round(x*sx)-2:round(x*sx)+3]<168).mean()>.1 for x in edges):continue
        pieces=[]
        for left,right in zip([b.left]+edges,edges+[b.right]):
            lo,hi=max(0,round(left*sx)),min(w,round(right*sx))
            crop=img[top:bot,lo:hi]
            if crop.shape[1]<8:break
            # The gap used to split joined lines is not printable width.
            # Otherwise Word stretches short runs up to the adjacent column.
            ink=np.flatnonzero((crop<168).any(axis=(0,2)))
            if ink.size<3:break
            l=max(left,(lo+ink[0]-1)/sx)
            r=min(right,(lo+ink[-1]+2)/sx)
            pieces.append((Box(float(l),b.top,float(r),b.bottom),crop))
        if len(pieces)==len(edges)+1:
            proposals.append((i,t,len(crops),[box for box,_ in pieces]))
            crops.extend(piece for _,piece in pieces)
    if not crops:return
    results=ocr.read_cells(crops)
    for i,t,start,boxes in reversed(proposals):
        parts=results[start:start+len(boxes)]
        length=sum(len(txt) for txt,_ in parts)
        if (.82*len(t.text)<=length<=1.24*len(t.text) and
                all(txt.strip() and score>=.72 for txt,score in parts)):
            words[i:i+1]=[replace(t,box=b,text=txt.strip(),confidence=score)
                          for b,(txt,score) in zip(boxes,parts)]


def panel_gutter(page,words,img):
    """Unequal illustrated sidebars have a short second column on pastel paper."""
    if not 25<=len(words)<=220 or page.rotation:return
    sample=img[::6,::6]
    if ((sample.min(axis=2)>168)&(np.ptp(sample,axis=2)>12)).mean()<.20:return
    body=[t.box for t in words if .14*page.height<t.box.y<.84*page.height]
    cut=page.width/2
    if any(b.left-4<cut<b.right+4 for b in body):return
    for side in (True,False):
        group=[b for b in body if (b.x>cut)==side and b.w>.12*page.width]
        if len(group)<6 or max(b.y for b in group)-min(b.y for b in group)<.13*page.height:return
    return cut


def scanned(page,words,grids,lang,source,bounds,encode,ocr):
    framed=lang=='en' and any(r.get('type')=='brochure-columns' for r in page.regions)
    if (not framed and lang not in ('ru','ko')) or not 30<=len(words)<=440 or page.rotation:return False
    cuts=columns(words,page.width,page.height)
    if not cuts and not grids and lang=='ko':
        cut=panel_gutter(page,words,source)
        if cut:cuts=[cut]
    if not cuts:return False
    # A thin outer frame with large merged regions may be a brochure.
    # Never collapse ordinary tables or nested structures.
    if grids and (len(grids)!=1 or any(c.nested for c in grids[0].cells.values())
                  or grids[0].cols>5 or grids[0].rows>8 or len(grids[0].cells)>12
                  or grids[0].box.h<page.height*.7
                  or not any(c.across==grids[0].cols and c.down>=2 for c in grids[0].cells.values())):
        return False
    if len(cuts)>1:split_gutters(words,cuts,page,source,ocr)
    bg=source.copy()
    h,w=bg.shape[:2]
    # A symbol cluster next to a compact monogram is artwork. Keep the
    # emblem on the original plate and retain its reading in the review.
    icons=[t for t in words if t.box.bottom<.12*page.height and
           re.fullmatch(r'[*★☆•●✶]{2,}',t.text)]
    def emblem(t):
        if t in icons:return True
        b=t.box
        return (b.bottom<.13*page.height and b.h>.027*page.height
                and re.fullmatch(r'[A-Z]{2,5}',t.text)
                and any(b.top<q.box.y<b.bottom and 0<q.box.left-b.right<b.h for q in icons))
    if icons:
        embedded=[t for t in words if emblem(t)]
        page.regions.append(dict(type='logo-image',labels=[t.text for t in embedded]))
        words=[t for t in words if t not in embedded]
    for t in words:
        b=t.box
        x=max(0,int(b.left*w/page.width)-1)
        y=max(0,int(b.top*h/page.height)-1)
        rect=bg[y:int(b.bottom*h/page.height)+2,x:int(b.right*w/page.width)+2]
        if not rect.size:continue
        # Erase recognized ink on its local paper colour. Inverted titles
        # need a light foreground on the original dark background.
        paper=np.median(rect[::2,::2],axis=(0,1))
        if (paper.mean()<154 and np.percentile(rect,96)>215 and
            (rect.min(axis=2)>185).mean()>.025):
            t.color='FFFFFF'
        else:paper=np.percentile(rect[::2,::2],88,axis=(0,1))
        rect[:]=paper
        if t.confidence<.86 or re.search(r'\d',t.text):
            page.review.append(dict(reason='low-confidence' if t.confidence<.86 else 'number',
                                    bbox=list(b),confidence=round(t.confidence,3),text=t.text[:80]))
    page.pictures.append(Picture(bounds,encode(bg),'scan-illustration'))
    frames(page,words,cuts,'parallel-script')
    return True


@lru_cache(maxsize=16)
def metrics(font,bold):
    from PIL import ImageFont
    filename={'Arial':('arial.ttf','arialbd.ttf'),'Malgun Gothic':('malgun.ttf','malgunbd.ttf')}
    try:return ImageFont.truetype(filename[font][bool(bold)],80)
    except (KeyError,OSError):return None


def write(doc,page):
    from docx.shared import Pt
    from .writer import tag,twips,styled,width
    for line in page.lines:
        t=line.tokens[0]
        b=t.box
        size=max(3.5,min(t.size,b.h*(.80 if t.confidence is not None else 1.),64))
        size=round(size*2)/2
        face=metrics(t.font,t.bold)
        measured=face.getlength(t.text)*size/80 if face else width(replace(t,size=size))
        # A small reserve avoids trailing punctuation wrapping in Word.
        scale=max(45,min(126,round(96*b.w/max(1,measured))))
        w=max(2,min(page.width-b.left,b.w+max(2,size*.75)))
        p=doc.add_paragraph()
        p._p.get_or_add_pPr().append(tag('framePr',w=twips(w),hAnchor='page',vAnchor='page',
            x=twips(max(0,b.left)),y=twips(max(0,b.y-.6*size)),wrap='around',vSpace=0,hSpace=0,anchorLock=1))
        p.paragraph_format.line_spacing=Pt(size*1.17)
        styled(p.add_run(t.text),t,size,scale)
