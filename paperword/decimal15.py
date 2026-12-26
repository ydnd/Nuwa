"""Resolve separator disagreements only with independent arithmetic or a second reading."""
import re
from decimal import Decimal
import cv2
import numpy as np

VALUE=re.compile(r'^(?P<lead>[¥￥$€]?\s*)(?P<integer>[0-9]{1,7})(?P<sep>[.,，])(?P<cents>[0-9]{2})(?P<end>\s*[A-Za-z]?)$')
def amount(m):
    return Decimal(m['integer']+'.'+m['cents'])

def check(ocr,img,region,words,page):
    values=[]
    for t in words:
        m=VALUE.fullmatch(t.text)
        if m:values.append((t,m))
    if len(values)<5:return
    for t,m in values:
        if m['sep']=='.':continue
        near=[(p,x) for p,x in values if abs(p.box.right-t.box.right)<max(6,t.box.h*.8) and x['end'].strip()==m['end'].strip()]
        if len(near)<5 or sum(x['sep']!='.' for p,x in near)!=1:continue
        near.sort(key=lambda v:v[0].box.y)
        # A total may be aligned to the same right edge without a separate currency suffix.
        if len(near)>5 and near[-1][0] is not t and amount(near[-1][1])==sum(amount(x) for p,x in near[:-1]):
            near.pop()
        total=sum(amount(x) for p,x in near)
        last=max(p.box.bottom for p,x in near)
        balanced=total>0 and any(p.box.y>last and abs(p.box.right-t.box.right)<t.box.h*2 and
                              x['sep']=='.' and amount(x)==total for p,x in values)
        alt=t.text[:m.start('sep')]+'.'+t.text[m.end('sep'):]
        agreed=False
        if not balanced:
            sy,sx=img.shape[0]/region.h,img.shape[1]/region.w
            x,y,r,b=t.box
            crop=img[max(0,int((y-region.top)*sy)-2):int((b-region.top)*sy)+3,
                     max(0,int((x-region.left)*sx)-3):int((r-region.left)*sx)+4]
            if crop.size and crop.shape[1]<1400:
                gray=cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY)
                contrast=cv2.normalize(gray,None,0,255,cv2.NORM_MINMAX)
                trial=cv2.cvtColor(contrast,cv2.COLOR_GRAY2BGR)
                readings=ocr.read_cells([cv2.resize(trial,None,fx=1.45,fy=1.45,interpolation=cv2.INTER_CUBIC)])
                agreed=bool(readings and readings[0][0].replace(' ','')==alt.replace(' ','') and readings[0][1]>=.94)
        old=t.text
        if balanced or agreed:t.text=alt
        page.review.append(dict(reason='decimal-confirmed' if balanced or agreed else 'decimal-review',
              bbox=list(t.box),original=old,text=t.text,suggested=alt,evidence='sum' if balanced else 'reread' if agreed else 'column'))
