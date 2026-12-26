"""Recover a curled sheet over a high-chroma background, or a tilted open page."""
import cv2
import numpy as np

def sheet(img,small):
    h,w=small.shape[:2]
    hsv=cv2.cvtColor(cv2.GaussianBlur(small,(5,5),0),cv2.COLOR_BGR2HSV)
    sat=hsv[:,:,1]
    border=np.concatenate([sat[0],sat[-1],sat[:,0],sat[:,-1]])
    if np.median(border)<78:return
    mask=np.uint8((sat<62)&(hsv[:,:,2]>99))*255
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((11,11),np.uint8))
    contours=sorted(cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0],key=cv2.contourArea,reverse=True)
    if not contours:return
    outer=contours[0]
    area=cv2.contourArea(outer)
    if not .27*w*h<area<.90*w*h or sum(map(cv2.contourArea,contours[1:]))>area*.10:return
    poly=cv2.approxPolyDP(cv2.convexHull(outer),.04*cv2.arcLength(outer,True),True)
    if len(poly)!=4 or abs(cv2.contourArea(poly)/area-1)>.13:return
    pts=np.float32(poly[:,0,:])
    pts=np.roll(pts,-np.argmin(pts.sum(axis=1)),axis=0)
    if pts[1,0]<pts[-1,0]:pts=pts[[0,3,2,1]]
    if np.count_nonzero(np.any((pts<2)|(pts>=[w-2,h-2]),axis=1))>1:return
    edges=np.linalg.norm(pts-np.roll(pts,1,axis=0),axis=1)
    if min(edges)<min(w,h)*.34 or max(edges/np.roll(edges,2))>1.62:return
    # Flatten perspective, then estimate the remaining top/bottom curl from
    # actual silhouette, ignoring isolated shadows/fingers at the corners.
    mask[:]=0
    cv2.drawContours(mask,[outer],0,255,-1)
    square=np.float32([[0,0],[599,0],[599,799],[0,799]])
    matrix=cv2.getPerspectiveTransform(pts,square+np.float32([0,100]))
    dst=cv2.warpPerspective(mask,matrix,(600,1000),flags=cv2.INTER_NEAREST)
    if (dst[170:830]>0).mean()<.95:return
    x=np.arange(600)
    curves=[]
    for yy,row in [(dst.argmax(axis=0),100),(999-dst[::-1].argmax(axis=0),899)]:
        t=(x-300)/300
        ok=(np.abs(yy-row)<85)&(x>12)&(x<588)
        if ok.sum()<515:return
        for _ in range(2):
            pred=np.polyval(np.polyfit(t[ok],yy[ok]-row,3),t)
            ok&=np.abs(yy-row-pred)<9
            if ok.sum()<420:return
        if np.abs(pred).max()>85:return
        curves.append(pred)
    H,W=img.shape[:2]
    a,b=np.indices((H,W),dtype='f')
    y=(a/H-.026)/.948
    x=(b/W-.026)/.948
    up,down=[np.interp(x[0]*599,np.arange(600),v).astype('f') for v in curves]
    vv=100+799*y+(1-y)*up+y*down
    inv=np.linalg.inv(matrix)
    u=599*x
    div=inv[2,0]*u+inv[2,1]*vv+inv[2,2]
    if np.min(np.abs(div))<.05:return
    def coord(i,ratio):
        return ((inv[i,0]*u+inv[i,1]*vv+inv[i,2])/div*ratio).astype('f')
    out=cv2.remap(img,coord(0,W/w),coord(1,H/h),cv2.INTER_CUBIC,borderValue=(255,255,255))
    out[(x<.003)|(x>.997)|(y<.004)|(y>.996)]=255
    return out,dict(type='photo-rectified',method='curved-sheet',paper_fraction=round(area/(w*h),3),
                    corners=(pts/[w,h]).round(5).tolist(),curve=round(float(np.max(np.abs(curves))),2))


def tilted(img,small):
    """Find a dominant oblique baseline on a large light page. Preserve both page edges."""
    h,w=small.shape[:2]
    gray=cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)
    if np.mean(gray>165)<.63 or np.mean(gray<110)<.035:return
    ink=cv2.adaptiveThreshold(gray,1,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY_INV,17,19)
    # Use glyph-size components only, never a desk edge, watermark or large illustration.
    _,labels,stats,_=cv2.connectedComponentsWithStats(ink)
    valid=np.array([3<=a<=22 and 3<=b<=24 and s>=7 for _,_,a,b,s in stats])
    if valid.sum()<120:return
    ink=np.uint8(valid[labels])
    xy=(w/2,h/2)
    def score(angle):
        test=cv2.warpAffine(ink,cv2.getRotationMatrix2D(xy,angle,1),(w,h),flags=cv2.INTER_NEAREST)
        counts=test.sum(axis=1).astype('f')
        return float(np.dot(counts,counts))
    ref=score(0)
    best=max(range(-24,25),key=score)
    if not 4<=abs(best)<=22 or score(best)<ref*1.22:return
    angle=float(max(np.linspace(best-.9,best+.9,10),key=score))
    H,W=img.shape[:2]
    mat=cv2.getRotationMatrix2D((W/2,H/2),angle,1)
    # Fit the whole photograph into the same canvas, no clipped corners.
    u,v=np.abs(mat[0,:2])
    mat=cv2.getRotationMatrix2D((W/2,H/2),angle,min(W/(W*u+H*v),H/(H*u+W*v)))
    out=cv2.warpAffine(img,mat,(W,H),flags=cv2.INTER_CUBIC,borderValue=(255,255,255))
    return out,dict(type='photo-rectified',method='text-angle',angle=round(angle,2))
