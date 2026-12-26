"""Narrow retries after OCR. Preserve the first reading when checks disagree."""
import re
from decimal import Decimal
import cv2
import numpy as np
from .model import Box,Token,Picture
from .refine import patch


def diagonal_labels(img,region,grids,words,page,encode,protected):
    """Keep repeated slanted graphic fragments in the original image layer.

    A 45-degree watermark OCR box can span multiple horizontal baselines.
    Only reclassify it with repeated, similarly angled evidence outside tables.
    """
    found=[]
    for t in words:
        b=t.box
        if (t.confidence is None or b.h<26 or not .60<b.w/b.h<1.60 or
                not re.fullmatch('[一-鿿]{2,12}',t.text) or any(b.overlap(g.box)>0 for g in grids)
                or any(b.overlap(a) for a in protected)
                or any(t is not u and b.overlap(u.box) for u in words)):
            continue
        roi,_=patch(img,region,b)
        if roi is None:
            continue
        y,x=np.nonzero(roi[:,:,2]<160)
        if len(x)<60 or min(x.std(),y.std())<4:
            continue
        if np.corrcoef(x,y)[0,1]<-.65:
            found.append(t)
    if len(found)<3 or len({t.text for t in found})==len(found):
        return
    for t in found:
        roi,area=patch(img,region,t.box)
        ink=np.uint8(np.min(roi,axis=2)<223)*255
        page.pictures.append(Picture(area,encode(np.dstack((roi,ink))),'diagonal-artwork'))
        protected.append(area)
        words.remove(t)
        page.review.append(dict(reason='diagonal-artwork',text=t.text,bbox=list(t.box)))


