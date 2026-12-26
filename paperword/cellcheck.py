"""Recheck suspicious OCR across ruled cells against the physical column edges."""
import re
from dataclasses import replace
from decimal import Decimal
from .model import Box
from .refine import patch


def agrees(raw,parts):
    """No numeric inference. Accept only the same characters in the same order."""
    if not 3<=len(parts)<=4 or not all(parts):
        return False
    sep=r'[|丨│｜]'
    if len(re.findall(sep,raw))!=len(parts)-1:
        return False
    items=re.split(sep,raw)
    if items[-1].endswith('」') and re.fullmatch(r'\d+(套|台|件|个|张|本|箱|只|组)',parts[-1]):
        items[-1]=items[-1][:-1]
    return items==parts and any(re.fullmatch(r'\d{2,12}(?:\.\d{1,4})?',s) for s in parts)


def crops(image,region,boxes,y,height):
    rois=[]
    for b in boxes:
        for pad in (1.1,1.75):
            roi,_=patch(image,region,Box(b.left+pad,max(b.top+1,y-height),
                                         b.right-pad,min(b.bottom-1,y+height)))
            if roi is None or min(roi.shape[:2])<12:
                return []
            rois.append(roi)
    return rois


def split_bands(ocr,image,region,g,words,page):
    for tok in list(words):
        if (tok.confidence is None or not g.box.contains(tok.box.x,tok.box.y) or
                not 2<=len(re.findall('[|丨│｜]',tok.text))<=3 or
                not re.search(r'\d\d',tok.text)):
            continue
        cells=[]
        for cell in g.cells.values():
            b=g.bounds(cell)
            if (b.top<tok.box.y<b.bottom and
                    min(b.right,tok.box.right)-max(b.left,tok.box.left)>=.5*b.w):
                cells.append(cell)
        cells.sort(key=lambda c:c.col)
        if not 3<=len(cells)<=4 or any(c.nested or c.down!=1 or c.across!=1 for c in cells):
            continue
        if cells[-1].col-cells[0].col!=len(cells)-1:
            continue
        boxes=[g.bounds(c) for c in cells]
        if any(b.contains(t.box.x,t.box.y) for t in words if t is not tok for b in boxes):
            continue
        images=crops(image,region,boxes,tok.box.y,max(8,tok.box.h*.65))
        if not images:
            continue
        reads=ocr.read_cells(images)
        parts=[s.strip() for s,v in reads[::2]]
        if (len(reads)!=len(images) or min(v for _,v in reads)<.93 or
            [s.strip() for s,v in reads[1::2]]!=parts or not agrees(tok.text,parts)):
            page.review.append(dict(reason='cross-cell-review',text=tok.text,bbox=list(tok.box)))
            continue
        words.remove(tok)
        for j,(b,s) in enumerate(zip(boxes,parts)):
            area=Box(b.left+1,tok.box.top,b.right-1,tok.box.bottom)
            words.append(replace(tok,box=area,text=s,confidence=min(v for _,v in reads[j*2:j*2+2])))
        page.review.append(dict(reason='cross-cell-split',parts=parts,row=cells[0].row+1,
                       original=tok.text,text=' | '.join(parts),values=parts,bbox=list(tok.box)))


def edge_amounts(ocr,image,region,g,words,page):
    """A stray neighbour glyph may trail an integer amount. Protect units and fractions."""
    if g.cols<3 or g.rows<3:
        return
    by={}
    for key,c in g.cells.items():
        if c.down!=1 or c.across!=1 or c.nested:
            continue
        b=g.bounds(c)
        own=[t for t in words if b.contains(t.box.x,t.box.y)]
        if own:
            by[key]=own
    for head in range(min(3,g.rows)):
        headers={col:''.join(t.text.strip() for t in ts) for (i,col),ts in by.items() if i==head}
        amounts=[col for col,h in headers.items() if h in ('金额','合计','小计','总价')]
        qty=[col for col,h in headers.items() if h=='数量']
        unit=[col for col,h in headers.items() if re.fullmatch(r'\d*单价',h)]
        if all(len(cs)==1 for cs in (amounts,qty,unit)):
            break
    else:
        return
    a,q,u=amounts[0],qty[0],unit[0]
    good=0
    todo=[]
    for i in range(head+1,g.rows):
        if any(len(by.get((i,j),[]))!=1 for j in (a,q,u)):
            continue
        price,count,t=[by[i,j][0] for j in (u,q,a)]
        if not re.fullmatch(r'[1-9]\d{0,9}',price.text) or not re.fullmatch(r'[1-9]\d{0,5}',count.text):
            continue
        m=re.fullmatch(r'([1-9]\d{2,11})([一-鿿]?)',t.text)
        if not m or Decimal(m[1])!=Decimal(price.text)*Decimal(count.text):
            continue
        if not m[2]:
            good+=1
            continue
        if m[2] in '零〇一二三四五六七八九十百千万亿兆元角分整圆币含税折套台件米个组张箱吨只台支本户项人年月天次批起至约':
            continue
        b=g.bounds(g.cells[i,a])
        if (t.confidence is not None and t.box.right>b.right+1 and t.box.overlap(b)>.65
                and a+1<g.cols and (i,a+1) in by):
            todo.append((i,t,b,m[1]))
    if not good:
        return
    for i,t,b,expected in todo[:30]:
        imgs=crops(image,region,[b],t.box.y,max(9,.7*t.box.h))
        if not imgs:
            continue
        results=ocr.read_cells(imgs)
        if len(results)==2 and all(s==expected and v>=.97 for s,v in results):
            page.review.append(dict(reason='amount-edge',original=t.text,text=expected,row=i+1,
                                column=a+1,bbox=list(b)))
            t.text=expected
            t.box=t.box._replace(right=b.right-1)
            t.confidence=min(v for _,v in results)


def verify_grid(ocr,image,region,grids,words,page):
    for g in grids:
        if g.origin!='raster':
            continue
        split_bands(ocr,image,region,g,words,page)
        edge_amounts(ocr,image,region,g,words,page)
