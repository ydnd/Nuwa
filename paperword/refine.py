"""Second reading of isolated cells, plus conservative image retention for signed regions."""
from __future__ import annotations


import re
from statistics import median

import cv2
import numpy as np

from .model import Box, Picture, Token


_RANGE=re.compile(r'(?<![\d.+\-−])(\d{1,3}(?:\.\d+)?)[%％]一(\d{1,3}(?:\.\d+)?)[%％]')


def percent_ranges(words,page):
    """Correct only the ambiguous separator between two explicit percentages."""
    for t in words:
        if t.confidence is None or '一' not in t.text:
            continue
        def correct(match):
            if not 0<=float(match[1])<float(match[2])<=100:
                return match[0]
            replacement=match[0].replace('一','—')
            page.review.append(dict(reason='range-separator',bbox=list(t.box),
                                    original=match[0],text=replacement))
            return replacement
        t.text=_RANGE.sub(correct,t.text)


def printed_artwork(img,region,grids,words,page,encode,protected):
    """Keep an isolated row of dark round seals or a multilevel red heading together.

    Preserve the source pixels in situ, including overprinted dates. Never infer a
    covered value. Skip regions that intersect tables, protected fields or body lines.
    """
    from .ocr import red_mask
    h,w=img.shape[:2]
    sx,sy=w/region.w,h/region.h
    if min(region.h,region.w)<260 or min(sx,sy)<1.2:
        return
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    def shapes(mask,minimum,maximum):
        for contour in cv2.findContours(np.uint8(mask),cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
            x,y,ww,hh=cv2.boundingRect(contour)
            if not (minimum<=ww/sx<=maximum and minimum<=hh/sy<=maximum):
                continue
            b=Box(region.left+x/sx,region.top+y/sy,region.left+(x+ww)/sx,region.top+(y+hh)/sy)
            yield b,cv2.contourArea(contour)/(ww*hh),float(mask[y:y+hh,x:x+ww].mean())

    def keep(items,kind):
        box=items[0]
        for b in items[1:]:
            box=box.union(b)
        area=Box(box.left-3,box.top-3,box.right+3,box.bottom+3)
        if any(area.overlap(g.box)>0 for g in grids) or any(area.overlap(b)>0 for b in protected):
            return
        inside=[t for t in words if t.box.overlap(area)>.01]
        if any(t.box.overlap(area)<.66 or len(t.text)>23 for t in inside):
            return
        for t in inside:
            area=area.union(t.box)
        if any(t.box.overlap(area)>.01 for t in words if t not in inside):
            return
        px,area=patch(img,region,area,-2)
        if px is None or any(area.overlap(g.box)>0 for g in grids):
            return
        page.pictures.append(Picture(area,encode(px),kind))
        page.review.append(dict(reason=kind,bbox=list(area),count=len(items),
                                suppressed_ocr=[t.text for t in inside]))
        protected.append(area)
        words[:]=[t for t in words if t not in inside]

    seals=[b for b,ratio,density in shapes(gray<154,47,128)
           if .90<b.w/b.h<1.10 and .72<ratio<.82 and .12<density<.57]
    for b in seals:
        row=[a for a in seals if abs(a.y-b.y)<.12*b.h and abs(a.h-b.h)<.12*b.h]
        if 2<=len(row)<=5 and b==min(row,key=lambda a:a.left):
            keep(row,'monochrome-seal-row')
    red=red_mask(img)
    chars=[b for b,_,density in shapes(red,15,40)
           if b.bottom<region.top+.36*region.h and .22<density<.85 and .65<b.w/b.h<1.4]
    if 5<=len(chars)<=24:
        size=median(b.h for b in chars)
        extent=max(b.bottom for b in chars)-min(b.top for b in chars)
        if (1.5*size<extent<3.3*size and max(b.right for b in chars)-min(b.left for b in chars)>size*6
                and all(abs(b.h-size)<.24*size for b in chars)):
            keep(chars,'red-letterhead')


def patch(img,region,b,margin=0):
    h,w=img.shape[:2]
    x,y=(b.left-region.left)*w/region.w,(b.top-region.top)*h/region.h
    x0,y0=max(0,round(x)+margin),max(0,round(y)+margin)
    x1,y1=min(w,round(x+b.w*w/region.w)-margin),min(h,round(y+b.h*h/region.h)-margin)
    if x0>=x1 or y0>=y1:
        return None,None
    return img[y0:y1,x0:x1], Box(region.left+x0*region.w/w,region.top+y0*region.h/h,
                                  region.left+x1*region.w/w,region.top+y1*region.h/h)


def split_cell_lines(ocr,img,region,grids,words,page):
    """Read a line spanning two actual cells on either side of their common border.

    Only redistribute when the two readings exactly reproduce the original text.
    OCR confidence alone cannot authorize a change to a number.
    """
    from dataclasses import replace
    tasks=[]
    crops=[]
    for t in words:
        if t.confidence is None or len(t.text)<4 or t.box.w<3*t.box.h or len(tasks)>=60:
            continue
        for g in grids:
            if g.origin!='raster' or not g.box.contains(t.box.x,t.box.y):
                continue
            pieces=[]
            for c in g.cells.values():
                b=g.bounds(c)
                left,right=max(t.box.left,b.left),min(t.box.right,b.right)
                if not b.top<=t.box.y<b.bottom or right-left<max(6,.80*t.box.h) or c.nested:
                    continue
                pieces.append(Box(left,t.box.top,right,t.box.bottom))
            pieces.sort(key=lambda b:b.left)
            if len(pieces)!=2 or abs(pieces[0].right-pieces[1].left)>.2:
                continue
            if sum(b.w for b in pieces)<.95*t.box.w:
                continue
            pair=[patch(img,region,Box(b.left+.55,b.top-.35,b.right-.55,b.bottom+.35))[0] for b in pieces]
            if any(px is None or min(px.shape[:2])<8 for px in pair):
                continue
            tasks.append((t,pieces))
            crops.extend(pair)
            break
    if not tasks:
        return
    readings=ocr.read_cells(crops)
    retry=[]
    for i,(t,parts) in enumerate(tasks):
        pair=readings[2*i:2*i+2]
        if len(pair)!=2 or ''.join(text for text,_ in pair)!=t.text or any(s<.88 for _,s in pair):
            retry.append(i)
    if retry:
        # A narrow border or a slightly clipped descender can corrupt the first crop.
        more=[]
        for i in retry:
            for part in tasks[i][1]:
                roi,_=patch(img,region,Box(part.left+1,part.top-1,part.right-1,part.bottom+1))
                more.append(roi)
        if all(px is not None and min(px.shape[:2])>=8 for px in more):
            alternate=ocr.read_cells(more)
            readings=list(readings)
            for j,i in enumerate(retry):
                pair=alternate[2*j:2*j+2]
                if len(pair)==2 and min(s for _,s in pair)>=.91 and ''.join(a for a,_ in pair)==tasks[i][0].text:
                    readings[2*i:2*i+2]=pair
    for i,(t,parts) in enumerate(tasks):
        pair=readings[2*i:2*i+2]
        record=dict(bbox=list(t.box),text=t.text)
        if (len(pair)!=2 or any(not text.strip() or score<.88 for text,score in pair)
                or ''.join(text for text,_ in pair)!=t.text):
            page.review.append(dict(reason='cross-cell-review',**record))
            continue
        words.remove(t)
        for (text,conf),box in zip(pair,parts):
            words.append(replace(t,text=text,box=box,confidence=min(t.confidence,conf)))
        page.review.append(dict(reason='cross-cell-split',parts=[text for text,_ in pair],**record))


def trailing_ink(ocr,img,region,grids,words,page):
    """Check for a missed glyph between a line end and a ruled right edge."""
    candidates=[]
    crops=[]
    for g in grids:
        if g.origin!='raster':
            continue
        for t in words:
            if (len(candidates)>=32 or t.confidence is None or not 3<=len(t.text)<=45
                    or not re.search('[一-鿿]',t.text) or not g.box.contains(t.box.x,t.box.y)):
                continue
            cell=next((g.bounds(c) for c in g.cells.values() if not c.nested and g.bounds(c).contains(t.box.x,t.box.y)),None)
            b=t.box
            if (not cell or not .44*b.h<cell.right-b.right<2.45*b.h or b.w<cell.w*.50
                    or b.left<cell.left-1 or b.top<cell.top or b.bottom>cell.bottom
                    or any(u is not t and cell.contains(u.box.x,u.box.y) and abs(u.box.y-b.y)<b.h*.6 for u in words)):
                continue
            tail,_=patch(img,region,Box(b.right+.2,b.top,cell.right-1.05,b.bottom))
            if tail is None or min(tail.shape[:2])<6:
                continue
            dark=cv2.cvtColor(tail,cv2.COLOR_BGR2GRAY)<177
            if not (.055<dark.mean()<.60 and dark.any(0).mean()>.24 and dark.any(1).mean()>.34):
                continue
            pair=[patch(img,region,Box(max(cell.left+pad,b.left-.6),max(cell.top+.25,b.top-v),
                                        cell.right-pad,min(cell.bottom-.25,b.bottom+v)))[0]
                  for pad,v in ((.5,0),(.5,1.4))]
            if any(px is None for px in pair):
                continue
            candidates.append((t,cell))
            crops.extend(pair)
    if not candidates:
        return
    readings=ocr.read_cells(crops)
    for i,(t,cell) in enumerate(candidates):
        pair=readings[2*i:2*i+2]
        if len(pair)!=2:
            continue
        text=pair[0][0]
        extra=text[len(t.text):]
        confidence=min(v for _,v in pair)
        original=t.text
        # Neither a changed digit nor a guessed amount is eligible.
        if (text==pair[1][0] and text.startswith(original) and confidence>=.97
                and re.fullmatch('[一-鿿]|[≤≥]',extra) and extra!='一'):
            t.text=text
            t.box=t.box._replace(right=cell.right-.6)
            t.confidence=min(t.confidence,confidence)
            page.review.append(dict(reason='cell-end-recovered',original=original,text=text,
                                    bbox=list(t.box),confidence=confidence))
        else:
            page.review.append(dict(reason='cell-end-review',text=original,bbox=list(t.box),
                                    readings=[r[0] for r in pair]))


def missing_code_lines(ocr,img,region,grids,words,page):
    """Find unrecognized ink above a partial label. Require matching crops and a column prefix."""
    candidates=[]
    crops=[]
    sy=img.shape[0]/region.h
    for g in grids:
        if g.origin!='raster' or g.rows<3 or sy<1.7:
            continue
        for c in g.cells.values():
            b=g.bounds(c)
            if c.nested or c.across!=1 or not (42<b.w<190 and 26<b.h<155) or len(candidates)>=20:
                continue
            own=[t for t in words if b.contains(t.box.x,t.box.y)]
            if (len(own)!=1 or not re.fullmatch('[一-鿿]{2,12}',own[0].text)
                    or own[0].box.y<b.top+1.7*own[0].box.h):
                continue
            adjacent=[t.text for t in words if b.left<t.box.x<b.right and g.box.top<t.box.y<g.box.bottom
                      and re.search(r'[A-Z]{1,5}\d{5,13}',t.text)]
            if not adjacent:
                continue
            roi,area=patch(img,region,b,max(3,round(1.4*sy)))
            if roi is None:
                continue
            gray=cv2.cvtColor(roi,cv2.COLOR_BGR2GRAY)
            ys=np.where((gray<180).sum(axis=1)>5)[0]
            if not len(ys):
                continue
            lines=[q for q in np.split(ys,np.where(np.diff(ys)>4)[0]+1) if len(q)>=5]
            if len(lines)!=2:
                continue
            a,z=map(int,(lines[0][0],lines[0][-1]+1))
            if (a<3 or z+3>len(roi) or not .40*own[0].box.h<(z-a)/sy<1.4*own[0].box.h
                or area.top+z/sy>=own[0].box.top or any(
                    t.box.overlap(Box(area.left,area.top+a/sy,area.right,area.top+z/sy))>.15 for t in words)):
                continue
            box=Box(area.left,area.top+a/sy,area.right,area.top+z/sy)
            crops.extend([roi[a:z],roi[a-3:z+3]])
            candidates.append((box,adjacent,own[0].size))
    if not candidates:
        return
    readings=ocr.read_cells(crops)
    for i,(box,others,size) in enumerate(candidates):
        pair=readings[i*2:i*2+2]
        if len(pair)!=2:
            continue
        text=pair[0][0]
        match=re.fullmatch(r'([A-Z]{1,5}\d{3})\d{2,10}[一-鿿]{1,12}',text)
        conf=min(q[1] for q in pair)
        if text!=pair[1][0] or conf<.98 or not match or not any(match[1] in s for s in others):
            page.review.append(dict(reason='unread-line',bbox=list(box)))
            continue
        words.append(Token(box,text,size,confidence=conf))
        page.review.append(dict(reason='recovered-code-review',text=text,bbox=list(box),confidence=conf))


def numeric_runs(ocr,img,region,grids,words,page):
    """An upright cell crop avoids the line classifier's 180-degree flip of isolated digits."""
    todo=[]
    for g in grids:
        for c in g.cells.values():
            if c.nested:
                continue
            b=g.bounds(c)
            own=[t for t in words if b.contains(t.box.x,t.box.y)]
            if len(own)>1 or min(b.w,b.h)<7:
                continue
            t=own[0] if own else None
            # Tall specification rows often have a single small item number
            # in a narrow column. Never infer blank quantities from prices.
            tall=b.h>85
            if tall and (t or b.w>100):
                continue
            if t and not re.fullmatch(r"[+-]?\d[\d,，.]*[^\d]?",t.text):
                continue
            px,area=patch(img,region,b,max(3,round(2*img.shape[1]/region.w)))
            if px is None:
                continue
            x,y,w,h=cv2.boundingRect(np.uint8(px[:,:,2]<155))
            if h<8 or w<3 or w/h>15 or h>px.shape[0]*.94:
                continue
            if tall and (h>px.shape[0]*.24 or abs(y+h/2-px.shape[0]/2)>px.shape[0]*.2
                         or abs(x+w/2-px.shape[1]/2)>px.shape[1]*.25):
                continue
            margin=round(.2*h)
            crop=cv2.copyMakeBorder(px[y:y+h,x:x+w],margin,margin,margin,margin,
                                    cv2.BORDER_CONSTANT,value=(255,255,255))
            box=Box(x,y,x+w,y+h).offset(area.left,area.top,area.w/px.shape[1])
            todo.append((crop,t,box,tall,g,c))
    if not todo:
        return
    rec=ocr.read_cells([task[0] for task in todo])
    suffixes=[]
    for (crop,t,b,tall,g,c),(text,score) in zip(todo,rec):
        if score<.93 or not text or len(text)>24:
            continue
        if tall and (score<.97 or not re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?",text)):
            continue
        if t is None:
            # A line recognizer sometimes reads across a vertical border. Only split
            # when an independent cell reading exactly confirms the prefix/suffix.
            for other in words:
                if len(text)<2 or len(other.text)<=len(text) or b.overlap(other.box)<.75:
                    continue
                if other.text.startswith(text) and b.right<other.box.x:
                    other.text=other.text[len(text):]
                    other.box=other.box._replace(left=b.right)
                elif other.text.endswith(text) and b.left>other.box.x:
                    other.text=other.text[:-len(text)]
                    other.box=other.box._replace(right=b.left)
            words.append(Token(b,text,max(6,b.h),"宋体",confidence=score))
            page.review.append(dict(reason="cell-recovered",text=text,bbox=list(b),confidence=round(score,3)))
            continue
        if text==t.text or not re.fullmatch(r"[+-]?\d[\d,.]*",text):
            continue
        if len(t.text)==2 and len(text)==1 and t.text[1].isalpha():
            suffixes.append((g,c,t,crop,text,score))
            continue
        # Never erase a currency sign, unit, minus sign or decimal separator.
        if re.search(r"[^\d.,，+\-]",t.text) or (re.search(r"[^\d]",t.text) and t.confidence>=.86):
            continue
        if any(ch in t.text and ch not in text for ch in ".,，-+%"):
            continue
        accepted=score>=t.confidence-.005 or t.confidence<.86
        page.review.append(dict(reason="cell-disagreement",text=text if accepted else t.text,
                                original=t.text,candidate=text,bbox=list(t.box),confidence=round(score,3)))
        if accepted:
            t.text,t.confidence=text,score
    # Price cells may themselves have been read upside down on the first pass.
    for g,c,t,crop,text,score in suffixes:
        from .quantity import single_quantity
        if any(r.get('reason')=='possible-seal' and Box(*r['bbox']).overlap(g.bounds(c))>0
               for r in page.review):continue
        if single_quantity(g,c,words,t,crop,text,score):
            page.review.append(dict(reason='cell-disagreement',original=t.text,text=text,
                candidate=text,confidence=round(score,3),row=c.row+1,column=c.col+1,bbox=list(t.box)))
            t.text,t.confidence=text,score


def protect_signatures(img,region,grids,words,page,encode):
    remove=set()
    protected=[]
    def keep(b,targets,kind):
        px,area=patch(img,region,b,3)
        if px is None:
            return
        page.pictures.append(Picture(area,encode(px),kind))
        page.review.append(dict(reason=kind,bbox=list(area)))
        protected.append(area)
        remove.update(map(id,targets))

    for g in grids:
        for i in range(g.rows):
            cells=g.row(i)
            if len(cells)<2:
                continue
            label=g.bounds(cells[0])
            key="".join(t.text for t in words if label.contains(t.box.x,t.box.y))
            if re.search("签字|签名|签章|手签|验收结论",key):
                for c in cells[1:]:
                    b=g.bounds(c)
                    keep(b,[t for t in words if b.contains(t.box.x,t.box.y)],"signature-cell")
    for t in words:
        if id(t) in remove or any(g.box.contains(t.box.x,t.box.y) for g in grids):
            continue
        if t.box.top>region.top+.65*region.h and (t.box.h>38 and t.box.w>3*t.box.h or
                re.search("签订时间|签署日期|签字日期",t.text)):
            line=[s for s in words if abs(t.box.y-s.box.y)<t.box.h*.65]
            b=t.box
            for s in line:
                b=b.union(s.box)
            keep(Box(b.left-4,b.top-4,b.right+6,b.bottom+4),line,"handwriting-review")
    words[:]=[w for w in words if id(w) not in remove]
    return protected


def review_grid(page,g):
    if g.origin!="raster":
        return
    # Stabilise isolated OCR characters using their peers in the same column.
    for j in range(g.cols):
        items=[c.tokens[0] for (i,k),c in g.cells.items()
               if i>0 and k==j and len(c.tokens)==1 and c.across==1]
        if len(items)>=3:
            size=median(t.size for t in items)
            for t in items:
                if t.size>1.25*size or t.size<.75*size:
                    t.size=size
                if size<17:
                    t.bold=False
    for i in range(1,g.rows):
        items=[c.tokens[0] for c in g.row(i) if len(c.tokens)==1 and c.across==1]
        if len(items)<4:
            continue
        size=median(t.size for t in items)
        for t in items:
            if re.fullmatch(r"\d{1,3}",t.text):
                t.size=size
                t.bold=False
            if len(t.text)<=7 and t.size>=17 and size<18:
                t.bold=False

    for header in g.row(0):
        if header.across!=1 or not re.fullmatch(r"(?:数量|单价|金额|总价|小计)(?:[（(][一-鿿]{1,5}[）)])?", "".join(header.text.split())):
            continue
        for i in range(1,g.rows):
            c=g.cells.get((i,header.col))
            if not c or c.across!=1 or not any(other.text for other in g.row(i) if other is not c):
                continue
            s="".join(c.text.split())
            if not re.fullmatch(r"[￥¥$]?[+-]?[0-9][\d,.，]*(?:元|万元)?",s):
                page.review.append(dict(reason="numeric-cell-review",bbox=list(g.bounds(c)),
                    row=i+1,column=header.col+1,label=header.text,text=c.text))
    from .money import review_rows
    review_rows(page,g)
