"""Promote isolated scan labels only when the diagram background is recoverable."""
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
import re
import cv2
import numpy as np
from .model import Line, Picture

EN_FILE='en_PP-OCRv5_rec_mobile.onnx'
EN_SHA='c3461add59bb4323ecba96a492ab75e06dda42467c9e3d0c18db5d1d21924be8'

@lru_cache(maxsize=1)
def english_reader():
    from .vision import root
    from .hybrid import load_fast
    model=root()/EN_FILE
    if not model.is_file():return
    if sha256(model.read_bytes()).hexdigest()!=EN_SHA:return
    return load_fast(model)

def cross_check(pending,ocr):
    # Do not erase a label on the strength of one Latin recognizer alone.
    guesses=[('',0.)]*len(pending)
    for latin in (False,True):
        ids=[i for i,row in enumerate(pending) if row[0].text.isascii()==latin]
        if not ids:continue
        padded=[cv2.copyMakeBorder(cv2.resize(pending[i][3],None,fx=1.5,fy=1.5,
                interpolation=cv2.INTER_CUBIC),3,3,5,5,cv2.BORDER_REPLICATE) for i in ids]
        if latin:
            try:
                model=english_reader()
                if model is None:continue
                result,_=model(padded,False)
            except Exception:
                # Optional local ONNX model. Keep these labels in the picture.
                continue
        else:result=ocr.read_cells(padded)
        for i,reading in zip(ids,result,strict=True):guesses[i]=reading[:2]
    return guesses

def isolate(patch):
    """Reject connecting lines, colored labels and nonuniform image backgrounds."""
    h,w=patch.shape[:2]
    if h<11 or h>100 or w<1.65*h or w>450:return
    gray=cv2.cvtColor(patch,cv2.COLOR_BGR2GRAY)
    border=np.r_[gray[0],gray[-1],gray[:,0],gray[:,-1]]
    base=float(np.median(border))
    if base<160 or base-float(border.min())>36 or np.std(border)>9:return
    if (np.ptp(patch,axis=2)>48).mean()>.01:return
    ink=np.uint8(gray<base-45)
    if not .04<ink.mean()<.42:return
    n,_,stats,_=cv2.connectedComponentsWithStats(ink)
    visible=stats[1:][stats[1:,4]>=4]
    if len(visible)<2 or max(visible[:,2])>h*1.6:return
    x,y,dx,dy=cv2.boundingRect(ink)
    if dx<.6*w or dy<.38*h:return
    # Restore just the ink and its antialias fringe. Keep the surrounding diagram.
    return cv2.dilate(ink,np.ones((3,3),np.uint8))

def release(page,img,art,tokens,ocr):
    from .extract import encode
    sx,sy=img.shape[1]/page.width,img.shape[0]/page.height
    def rect(b):
        return [round(v*s) for v,s in zip(b,(sx,sy,sx,sy))]
    x0,y0,x1,y1=rect(art.box)
    pending=[]
    for t in tokens:
        b=t.box
        if (not t.confidence or t.confidence<.982 or b.overlap(art.box)<.999 or
            not (5<=b.h<=20 and 2*b.h<=b.w<=page.width*.19) or
            not re.fullmatch(r'(?:[A-Za-z]{2,15}[- ()A-Za-z]{0,10}|[一-鿿]{2,10})',t.text)):continue
        if any(v is not t and v.box.overlap(b)>.1 for v in tokens):continue
        a,c,d,e=rect(b)
        if not (x0+2<=a<d<=x1-2 and y0+2<=c<e<=y1-2):continue
        crop=img[c-1:e+1,a-1:d+1]
        mask=isolate(crop)
        if mask is not None:
            pending.append((t,a-1,c-1,crop,mask))
        if len(pending)>=40:break
    if not pending:return art,[]
    # Require an independent line-crop recognition with exactly the same spelling.
    checks=ocr.read_cells([np.ascontiguousarray(row[3]) for row in pending])
    # Narrow strokes such as m/n can give the same error in both tight crops.
    wide=cross_check(pending,ocr)
    image=img[y0:y1,x0:x1].copy()
    erase=np.zeros(image.shape[:2],np.uint8)
    labels=[]
    for (t,a,c,crop,mask),check,extra in zip(pending,checks,wide,strict=True):
        if any(not score>=.97 or reading.strip()!=t.text.strip() for reading,score in (check,extra)):continue
        h,w=mask.shape
        x=a-x0
        y=c-y0
        local=erase[y:y+h,x:x+w]
        if local.any():continue
        local[:]=mask
        units=sum(1 if ord(ch)>255 else .53 for ch in t.text)
        size=min(t.box.h*.79,t.box.w/units)
        labels.append(Line(t.box,[replace(t,size=max(4,round(size*2)/2))]))
    if not labels:return art,[]
    image=cv2.inpaint(image,erase,3,cv2.INPAINT_TELEA)
    return Picture(art.box,encode(image),art.kind),labels
