"""Lighting and baseline correction on warm, page-filling book photographs."""
import numpy as np
import cv2

def flatten(img):
    h,w=img.shape[:2]
    if h<w or min(h,w)<600:return
    ratio=900/h
    small=cv2.resize(img,None,fx=ratio,fy=ratio,interpolation=cv2.INTER_AREA)
    H,W=small.shape[:2]
    b,g,r=cv2.split(small.astype(np.float32))
    warm=(r-b>17)&(r>=g)&(g>b)&(g>117)&(r-g<65)
    if warm.mean()<.53 or np.mean((r-g>68)&(r-b>65))>.02:return
    # Suppress gradual changes in page colour. Keep isolated high-chroma marks.
    bg=cv2.GaussianBlur(cv2.dilate(small,np.ones((13,13),np.uint8)),(17,17),0)
    levels=cv2.resize(bg,(w,h)).astype(np.float32)
    white=np.clip(img*249./np.maximum(levels,70),0,255).astype(np.uint8)
    text=cv2.cvtColor(white,cv2.COLOR_BGR2GRAY)
    ink=np.uint8(cv2.resize(text,(W,H),interpolation=cv2.INTER_AREA)<169)
    ink[:,:int(W*.10)]=0
    ink[:,int(W*.9):]=0
    if not .018<ink.mean()<.21:return
    connected=cv2.dilate(ink,np.ones((2,max(7,W//44)),np.uint8))
    count,labels,stats,_=cv2.connectedComponentsWithStats(connected,8)
    measurements=[]
    for index,(x,y,ww,hh,area) in enumerate(stats[1:],1):
        if ww<.29*W or hh>H*.059 or hh<6 or x>W*.45 or x+ww<W*.55:continue
        yy,xx=np.where((labels[y:y+hh,x:x+ww]==index)&(ink[y:y+hh,x:x+ww]>0))
        if len(xx)<130:continue
        col=(xx+x-W*.5)/W
        coefs=np.polyfit(col,yy+y,2)
        a,slope,offset=coefs
        residual=np.abs(np.polyval(coefs,col)-(yy+y))
        if np.percentile(residual,82)<6.5 and abs(slope)<90 and abs(a)<125:
            measurements.append([offset,a,slope])
    if len(measurements)<7:return
    offsets,quadratic,linear=np.float32(measurements).T
    # Reject poorly supported fits. Vary slope down the paper without moving the
    # centre line. Taper the displacement to zero at top and bottom to avoid clipping.
    order=np.argsort(offsets)
    z=np.linspace(0,H-1,36)
    x=(np.linspace(0,W-1,36)-W*.5)/W
    def track(coeff):
        t=coeff[order]
        smooth=[np.median(t[max(0,i-3):i+4]) for i in range(len(t))]
        curve=np.interp(z,offsets[order],smooth).astype(np.float32)
        return cv2.GaussianBlur(curve.reshape(-1,1),(1,7),1.55)
    delta=track(linear)*x+track(quadratic)*x*x
    delta*=np.minimum(1,np.minimum(z,H-1-z)/120)[:,None]
    delta=np.clip(delta,-30,30)
    if np.max(np.abs(np.diff(delta,axis=0)))>14:return
    dy=cv2.resize(delta.astype(np.float32),(w,h),interpolation=cv2.INTER_LINEAR)/ratio
    dy[0]=dy[-1]=0
    if np.min(np.diff(dy,axis=0))<-.7:return
    mx=np.broadcast_to(np.arange(w,dtype=np.float32),(h,w)).copy()
    my=np.arange(h,dtype=np.float32)[:,None]+dy
    out=cv2.remap(white,mx,my,cv2.INTER_CUBIC,borderMode=cv2.BORDER_REPLICATE)
    from .strips17 import level
    return level(out),dict(type='photo-book',baselines=len(measurements),max_shift=round(float(np.abs(dy).max()),1))
