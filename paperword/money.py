"""Evidence for reading monetary cells. Never derive a missing value from arithmetic."""
import re
from collections import Counter
from decimal import Decimal,InvalidOperation
from unicodedata import normalize
import numpy as np
from .refine import patch
from .model import Box,Token

VALUE=re.compile(r'([￥¥]?)((?:\d{1,3}(?:,\d{3})+|\d{1,15})(?:\.\d{1,4})?)(万元|元)?')
LABELS=('数量','单价','总价|金额|小计|合价|合计')

def value(s,unit=''):
    match=VALUE.fullmatch(normalize('NFKC',s).strip())
    if not match or len(match[2])>21:
        return None
    return Decimal(match[2].replace(',',''))*(10000 if (match[3] or unit)=='万元' else 1)


def roles(cells):
    out={}
    for j,text in cells:
        s=''.join(normalize('NFKC',text).split())
        for i,label in enumerate(LABELS):
            m=re.fullmatch('(?:'+label+r')(?:\(([^()]{1,8})\))?',s)
            if m:
                if i in out or (i and m[1] and m[1] not in ('元','万元','人民币元')):
                    return None
                out[i]=(j,m[1] or '')
    if len(out)==3:
        return [out[i] for i in range(3)]


def verify_row(strings,columns):
    try:
        q,p,a=[value(s,u) for s,(_,u) in zip(strings,columns)]
        if q is None or p is None or a is None:
            return None
        return q*p==a
    except (InvalidOperation,ValueError):
        return None


def confirmed_triplet(raw,adjacent,reads,columns):
    """A split must preserve the literal digits, decimal places and neighbour labels."""
    parsed=[]
    for group in reads:
        alternatives=[s.strip() for s,v in group if v>=.86 and value(s) is not None]
        if not alternatives or len(set(alternatives))!=1 or not any(
                s.strip()==alternatives[0] and v>=.94 for s,v in group):
            return
        parsed.append(alternatives[0])
    if not verify_row(parsed,columns) or value(parsed[0])<=0 or value(parsed[1])<=0:
        return
    if any(not re.fullmatch(r'\d+(?:\.\d+)?',s) for s in parsed):
        return
    spans=[(a,b,''.join(parsed[a:b])) for a in range(3) for b in range(a+1,4)]
    seen=set()
    split=False
    for col,text in raw:
        matches=[]
        for a,b,v in spans:
            if not a<=col<b or not text.endswith(v):
                continue
            prefix=text[:-len(v)]
            if prefix and (a or b==1 or len(prefix)>4 or not adjacent.endswith(prefix)
                           or not re.fullmatch('[一-鿿]+',prefix)):
                continue
            matches.append((a,b))
        if len(matches)!=1:
            return
        a,b=matches[0]
        seen.update(range(a,b))
        split|=b-a>1
    if split and len(seen)==3:
        return parsed


