"""Recover ruled transaction rows when vertical separators are absent."""
from decimal import Decimal
import re
from collections import Counter
import numpy as np
import cv2
from .model import Cell,Grid

def outlines(pg,w,h):
    # Outlined type contains many small, repeated, baseline-aligned paths.
    rows=Counter()
    for obj in pg.curves:
        if 1<=obj['width']<w*.06 and 2.5<=obj['height']<h*.036:
            rows[round(obj['bottom']/3)]+=1
    return sum(rows.values())>=100 and sum(n>5 for n in rows.values())>=5

def money(t):
    s=t.text.strip().lstrip('£￥$¥').strip()
    if re.fullmatch(r'(?:\d{1,3}(?:,\d{3})+|\d+)\.\d\d',s):
        return Decimal(s.replace(',',''))

def ledger(img,region,words,page):
    # Require a specific five-field header and repeated cash amounts. Never
    # manufacture an amount from a difference, even when the sequence balances.
    def match(t,pattern):return re.match(pattern,re.sub(r'[\s£$￥¥]','',t.text.lower()))
    for date in words:
        if not match(date,r'^(date|日期|交易日期)$'):continue
        band=sorted([t for t in words if abs(t.box.y-date.box.y)<date.box.h*.65 and t.box.x>=date.box.x],key=lambda t:t.box.x)
        if len(band)<5:continue
        desc,debit,credit,balance=band[1:5]
        if not all(match(t,p) for t,p in zip(band[1:5],('description|details|摘要|说明','moneyout|debit|支出|借方','moneyin|credit|收入|贷方','balance|余额'))):continue
        x0=max(0,date.box.left-4)
        x5=balance.box.right+5
        anchors=[x0,(date.box.right+desc.box.left)/2, debit.box.left-7,
                 (debit.box.right+credit.box.left)/2,(credit.box.right+balance.box.left)/2,x5]
        if any(b-a<15 for a,b in zip(anchors,anchors[1:])):continue
        h,w=img.shape[:2]
        sx=w/region.w;sy=h/region.h
        lum=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        stripe=lum[:,int(desc.box.left*sx):int((balance.box.right-1)*sx)]
        yidx=np.flatnonzero(np.mean(stripe<146,axis=1)>.71)
        if not len(yidx):continue
        rules=[float(c.mean()/sy) for c in np.split(yidx,np.flatnonzero(np.diff(yidx)>1)+1)]
        ys=[date.box.top-3]
        for y in rules:
            if y<date.box.y+2:continue
            if y-ys[-1]>max(53,date.box.h*5):break
            if y-ys[-1]>8:ys.append(y)
        if len(ys)<7:continue
        def col(t):return sum(t.box.x>=x for x in anchors)-1
        body=[t for t in words if ys[0]<=t.box.y<ys[-1]]
        prior=None
        correct=0
        mismatches=[]
        for a,b in zip(ys[1:],ys[2:]):
            values={col(t):t for t in body if a<=t.box.y<b and 2<=col(t)<=4 and money(t) is not None}
            if 4 in values and prior is not None and (2 in values) != (3 in values):
                delta=-money(values[2]) if 2 in values else money(values[3])
                if prior+delta==money(values[4]):correct+=1
                else:mismatches.append(values[4])
            prior=money(values[4]) if 4 in values else None
        if correct<max(3,(len(ys)-3)*.55):continue
        side=[t for t in body if t.box.x>x5]
        if side:anchors.append(min(region.right-1,max(t.box.right for t in side)+3))
        if side and anchors[-1]-x5<30:continue
        # Captions to the right of the ledger form an independent note column.
        n=len(ys)-1
        cells={}
        for r in range(n):
            for j in range(5):
                border={'bottom':('627680',4)}
                cells[r,j]=Cell(r,j,fill='EFF3F5' if r%2 else '',borders=border)
        if side:cells[0,5]=Cell(0,5,down=n,borders={})
        for t in mismatches:
            page.review.append(dict(reason='balance-mismatch',text=t.text,bbox=list(t.box)))
        page.regions.append(dict(type='transaction-ledger',checked_rows=correct,disagreements=len(mismatches)))
        page.warnings.append('已按表头和横线恢复流水，逐行验算通过 %d 行，未改写金额。请核对交易归属。'%correct)
        return Grid(anchors,ys,cells,origin='ledger')
