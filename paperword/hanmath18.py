"""Local ink analysis for printed Chinese chapter equations and journal spreads."""
import re
import cv2
import numpy as np
from .model import Box,Picture

HAN=re.compile('[一-鿿]')
INDEX=re.compile(r'[（(](\d{1,3}[.．]\d{1,3})[）)]$')

def chapter(page,gray):
    """A chapter number may sit on the other side of a large white gap.
    Estimate the page's text block, not the centre of a two-page photograph.
    """
    from .scanmath16 import equals_ink
    lines=page.lines
    labels=[l for l in lines if INDEX.search(l.text.strip())]
    if not labels:return
    body=[l for l in lines if len(HAN.findall(l.text))>=8]
    if len(body)<5:return
    h,w=gray.shape
    sx,sy=w/page.width,h/page.height
    left=np.percentile([l.box.left for l in body],20)
    right=np.percentile([l.box.right for l in body],65)
    width=right-left
    if width<.4*page.width or not any(abs(l.box.right-right)<.06*width for l in labels):return
    x0=max(0,int((left-1)*sx))
    x1=min(w,round((right+3)*sx))
    strip=gray[:,x0:x1]
    ys=np.flatnonzero((strip<145).sum(axis=1)>=max(3,.0016*(x1-x0)))
    for band in np.split(ys,np.flatnonzero(np.diff(ys)>sy*2.1)+1):
        if not len(band):continue
        y,b=int(band[0]),int(band[-1]+1)
        if not 6*sy<b-y<45*sy:continue
        rows=[l for l in lines if y/sy-2<=l.box.y<=b/sy+2]
        if not rows or any(l.box.top<y/sy-7 or l.box.bottom>b/sy+7 for l in rows):continue
        text=''.join(l.text for l in rows)
        if len(HAN.findall(text))>1 or re.search('[￥$£@]',text):continue
        pixels=np.flatnonzero((strip[y:b]<145).sum(axis=0)>=2)+x0
        if len(pixels)<5:continue
        start,end=int(pixels[0]),int(pixels[-1]+1)
        label=''
        if end/sx>right-width*.1:
            gaps=np.flatnonzero(np.diff(pixels)>.1*width*sx)
            match=next((INDEX.search(l.text.strip()) for l in rows if l in labels),None)
            if not match or not len(gaps) or pixels[gaps[-1]+1]/sx<right-.16*width:continue
            end=int(pixels[gaps[-1]]+1)
            label='('+match.group(1).replace('．','.')+')'
        elif not any(abs(l.box.y-y/sy)<page.height*.2 for l in labels):continue
        if abs((start+end)/sx-right-left)>.18*width or not .12*width*sx<end-start<.72*width*sx:continue
        if any(l.box.left<start/sx-8 or l.box.right>right+9 for l in rows):continue
        if not equals_ink(gray[y:b,start:end],sx):continue
        box=Box(start/sx,y/sy,end/sx,b/sy)
        if any(box.overlap(pic.box)>.22 and pic.kind!='detail' for pic in page.pictures):continue
        yield rows,box,label,gray[max(0,y-4):b+4,max(0,start-4):end+4]

def journal(page,img,gray):
    """Preserve isolated multiline displays between Chinese paragraphs in a column."""
    from .extract import encode
    from .geometry import as_lines
    from .scanmath16 import equals_ink
    tokens=[t for l in page.lines for t in l.tokens]
    w=page.width
    sx,sy=gray.shape[1]/w,gray.shape[0]/page.height
    def prose(t):return len(HAN.findall(t.text))>=6 and .19*w<t.box.w<.48*w
    sides=[[t for t in tokens if prose(t) and (t.box.x<w*.5)==s] for s in (True,False)]
    if min(map(len,sides))<7:return
    if not any(re.fullmatch(r'[(（]\d{1,3}[)）]',t.text.strip()) for t in tokens):return
    removed=set()
    for side in sides:
        left=float(np.percentile([t.box.left for t in side],15))
        right=float(np.percentile([t.box.right for t in side],85))
        if not w*.29<right-left<w*.45:continue
        x=max(0,round((left-1.5)*sx))
        r=min(gray.shape[1],round((right+2)*sx))
        bands=sorted([t for t in tokens if left-4<t.box.x<right+4 and len(HAN.findall(t.text))>=5],key=lambda t:t.box.y)
        for prev,next_ in zip(bands,bands[1:]):
            top=prev.box.bottom
            bottom=next_.box.top
            if not 25<bottom-top<78:continue
            local=[t for t in tokens if left<t.box.x<right and top<t.box.y<bottom]
            if len(local)<2 or any(len(t.text)>35 or HAN.search(t.text) for t in local):continue
            label=next((t.text for t in local if re.fullmatch(r'[(（]\d{1,3}[)）]',t.text.strip())
                        and t.box.x>right-.09*(right-left)),None)
            # In tall sum operators the lower bound is often read alone.
            limit=any(re.fullmatch(r'[a-zA-Z]\s*=\s*[01]',t.text.strip()) for t in local)
            if not label and not limit:continue
            a,b=round((top+.6)*sy),round((bottom-.6)*sy)
            ink=gray[a:b,x:r]
            if not ink.size:continue
            yy,xx=np.where(ink<140)
            if len(xx)<150 or np.ptp(yy)<19*sy or np.ptp(xx)<(r-x)*.52:continue
            # A thin stroke may be sampled as light grey on a physical scan.
            if not (limit or equals_ink(ink,sx*.84) or equals_ink(np.uint8(ink>=190)*255,sx)):continue
            area=Box(x/sx,a/sy,r/sx,b/sy)
            if any(t not in local and t.box.overlap(area)>.06 for t in tokens):continue
            if any(t.box.overlap(area)<.68 for t in local):continue
            if any(pic.kind!='detail' and pic.box.overlap(area)>.02 for pic in page.pictures):continue
            page.pictures=[pic for pic in page.pictures if pic.kind!='detail' or pic.box.overlap(area)<.65]
            page.pictures.append(Picture(area,encode(img[a:b,x:r]),'math-block'))
            removed.update(map(id,local))
            page.review.append(dict(reason='formula-uncertain',bbox=list(area),text='分栏公式已保留局部原图，请对照核实。'))
            page.regions.append(dict(type='scan-equation-image',bbox=list(area),label=label or ''))
    if removed:page.lines=as_lines([t for t in tokens if id(t) not in removed])
