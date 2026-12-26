"""Second-pass local alignment and line recovery for validated book photographs."""
import cv2
import numpy as np

def level(img):
    # Match the vertical ink profiles of successive narrow columns, walking
    # outwards from the spine of the text block. Never extrapolate off the page.
    h,w=img.shape[:2]
    a=cv2.resize(cv2.cvtColor(img,cv2.COLOR_BGR2GRAY),(720,960),interpolation=cv2.INTER_AREA)
    ink=np.maximum(0.,172.-a.astype('f'))
    cols=np.arange(72,660,24)
    rows=np.arange(40,960,40)
    strips=np.stack([ink[:,x-14:x+14].mean(axis=1) for x in cols],axis=1)
    strips=cv2.GaussianBlur(strips,(1,7),1.65)
    offset=np.zeros((len(rows),len(cols)),np.float32)
    for j,y in enumerate(rows):
        for i in range(1,len(cols)):
            l,r=max(5,y-49),min(955,y+49)
            prev=strips[l:r,i-1]
            now=strips[l-5:r+5,i]
            if min(prev.mean(),now.mean())<1.15:continue
            score=cv2.matchTemplate(now,prev,cv2.TM_CCOEFF_NORMED).ravel()
            best=np.argmax(score-.003*np.arange(-5,6)**2)
            if score[best]<.24:continue
            sub=0.
            if 0<best<10:
                x,b,z=score[best-1:best+2]
                if 2*b-x-z>.001:sub=np.clip(.5*(z-x)/(2*b-x-z),-.5,.5)
            offset[j,i]=best-5+sub
    delta=np.cumsum(offset,axis=1)
    delta-=delta[:,len(cols)//2,None].copy()
    delta=cv2.GaussianBlur(delta,(3,3),.72)
    delta=np.clip(delta,-21,21)
    delta=np.pad(delta,((1,1),(0,0)))
    delta=np.pad(delta,((0,0),(3,3)),mode='edge')
    if np.abs(delta).max()<2 or np.max(np.abs(np.diff(delta,axis=0)))>23:return img
    yy,xx=np.indices((h,w),dtype='f')
    shift=cv2.remap(delta,xx*(720/w/24),yy*(960/h/40),cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    return cv2.remap(img,xx,yy+shift*(h/960),cv2.INTER_CUBIC,borderMode=cv2.BORDER_REPLICATE)


def recover(ocr,img,region,words,page):
    """Only read empty, text-sized bands. Never replace an existing word."""
    from .model import Box,Token
    h,w=img.shape[:2]
    sx,sy=region.w/w,region.h/h
    long=[t for t in words if t.box.w>.48*region.w and len(t.text)>=14]
    if len(long)<8:return
    lo=max(0,int(min(t.box.left for t in long)/sx)-6)
    hi=min(w,int(max(t.box.right for t in long)/sx)+6)
    pitch=np.median([t.box.h/sy for t in long])
    if pitch<h/130 or pitch>h/20 or hi<=lo:return
    ink=cv2.cvtColor(img[:,lo:hi],cv2.COLOR_BGR2GRAY)<168
    ys=np.flatnonzero(ink.sum(axis=1)>.025*(hi-lo))
    strips=[]
    for a in np.split(ys,np.flatnonzero(np.diff(ys)>pitch*.09)+1):
        if not .41*pitch<len(a)<pitch*1.21:continue
        top,bot=a[0],a[-1]+1
        if top<h*.045 or bot>h*.96:continue
        if any(t.box.top-pitch*sy*.18<sy*(top+bot)/2<t.box.bottom+pitch*sy*.18 for t in words):continue
        xx=np.flatnonzero(ink[top:bot].sum(axis=0)>1)
        if not len(xx) or xx[-1]-xx[0]<(hi-lo)*.33:continue
        l=max(0,lo+int(xx[0])-5)
        r=min(w,lo+int(xx[-1])+6)
        y=max(0,top-round(pitch*.17))
        end=min(h,bot+round(pitch*.14))
        box=Box(l*sx,float(y*sy),r*sx,float(end*sy))
        if any(t.box.overlap(box)>.22 for t in words):continue
        strips.append((box,img[y:end,l:r]))
    if not 1<=len(strips)<=10:return
    for (box,_),(s,conf) in zip(strips,ocr.read_cells([im.copy() for _,im in strips])):
        if conf<.88 or sum(c.isalpha() for c in s)<7:continue
        size=min(box.h*.84,box.w/sum(.55 if ord(c)<256 else 1 for c in s))
        words.append(Token(box,s.strip(),round(size*2)/2,confidence=float(conf)))
        page.review.append(dict(reason='book-recovered',text=s[:80],bbox=list(box),confidence=round(conf,3)))
    words.sort(key=lambda t:(t.box.y,t.box.left))