def separate_prices(ocr,img,region,g,words,page):
    """Split a fused quantity-price run only with cell pixels and independent text evidence."""
    import cv2
    for head in range(min(g.rows,3)):
        title=[]
        for j in range(g.cols):
            c=g.cells.get((head,j))
            if c is None or c.down!=1 or c.across!=1:
                continue
            b=g.bounds(c)
            s=''.join(t.text for t in sorted(words,key=lambda x:x.box.y) if b.contains(t.box.x,t.box.y))
            title.append((j,'数量' if s=='单数量' else s))
        columns=roles(title)
        if columns:
            break
    if not columns or [c[0] for c in columns]!=list(range(columns[0][0],columns[0][0]+3)):
        return
    for i in range(head+1,min(g.rows,300)):
        cells=[g.cells.get((i,j)) for j,u in columns]
        if not all(c and c.across==c.down==1 and not c.nested for c in cells):
            continue
        boxes=[g.bounds(c) for c in cells]
        tokens=[(j,t) for j,b in enumerate(boxes) for t in words if b.contains(t.box.x,t.box.y)]
        if not any(t.text.count('.')>=2 and t.box.w>boxes[j].w*1.22 for j,t in tokens):
            continue
        todo=[]
        areas=[]
        for b in boxes:
            px,area=patch(img,region,b,2)
            if px is None or min(px.shape[:2])<14 or b.h>90:
                break
            height=px.shape[0]
            edge=int(height*.18)
            for pad in (0,1):
                cut=px[edge:int(height*.82),pad:px.shape[1]-pad]
                x,y,w,h=cv2.boundingRect(np.uint8(cut[:,:,2]<155))
                if min(w,h)<5:
                    break
                if pad:
                    areas.append(Box(x+pad,y+edge,x+pad+w,y+edge+h).offset(area.left,area.top,area.w/px.shape[1]))
                todo.append(cv2.copyMakeBorder(cut[y:y+h,x:x+w],3,3,3,3,cv2.BORDER_CONSTANT,value=(255,255,255)))
        if len(todo)!=6:
            continue
        adjacent=''.join(t.text for t in sorted(words,key=lambda t:t.box.x)
                         if boxes[0].top<t.box.y<boxes[0].bottom and g.xs[max(0,cells[0].col-2)]<t.box.x<boxes[0].left)
        readings=ocr.read_cells(todo)
        parsed=confirmed_triplet([(j,t.text) for j,t in tokens],adjacent,
                                  [readings[j:j+2] for j in (0,2,4)],columns)
        if not parsed:
            continue
        original=' | '.join(t.text for j,t in tokens)
        remove={id(t) for j,t in tokens}
        words[:]=[t for t in words if id(t) not in remove]
        for j,(area,text) in enumerate(zip(areas,parsed)):
            score=max(v for s,v in readings[2*j:2*j+2] if s.strip()==text)
            words.append(Token(area,text,max(6,area.h),'宋体',confidence=score))
        page.review.append(dict(reason='price-split',row=i+1,bbox=list(boxes[0].union(boxes[2])),
                                original=original,text=' × '.join(parsed[:2])+' = '+parsed[2],values=parsed))


