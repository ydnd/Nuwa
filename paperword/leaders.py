"""Recover editable Word dot leaders only from repeated marks on the scan."""
from dataclasses import replace
from statistics import median
import re
import cv2
import numpy as np

from .model import Box


def dots(gray,region,title,number):
    h,w=gray.shape
    sx,sy=w/region.w,h/region.h
    a,b=title.box,number.box
    x0=max(0,round((max(a.left,a.right-6*a.h)-region.left)*sx))
    x1=min(w,round((b.left-region.left)*sx))
    y0=max(0,round((a.y-.3*a.h-region.top)*sy))
    y1=min(h,round((a.bottom+.15*a.h-region.top)*sy))
    if x1-x0<6 or y1-y0<4:return
    crop=gray[y0:y1,x0:x1]
    _,_,stats,centres=cv2.connectedComponentsWithStats((crop<184).astype('uint8'))
    points=sorted((float(x),float(y)) for (_,_,dx,dy,n),(x,y) in zip(stats[1:],centres[1:])
                  if 1<=dx<=.29*a.h*sx and 1<=dy<=.29*a.h*sy and n>=2 and dx<3*dy and dy<3*dx)
    # Work backwards from the page number. Require a near-horizontal,
    # periodic run ending in the empty space before that number.
    run=[]
    for x,y in reversed(points):
        if not run:
            if x1-x0-x>2.4*a.h*sx:return
        else:
            step=run[-1][0]-x
            if abs(y-run[0][1])>max(1.5,.06*a.h*sy) or not .21*a.h*sx<step<1.3*a.h*sx:break
            if len(run)>1 and abs(step-(run[0][0]-run[-1][0])/(len(run)-1))>max(1.5,.18*step):break
        run.append((x,y))
    if len(run)>=2 and run[-1][0]+x0>=(a.left-region.left)*sx:
        return len(run),region.left+(x0+run[-1][0])/sx


def restore(page,gray,ocr):
    candidates=[]
    for line in page.lines:
        for title,num in zip(line.tokens,line.tokens[1:]):
            if (not re.fullmatch(r'[0-9]{1,4}',num.text) or
                not any(c.isalpha() for c in title.text) or num.box.left<title.box.right-title.size or
                abs(num.box.y-title.box.y)>.55*title.box.h):continue
            candidates.append((line,title,num))
    if not 4<=len(candidates)<=350:return
    if gray.ndim==3:gray=cv2.cvtColor(gray,cv2.COLOR_BGR2GRAY)
    region=Box(0,0,page.width,page.height)
    rows=[]
    for line,title,num in candidates:
        result=dots(gray,region,title,num)
        if result:rows.append((line,title,num,*result))
    if sum(n>=4 for _,_,_,n,_ in rows)<4:return
    accepted=[]
    for line,title,num,n,first in rows:
        if sum(abs(num.box.right-v.box.right)<max(3,num.size*.64) for _,_,v,_,_ in rows)<4:continue
        if first-title.box.left<.5*title.size:continue
        # A digit attached to the last dots may be an overlapping reading
        # of the page number. Never remove a digit on proximity alone.
        match=re.search(r'(?:\s*\.){2,}\s*(\d+)$',title.text)
        if (match and title.box.right>num.box.left and num.text.startswith(match[1])
                and num.confidence is not None and num.confidence>=.96):
            title.text=title.text[:match.start()].rstrip()
        else:
            title.text=re.sub(r'(?:\s*\.)+\s*$','',title.text).rstrip()
        if not title.text:continue
        clipped=Box(title.box.left,title.box.top,
            max(title.box.left+1,min(title.box.right,first-1.5)),title.box.bottom)
        if num.box.left-clipped.right<max(2,.35*title.size):continue
        title.box=clipped
        num.leader=True
        accepted.append((line,title,num))
    if accepted:
        page.regions.append(dict(type='toc-leaders',entries=len(accepted)))
        recover_indices(page,accepted,gray,ocr)


def recover_indices(page,rows,gray,ocr):
    """Re-read actual ink in the narrow index strip, without guessing from a sequence."""
    sx,sy=gray.shape[1]/page.width,gray.shape[0]/page.height
    marks=[]
    for line,title,num in rows:
        j=line.tokens.index(title)
        if j and re.fullmatch('[0-9]{1,3}',line.tokens[j-1].text):
            t=line.tokens[j-1]
            if 0<title.box.left-t.box.x<2.3*title.size:marks.append((title,t))
    if len(marks)<3:return
    jobs=[]
    for line,title,num in rows:
        b=title.box
        peers=[t for tkn,t in marks if abs(tkn.box.left-b.left)<.45*b.h]
        if len(peers)<3 or any(tkn is title for tkn,_ in marks):continue
        x=median(t.box.x for t in peers)
        left,right=x-.52*b.h,min(b.left-1,x+.52*b.h)
        if left<0 or right-left<.5*b.h:continue
        if any(t is not title and t.box.left<right and t.box.right>left for t in line.tokens):continue
        rect=Box(left,b.top,right,b.bottom)
        roi=gray[max(0,round(b.top*sy)):round(b.bottom*sy),round(left*sx):round(right*sx)]
        if not roi.size or not .04<(roi<168).mean()<.42:continue
        crop=cv2.cvtColor(roi,cv2.COLOR_GRAY2BGR)
        jobs.append((line,title,rect,crop))
    if not jobs or len(jobs)>24:return
    try:reads=ocr.read_cells([j[-1] for j in jobs])
    except (RuntimeError,cv2.error,OSError):return
    for (line,title,box,_),(txt,conf) in zip(jobs,reads):
        value=txt.strip()
        if conf>=.94 and re.fullmatch('[0-9]{1,3}',value):
            line.tokens.insert(line.tokens.index(title),replace(title,box=box,text=value,confidence=conf))
            line.box=line.box.union(box)
            page.review.append(dict(reason='toc-index',text=value,bbox=list(box),confidence=round(conf,3)))
        else:
            page.review.append(dict(reason='unread-line',text=title.text[:70],bbox=list(box)))
