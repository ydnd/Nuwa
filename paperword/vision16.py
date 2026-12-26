"""Cheap, negative image classifier and camera geometry. All operations stay local."""
import cv2
import numpy as np

def graphic(image):
    """Skip region OCR only for a clear banner or repeated filled chart bars."""
    h,w=image.shape[:2]
    if h<40 or w<100:return None
    if max(w,h)>900:
        a=900/max(w,h)
        image=cv2.resize(image,None,fx=a,fy=a,interpolation=cv2.INTER_AREA)
        h,w=image.shape[:2]
    hsv=cv2.cvtColor(image,cv2.COLOR_BGR2HSV)
    gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
    ink=(gray<140).astype('uint8')
    # Detect only the locator geometry. Do not read, store or follow the code.
    if .86<w/h<1.16 and .20<ink.mean()<.65:
        try:
            ok,points=cv2.QRCodeDetector().detect(gray)
            if ok and cv2.contourArea(points.reshape(-1,2))>.5*w*h:return 'qr'
        except (cv2.error,AttributeError):pass
    if w>4*h and ink.mean()>.28:
        # A large filled monogram and at most two lines of brand text.
        n,_,stats,_=cv2.connectedComponentsWithStats(ink,8)
        if any(b>.16*w and r>.68*h and area>.4*b*r for x,y,b,r,area in stats[1:]):
            return 'logo'
    # Never bypass a grid with thin crossing rulings.
    def runs(a):
        return int(np.count_nonzero(np.diff(np.r_[0,a.astype(int),0])>0))
    if (runs(ink.sum(axis=0)>.68*h)>=3 and runs(ink.sum(axis=1)>.68*w)>=3):return None
    colour=((hsv[:,:,1]>66)&(hsv[:,:,2]>90)).astype('uint8')
    if colour.sum()<.004*h*w:return None
    if w>8*h:
        rows=ink.sum(axis=1)>w*.009
        starts=np.count_nonzero(np.diff(np.r_[0,rows.astype(int),0])>0)
        if starts<=2 and ink.mean()<.15 and runs(ink.sum(axis=0)>.8*h)<=2:
            return 'banner'
    if h<65:return None
    # Detach narrow trend lines crossing the bars.
    n=max(3,int(.028*min(h,w)))
    colour=cv2.morphologyEx(colour,cv2.MORPH_OPEN,np.ones((n,n),np.uint8))
    stats=cv2.connectedComponentsWithStats(colour,8)[2][1:]
    bars=[(x,y,b,r) for x,y,b,r,s in stats if
          w*.012<b<w*.21 and h*.106<r<h*.94 and s>.80*b*r]
    for x,y,b,r in bars:
        series=[(xx,rr) for xx,yy,bb,rr in bars
                if abs(yy+rr-y-r)<max(3,h*.017) and abs(bb-b)<max(3,b*.1)]
        if len(series)>=3 and np.ptp([xx for xx,_ in series])>.29*w and np.ptp([rr for _,rr in series])>.034*h:
            return 'bar-chart'
    return None

def light_sheet(mini):
    """Separate warm desks from neutral paper. Refuse open, irregular or competing contours."""
    h,w=mini.shape[:2]
    lab=cv2.cvtColor(cv2.GaussianBlur(mini,(7,7),0),cv2.COLOR_BGR2LAB).astype(np.float32)
    ab=lab[:,:,1:]-128
    sat=np.linalg.norm(ab,axis=2)
    edge=np.concatenate((sat[:4].ravel(),sat[-4:].ravel(),sat[:,:4].ravel(),sat[:,-4:].ravel()))
    if np.median(edge)<15:return
    mask=np.uint8((sat<min(23,np.median(edge)*.60))&(lab[:,:,0]>90))*255
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((13,13),np.uint8))
    contours=sorted(cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0],
                    key=cv2.contourArea,reverse=True)
    if not contours:return
    area=cv2.contourArea(contours[0])
    if not .23*w*h<area<.92*w*h or sum(cv2.contourArea(c) for c in contours[1:])>area*.11:return
    poly=cv2.approxPolyDP(cv2.convexHull(contours[0]),.024*cv2.arcLength(contours[0],True),True)
    if len(poly)!=4 or abs(cv2.contourArea(poly)/area-1)>.10:return
    pts=np.float32(poly[:,0,:])
    if np.any(pts<3) or np.any(pts[:,0]>=w-3) or np.any(pts[:,1]>=h-3):return
    sheet=np.zeros_like(mask)
    cv2.fillConvexPoly(sheet,np.int32(pts),1)
    if np.median(edge)-np.median(sat[sheet>0])<13:return
    # Verify all four edges. A coloured rectangle printed on a page is insufficient.
    centre=pts.mean(axis=0)
    for u,v in zip(pts,np.roll(pts,-1,axis=0)):
        line=np.linspace(u,v,80)[5:-5]
        def values(scale):
            x,y=np.int32(centre+scale*(line-centre)).T
            return sat[np.clip(y,0,h-1),np.clip(x,0,w-1)]
        if np.mean(values(1.04)-values(.96)>8)<.63:return
    return pts,area