def normalize_dots(ocr,img,region,grids,words,page):
    """Retry only a magnitude discrepancy of exactly 100 in a ruled price row."""
    for g in grids:
        if g.origin!='raster' or g.cols<3:
            continue
        separate_prices(ocr,img,region,g,words,page)
        by_cell={}
        for pos,c in g.cells.items():
            if c.nested or c.across!=1 or c.down!=1:
                continue
            b=g.bounds(c)
            own=[t for t in words if b.contains(t.box.x,t.box.y)]
            if len(own)==1:
                by_cell[pos]=(own[0],b)
        for head in range(min(g.rows,3)):
            cols=roles((j,t.text) for (i,j),(t,b) in by_cell.items() if i==head)
            if cols:
                break
        if not cols:
            continue
        for row in range(head+1,min(g.rows,300)):
            cells=[by_cell.get((row,j)) for j,_ in cols]
            if not all(cells):
                continue
            fields=[t.text for t,_ in cells]
            if verify_row(fields,cols) is not False or not re.fullmatch(r'[1-9]\d{0,6}',fields[0]):
                continue
            for n in (1,2):
                token,b=cells[n]
                digits=fields[n]
                if (not re.fullmatch(r'[1-9]\d{2,11}',digits) or token.confidence is None or
                        b.w<22 or b.h<10 or token.box.overlap(b)<.92):
                    continue
                # This creates a hypothesis only. OCR of pixels must return the value.
                expected=digits[:-2]+'.'+digits[-2:]
                candidate=list(fields)
                candidate[n]=expected
                if verify_row(candidate,cols) is not True:
                    continue
                col=cols[n][0]
                siblings=[(t,r) for (k,j),(t,r) in by_cell.items() if j==col and k!=row
                          and t.text==expected and t.confidence is not None and t.confidence>.95
                          and abs(t.box.x-r.x)<r.w*.07]
                details=dict(original=digits,bbox=list(b),row=row+1,column=col+1,text=digits)
                if not siblings:
                    page.review.append(dict(reason='decimal-suspect',**details))
                    continue
                peer,pbox=siblings[0]
                rel=peer.box.w/pbox.w
                if not .15<rel<.78:
                    continue
                cuts=[]
                for extra in (.01,.05,.10):
                    radius=b.w*(rel+extra)/2
                    box=Box(b.x-radius,b.top+1.45,b.x+radius,b.bottom-1.45)
                    roi,_=patch(img,region,box)
                    if roi is None or min(roi.shape[:2])<10:
                        break
                    cuts.extend([roi,np.where(roi<140,roi,255)])
                if len(cuts)!=6:
                    continue
                # Fall back to the bundled recognizer if a custom one is being tested.
                other=ocr
                if getattr(ocr,'recognizer',None):
                    from .ocr import LocalOCR
                    if not hasattr(ocr,'second_reader'):
                        ocr.second_reader=LocalOCR()
                    other=ocr.second_reader
                pairs=other.read_cells(cuts)
                found=[(i,score) for i,(s,score) in enumerate(pairs) if s==expected and score>=.84]
                details['readings']=[s for s,_ in pairs]
                if found:
                    details['suggested']=expected
                if (len({i//2 for i,s in found})>=2 and max(s for i,s in found)>=.92
                        and not any(re.fullmatch(r'\d+\.\d+',s) and s!=expected and score>=.86 for s,score in pairs)):
                    token.text=details['text']=expected
                    token.confidence=min(token.confidence,max(s for _,s in found))
                    page.review.append(dict(reason='decimal-recovered',**details))
                else:
                    page.review.append(dict(reason='decimal-suspect',**details))


def review_roles(cells):
    """Strict price headers for diagnostics only. Do not enable OCR rewriting."""
    cells=list(cells)
    standard=roles(cells)
    if standard:return standard
    for locale,patterns in (
            ('en',('qty[.]?|quantity','unitprice','total|amount|subtotal|linetotal')),
            ('ja',('数量|個数','単価','金額|合計|小計')),
            ('ko',('수량','단가','금액|합계|공급가액')),
            ('ru',('количество|кол-во','цена|ценазаединицу','сумма|стоимость|итого'))):
        columns={}
        for col,text in cells:
            key=''.join(normalize('NFKC',text).casefold().split())
            for i,pattern in enumerate(patterns):
                if re.fullmatch(pattern,key):
                    if i in columns:return None
                    columns[i]=(col,'@'+locale)
        if len(columns)==3:return [columns[i] for i in range(3)]


def review_values(values,columns):
    locale=columns[0][1]
    if locale not in ('@en','@ja','@ko','@ru'):return verify_row(values,columns)
    symbols={'@en':r'[$€£]','@ja':r'[¥円]','@ko':r'[₩원]','@ru':r'руб[.]?|₽'}
    clean=[]
    currencies=set()
    for j,raw in enumerate(values):
        text=normalize('NFKC',raw).strip().lower()
        if j:
            unit=symbols[locale]
            m=re.fullmatch(rf'({unit})?\s*(.+?)\s*({unit})?',text)
            if not m or (m[1] and m[3]):return None
            if locale=='@en' and (m[1] or m[3]):currencies.add(m[1] or m[3])
            text=m[2]
        if locale=='@ru':
            if not re.fullmatch(r'(?:\d{1,3}(?: \d{3})+|\d+)(?:,\d{1,2})?',text):return None
            text=text.replace(' ','').replace(',','.')
        elif not re.fullmatch(r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,4})?',text):
            return None
        clean.append(text)
    if len(currencies)>1:return None
    return verify_row(clean,columns)


def review_rows(page,g):
    columns=None
    for i in range(min(3,g.rows)):
        columns=review_roles((c.col,c.text) for c in g.row(i) if c.across==1)
        if columns:
            break
    if not columns:
        return
    for row in range(i+1,g.rows):
        cells=[g.cells.get((row,col)) for col,_ in columns]
        if not all(c and c.across==c.down==1 for c in cells):
            continue
        texts=[c.text.strip() for c in cells]
        if review_values(texts,columns) is False:
            if any(v.get('reason')=='amount-mismatch' and v.get('bbox')==list(g.bounds(cells[-1]))
                   for v in page.review):continue
            page.review.append(dict(reason='amount-mismatch',bbox=list(g.bounds(cells[-1])),
                         row=row+1,column=cells[-1].col+1,values=texts,
                         text=' × '.join(texts[:2])+' ≠ '+texts[2]))
            page.warnings.append(f'表格第 {row+1} 行的数量、单价和金额不符，请核对折扣和舍入')