def missing_heading(ocr,img,region,grids,words,page):
    """Find a line of unclaimed, thick printed strokes near a recognized heading."""
    h,w=img.shape[:2]
    sx,sy=w/region.w,h/region.h
    if min(sx,sy)<1.6 or min(region.h,region.w)<325:
        return
    headers=[t for t in words if t.box.y<region.top+.22*region.h and t.box.h>12
             and t.box.w>.20*region.w and t.confidence is not None and t.confidence>=.95]
    if not headers:
        return
    mask=np.uint8(img[:int(h*.245),:,2]<102)
    for token in [*words,*grids]:
        b=token.box
        x,y=round((b.left-region.left)*sx),round((b.top-region.top)*sy)
        mask[max(0,y-2):max(0,y+round(b.h*sy)+2),max(0,x-2):max(0,x+round(b.w*sx)+2)]=0
    # Eliminate uninterrupted vertical rules before grouping the remaining strokes.
    rule=cv2.morphologyEx(mask,cv2.MORPH_OPEN,np.ones((round(28*sy),1),np.uint8))
    mask[cv2.dilate(rule,np.ones((3,3),np.uint8))>0]=0
    k=max(2,round(1.05*sx))
    body=cv2.morphologyEx(mask,cv2.MORPH_OPEN,np.ones((k,k),np.uint8))
    kx,ky=2*round(3.8*sx)+1,2*round(1.8*sy)+1
    joined=cv2.dilate(body,np.ones((ky,kx),np.uint8))
    candidates=[]
    for contour in cv2.findContours(joined,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,a,b=cv2.boundingRect(contour)
        x,y=x+kx//2,y+ky//2
        a,b=a-kx+1,b-ky+1
        if not (.24*w<a<.85*w and 11*sy<b<27*sy and a>6*b
                and y>b/3 and abs(x+.5*a-.5*w)<.17*w):
            continue
        r=Box(region.left+x/sx,region.top+y/sy,region.left+(x+a)/sx,region.top+(y+b)/sy)
        if not any(1.05*r.h<r.y-t.box.y<4.5*r.h and abs(r.x-t.box.x)<region.w*.15 for t in headers):
            continue
        if any(r.overlap(t.box)>.01 or t.box.overlap(r)>.03 for t in [*words,*grids]):
            continue
        if not .08<body[y:y+b,x:x+a].mean()<.55:
            continue
        candidates.append((r,x,y,a,b))
    for r,x,y,a,b in sorted(candidates)[:2]:
        pad=round(.20*b)
        roi=img[y-pad:y+b+pad,max(0,x-3):x+a+2]
        cuts=[np.where(roi<95,roi,255),cv2.morphologyEx(roi,cv2.MORPH_CLOSE,np.ones((k,k),np.uint8))]
        pair=ocr.read_cells(cuts)
        record=dict(bbox=list(r),readings=[v[0] for v in pair])
        if len(pair)==2:
            text=pair[0][0]
            score=min(v[1] for v in pair)
            units=sum(1 if ord(c)>255 else .55 for c in text)
            if (pair[1][0]==text and score>=.965 and re.fullmatch(r'[0-9一-鿿]{7,40}',text)
                    and len(re.findall(r'[一-鿿]',text))>=5 and .66*units<a/b<1.48*units):
                size=round(2*min(r.w/units,r.h*1.07))/2
                words.append(Token(r,text,size,bold=True,confidence=score))
                page.review.append(dict(reason='heading-recovered',text=text,confidence=score,**record))
                continue
        page.review.append(dict(reason='heading-review',**record))


def check_prices(ocr,img,region,grids,words,page):
    """Confirm a contaminated decimal with two crops, column peers and a cross-foot.

    Values are never generated from arithmetic. Do not remove a unit, symbol,
    sign, or decimal, nor change any of the original digits.
    """
    for g in grids:
        if g.origin!='raster' or g.rows<4 or g.cols<3:
            continue
        cells={}
        for key,c in g.cells.items():
            if c.nested or c.across!=1 or c.down!=1:
                continue
            b=g.bounds(c)
            own=[t for t in words if b.contains(t.box.x,t.box.y)]
            if len(own)==1:
                cells[key]=(own[0],b)
        headers={}
        for (i,j),(t,b) in cells.items():
            if i>1:
                continue
            for key,term in enumerate(('数量','单价','总价|金额|小计')):
                if re.match(term,t.text):
                    headers[key]=j
        if len(set(headers.values()))!=3:
            continue
        q,p,total=[headers[i] for i in range(3)]
        for i in range(1,min(g.rows,200)):
            if not all((i,col) in cells for col in (q,p,total)):
                continue
            qty,t,amount=[cells[i,col][0] for col in (q,p,total)]
            match=re.fullmatch(r'(\d{1,10}\.\d{2})([A-Za-z一-鿿]{1,3})',t.text)
            if (not match or not re.search('[A-Za-z]',match[2]) or not re.search('[一-鿿]',match[2])
                    or re.search('元|万|亿|分|角|含|税|折|起|至|约|每|套|件|个|台|米|斤|吨|天|年|月|时',match[2])
                    or t.confidence is None or t.confidence>=.93
                    or not re.fullmatch(r'\d{1,7}',qty.text)
                    or not re.fullmatch(r'\d{1,14}\.\d{2}',amount.text)
                    or Decimal(qty.text)<=0 or Decimal(match[1])<=0
                    or Decimal(qty.text)*Decimal(match[1])!=Decimal(amount.text)):
                continue
            cell=cells[i,p][1]
            peers=[(other,b) for (r,col),(other,b) in cells.items()
                   if col==p and r!=i and other.text==match[1]
                   and other.confidence is not None and other.confidence>=.95
                   and abs(other.box.x-b.x)<.05*b.w and .17<other.box.w/b.w<.62]
            if not peers or t.box.overlap(cell)<.88:
                continue
            peer,b=peers[0]
            rel=peer.box.w/b.w
            cuts=[]
            for extra in (.025,.085):
                half=cell.w*(rel+extra)/2
                box=Box(cell.x-half,cell.top+1.45,cell.x+half,cell.bottom-1.45)
                roi,_=patch(img,region,box)
                if roi is not None and min(roi.shape[:2])>10:
                    cuts.append(roi)
            if len(cuts)!=2:
                continue
            pair=ocr.read_cells(cuts)
            if len(pair)!=2 or not all(s==match[1] and score>=.975 for s,score in pair):
                continue
            page.review.append(dict(reason='price-suffix-review',original=t.text,text=match[1],
                                    bbox=list(cell),row=i+1,column=p+1))
            t.text=match[1]
            t.box=t.box._replace(left=cell.x-cell.w*rel/2,right=cell.x+cell.w*rel/2)
