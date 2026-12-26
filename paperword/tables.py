"""Reconstruct rectangular grids from PDF paths or raster rulings, then join unambiguous continuations."""
from __future__ import annotations
from bisect import bisect_left, bisect_right
from collections import defaultdict
from copy import deepcopy
from ctypes import c_float
import re
import cv2
import numpy as np
import pypdfium2 as pdf
from .model import Box,Cell,Grid


def color_hex(color):
    if isinstance(color,(float,int)):
        color=(color,)*3
    if isinstance(color,(tuple,list)):
        if len(color)==1:
            color=color*3
        if len(color)==4:
            color=[(1-x)*(1-color[3]) for x in color[:3]]
        if len(color)==3:
            return "".join(f"{int(round(min(1,max(0,c))*255)):02X}" for c in color)
    return "000000"


def is_highlight(a):
    return (a["object_type"]=="rect" and a.get("fill") and not a.get("stroke")
            and 3<a["height"]<28 and color_hex(a.get("non_stroking_color"))
            in {"FFFF00","00FF00","00FFFF","FF00FF"})


def is_glyph_shading(a):
    # Word's shaded form fields are often exported as one flat rectangle per
    # half-width space. Their touching edges must not become table dividers.
    return (a["object_type"]=="rect" and not a.get("stroke") and a.get("fill")
            and 4<=a["height"]<=22 and 2<=a["width"]<=a["height"]*.95)


def vertical_window(raster,grid):
    """Find the visible y-range of overlong rules in a paginated PDF canvas."""
    height=raster.get_height()
    if raster.get_rotation() or any(abs(v)>.1 for v in raster.get_bbox()[:2]):
        return 0.,height
    raw=pdf.raw
    for obj in raster.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH]):
        x,b,r,t=obj.get_bounds()
        if r-x>3 or not grid.box.left-2<=x<=grid.box.right+2 or t-b<8:
            continue
        if not (abs(height-t-grid.box.top)<3 and t>height*.97 or abs(height-b-grid.box.bottom)<3 and b<height*.03):
            continue
        path=raw.FPDFPageObj_GetClipPath(obj)
        if not path:
            continue
        for i in range(raw.FPDFClipPath_CountPaths(path)):
            n=raw.FPDFClipPath_CountPathSegments(path,i)
            if n not in (4,5):
                continue
            points=set()
            for j in range(n):
                seg=raw.FPDFClipPath_GetPathSegment(path,i,j)
                u,v=c_float(),c_float()
                if not raw.FPDFPathSegment_GetPoint(seg,u,v) or raw.FPDFPathSegment_GetType(seg)==raw.FPDF_SEGMENT_BEZIERTO:
                    points.clear()
                    break
                points.add((round(u.value,3),round(height-v.value,3)))
            if len(points)!=4:
                continue
            xx,yy=map(set,zip(*points))
            if (len(xx)==len(yy)==2 and min(xx)<=grid.box.left+1 and max(xx)>=grid.box.right-1
                    and max(yy)-min(yy)>.25*height):
                return max(0.,min(yy)),min(height,max(yy))
    return 0.,height


def trim_rows(grid,top,bottom):
    """Clip intersecting rows, preserving each surviving span's single owner."""
    if grid.box.bottom<=top or grid.box.top>=bottom:
        return None
    first=max(0,bisect_right(grid.ys,top)-1)
    stop=min(grid.rows,bisect_left(grid.ys,bottom))
    ys=grid.ys[first:stop+1]
    ys[0],ys[-1]=max(top,ys[0]),min(bottom,ys[-1])
    cells={}
    for c in grid.cells.values():
        start,end=max(first,c.row),min(stop,c.row+c.down)
        if start<end:
            c.row,c.down=start-first,end-start
            cells[c.row,c.col]=c
    grid.cells,grid.ys=cells,ys
    return grid


def join_open_top(grids,lines,dx,dy):
    """An open continuation can have only its internal columns closed at the top.

    Require touching rows, matched interior axes and measured outer verticals.
    Do this before distributing text so the two open side cells own their words.
    """
    ordered=sorted(grids,key=lambda g:g.box.top)
    out=[]
    for g in ordered:
        head=out[-1] if out else None
        if (head and head.rows==1 and g.rows>=2 and g.cols>=4
                and abs(head.box.bottom-g.box.top)<1.0
                and len(head.xs)==len(g.xs)-2
                and all(abs(a-b)<1.5 for a,b in zip(head.xs,g.xs[1:-1]))
                and all(c.across==1 for c in head.cells.values())):
            def crosses(x):
                return any(abs(e["x0"]-dx-x)<2 and e["width"]<1.5
                           and e["top"]-dy<=head.box.top+4 and e["bottom"]-dy>=g.box.top-2
                           for e in lines)
            if all(crosses(x) for x in (g.xs[0],g.xs[-1])):
                out.pop()
                g.ys.insert(0,head.box.top)
                for c in g.cells.values():
                    c.row+=1
                g.cells={(c.row,c.col):c for c in g.cells.values()}
                for col in range(g.cols):
                    g.cells[0,col]=Cell(0,col)
        out.append(g)
    return out


def vector_tables(page, dx,dy, warnings,raster=None):
    # Ignore large background rectangles, but keep thin bars and alternating cell fills.
    pg=page.filter(lambda a: not is_glyph_shading(a) and not is_highlight(a) and
                   not (a["object_type"]=="rect" and a.get("fill") and not a.get("stroke")
                        and color_hex(a.get("non_stroking_color"))=="FFFFFF") and
                   (a["object_type"]!="rect" or a["width"]<page.width*.95
                    or a["height"]<page.height*.38 or a.get("stroke")))
    if len(pg.edges)<4:
        return []
    if len(pg.edges)>12000:
        warnings.append("图形线条过多，未自动重建表格")
        return []
    fills=[(Box(r["x0"]-dx,r["top"]-dy,r["x1"]-dx,r["bottom"]-dy),
            color_hex(r.get("non_stroking_color"))) for r in pg.rects if
           r["fill"] and r["width"]>5 and r["height"]>4 and r["width"]<page.width*.99]
    result=[]
    for t in pg.find_tables():
        xs=sorted({x for c in t.cells for x in (c[0],c[2])})
        ys=sorted({y for c in t.cells for y in (c[1],c[3])})
        if len(xs)<3 or len(ys)<2 or xs[-1]-xs[0]<32 or ys[-1]-ys[0]<9:
            continue
        if len(xs)*len(ys)>20000 or len(xs)>64:
            warnings.append("表格网格过密，保留内容并标记复核")
            continue
        grid=Grid([x-dx for x in xs],[y-dy for y in ys],{})
        if any(grid.box.overlap(other.box)>.85 for other in result):
            continue
        occupied=set()
        for l,u,r,b in t.cells:
            i,j=bisect_left(ys,u),bisect_left(xs,l)
            end,stop=bisect_left(ys,b),bisect_left(xs,r)
            slots={(a,k) for a in range(i,end) for k in range(j,stop)}
            if slots & occupied:
                continue
            grid.cells[i,j]=Cell(i,j,end-i,stop-j)
            occupied.update(slots)
        # A table with only internal vertical borders has open outside cells on unshaded rows.
        for i in range(grid.rows):
            for j in range(grid.cols):
                if (i,j) not in occupied:
                    grid.cells[i,j]=Cell(i,j)
        for c in grid.cells.values():
            b=grid.bounds(c)
            c.fill=next((color for f,color in fills if f.contains(b.x,b.y) and color!="FFFFFF"),"")
        # Sparse colored rules are common on shaded statistical tables. Fill rectangle edges
        # aid cell detection but are not printed borders in the source.
        rules=[(Box(e["x0"]-dx,e["top"]-dy,e["x1"]-dx,e["bottom"]-dy),
                color_hex(e.get("stroking_color")),max(3,min(16,round((e.get("linewidth") or .5)*8))))
               for e in pg.lines if e.get("stroke") and min(e["width"],e["height"])<.8
               and grid.box.contains((e["x0"]+e["x1"])/2-dx,(e["top"]+e["bottom"])/2-dy,2)]
        if 3<=len(rules)<=500 and any(rgb!="000000" for _,rgb,_ in rules):
            for c in grid.cells.values():
                b=grid.bounds(c)
                c.borders={}
                for side,x,y in (("top",b.x,b.top),("bottom",b.x,b.bottom),
                                 ("left",b.left,b.y),("right",b.right,b.y)):
                    for rect,rgb,sz in rules:
                        if rect.contains(x,y,1.6):
                            c.borders[side]=(rgb,sz)
                            break
        if raster is not None and (grid.box.top<raster.get_height()*.03 or grid.box.bottom>raster.get_height()*.97):
            top,bottom=vertical_window(raster,grid)
            if grid.box.top<top or grid.box.bottom>bottom:
                warnings.append("跨出纸张的表框已按可见范围裁切，请检查跨页行")
                # A vertical continuation can extend a few points beyond the
                # last full horizontal rule. Don't create a phantom blank row.
                next_y=grid.ys[min(grid.rows,bisect_left(grid.ys,top))]
                prev_y=grid.ys[max(0,bisect_right(grid.ys,bottom)-1)]
                if grid.box.top<top and 0<next_y-top<5 and next_y<grid.box.bottom:
                    top=next_y
                if grid.box.bottom>bottom and 0<bottom-prev_y<5 and prev_y>grid.box.top:
                    bottom=prev_y
                grid=trim_rows(grid,top,bottom)
                if not grid:
                    continue
        result.append(grid)
    return join_open_top(result,pg.lines,dx,dy)


def axes(mask,axis,spacing=5):
    profile=mask.sum(axis=axis)
    points=np.flatnonzero(profile>max(10,profile.max()*.11))
    if not len(points):
        return []
    groups=np.split(points,np.where(np.diff(points)>max(5,spacing))[0]+1)
    return [round(float(np.average(seg,weights=profile[seg]))) for seg in groups]


def inset_table(xs,ys,hor,ver,region):
    """Separate one inset, rectangular ruled table even when its top/bottom touches the host.

    Require repeated short rules with matching ends and a narrow gutter on BOTH
    sides. A regular multi-row header or a group of merged cells stays flat.
    """
    if len(xs)<7 or len(ys)<4:
        return
    h,w=hor.shape
    sx,sy=w/region.w,h/region.h
    tol=max(3,round(2.8*max(sx,sy)))
    def span(mask,pos,start,end):
        row=np.any(mask[max(0,pos-tol):pos+tol+1,start:end+1],axis=0)
        hits=np.flatnonzero(row)
        if hits.size<2 or len(hits)<.83*(hits[-1]-hits[0]):
            return None
        return start+hits[0],start+hits[-1]
    bands=[span(hor,y,xs[0],xs[-1]) for y in ys]
    if any(b is None for b in bands):
        return
    short=[i for i,(a,b) in enumerate(bands) if b-a<.88*(xs[-1]-xs[0])]
    if len(short)<2 or short[0]==0 or short[-1]==len(ys)-1 or short!=list(range(short[0],short[-1]+1)):
        return
    l,r=bands[short[0]]
    left,right=[min(range(len(xs)),key=lambda j:abs(xs[j]-v)) for v in (l,r)]
    if left<2 or right>len(xs)-3 or right-left<2:
        return
    if any(abs(bands[i][0]-xs[left])>tol*1.6 or abs(bands[i][1]-xs[right])>tol*1.6 for i in short):
        return
    gaps=xs[left]-xs[left-1],xs[right+1]-xs[right]
    if min(gaps)<3*sx or max(gaps)>min(18*sx,.14*(r-l)) or max(gaps)>2.5*min(gaps):
        return
    columns=[span(ver.T,x,ys[0],ys[-1]) for x in xs]
    if any(c is None for c in columns):
        return
    start,end=columns[left]
    top,bottom=[min(range(len(ys)),key=lambda i:abs(ys[i]-v)) for v in (start,end)]
    if top not in (short[0]-1,short[0]) or bottom not in (short[-1],short[-1]+1) or bottom-top<2:
        return
    for j,(u,v) in enumerate(columns):
        a,b=(ys[top],ys[bottom]) if left<=j<=right else (ys[0],ys[-1])
        if max(abs(u-a),abs(v-b))>tol*2:
            return
    def rectangle(xx,yy):
        return Grid([region.left+i/sx for i in xx],[region.top+i/sy for i in yy],
                    {(i,j):Cell(i,j) for i in range(len(yy)-1) for j in range(len(xx)-1)},"raster")
    parent=rectangle(xs[:left]+xs[right+1:],ys[:short[0]]+ys[short[-1]+1:])
    parent.cells[short[0]-1,left-1].nested=rectangle(xs[left:right+1],ys[top:bottom+1])
    return parent


def compact_axes(g):
    """Drop phantom lines which split no cell, preserving all actual merged spans."""
    rows=sorted({0,g.rows}|{c.row for c in g.cells.values()})
    cols=sorted({0,g.cols}|{c.col for c in g.cells.values()})
    if len(rows)==len(g.ys) and len(cols)==len(g.xs):
        return g
    r={v:i for i,v in enumerate(rows)}
    k={v:i for i,v in enumerate(cols)}
    cells={}
    for c in g.cells.values():
        i,j=r[c.row],k[c.col]
        cells[i,j]=Cell(i,j,r[c.row+c.down]-i,k[c.col+c.across]-j)
    return Grid([g.xs[j] for j in cols],[g.ys[i] for i in rows],cells,"raster")


def photo_grid(img,region):
    """Rectify a large photographed form for ruling detection only.

    OCR and retained artwork use the original pixels. Map grid axes to the
    average of their image-space ends, since Word cells are rectangular.
    """
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    h,w=gray.shape
    if np.mean(gray)>225 or min(h,w)<500:
        return
    ink=cv2.adaptiveThreshold(gray,255,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY_INV,53,8)
    ink=cv2.morphologyEx(ink,cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
    shapes,_=cv2.findContours(ink,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    if not shapes:
        return
    c=max(shapes,key=cv2.contourArea)
    if not .25*w*h<cv2.contourArea(c)<.9*w*h:
        return
    quad=cv2.approxPolyDP(c,.015*cv2.arcLength(c,True),True)
    if len(quad)!=4 or not cv2.isContourConvex(quad):
        return
    a,b,c,d=sorted(quad[:,0],key=lambda v:v[1])
    tl,tr=sorted([a,b],key=lambda v:v[0])
    bl,br=sorted([c,d],key=lambda v:v[0])
    if max(abs(tl[0]-bl[0]),abs(tr[0]-br[0]),abs(tl[1]-tr[1]),abs(bl[1]-br[1]))>.06*min(w,h):
        return
    l,r=(tl[0]+bl[0])/2,(tr[0]+br[0])/2
    t,b=(tl[1]+tr[1])/2,(bl[1]+br[1])/2
    mat=cv2.getPerspectiveTransform(np.float32([tl,tr,br,bl]),np.float32([[l,t],[r,t],[r,b],[l,b]]))
    flat=cv2.warpPerspective(img,mat,(w,h),borderValue=(255,255,255))
    mono=cv2.cvtColor(flat,cv2.COLOR_BGR2GRAY)
    ink=cv2.adaptiveThreshold(mono,255,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY_INV,53,8)
    ink=cv2.morphologyEx(ink,cv2.MORPH_CLOSE,np.ones((5,5),np.uint8))
    rings,tree=cv2.findContours(ink,cv2.RETR_CCOMP,cv2.CHAIN_APPROX_SIMPLE)
    if tree is None:
        return
    outer=max(range(len(rings)),key=lambda j:cv2.contourArea(rings[j]))
    boxes=[]
    for i,c in enumerate(rings):
        if tree[0,i,3]!=outer:
            continue
        x,y,cw,ch=cv2.boundingRect(c)
        if cw>w*.045 and ch>h*.02 and cv2.contourArea(c)>.74*cw*ch:
            boxes.append((x,y,x+cw,y+ch))
    if not 12<=len(boxes)<=500:
        return
    def cluster(coords,tolerance):
        a=np.sort(list(coords))
        return [float(np.median(chunk)) for chunk in np.split(a,np.flatnonzero(np.diff(a)>tolerance)+1)]
    xs=cluster((x for box in boxes for x in box[::2]),w*.016)
    ys=cluster((y for box in boxes for y in box[1::2]),h*.006)
    if (len(xs)<4 or len(ys)<5 or (xs[-1]-xs[0])*(ys[-1]-ys[0])<.87*(r-l)*(b-t)):
        return
    g=Grid([region.left+i*region.w/w for i in xs],[region.top+i*region.h/h for i in ys],{},"raster")
    used=set()
    for box in boxes:
        j,i,right,bottom=[int(np.argmin(np.abs(np.asarray(axis)-v)))
                          for v,axis in zip(box,(xs,ys,xs,ys))]
        slots={(a,k) for a in range(i,bottom) for k in range(j,right)}
        if not slots or used & slots:
            return
        used.update(slots)
        g.cells[i,j]=Cell(i,j,bottom-i,right-j)
    if len(used)==g.rows*g.cols:
        return g


def same_rules(a,b):
    return (a.rows==b.rows and a.cols==b.cols and
            all(abs(x-y)<=1.5 for x,y in zip(a.xs+a.ys,b.xs+b.ys)))


def missing_dividers(g):
    # Random, partial horizontal merges across many rows in an otherwise
    # regular grid are characteristic of faint vertical ink.
    rows={c.row for c in g.cells.values() if 1<c.across<g.cols-1}
    return g.rows>=5 and g.cols>=5 and len(rows)>=max(3,g.rows*.35)


def corroborated_grid(img,region,g,second):
    if not second:
        second.extend(raster_tables(img,region,repair=2))
    def spans(grid):
        return {(c.row,c.col,c.down,c.across) for c in grid.cells.values()}
    return any(same_rules(g,other) and spans(g)==spans(other) for other in second)


def empty_photo_grid(img,region,g,words):
    """Only discard a small empty grid inside a continuous-tone colour image."""
    if (min(g.rows,g.cols)<3 or g.box.w*g.box.h>.16*region.w*region.h or
        any(c.nested or c.tokens for c in g.cells.values()) or
        any(t.text.strip() and t.box.overlap(g.box)>.25 for t in words)):
        return False
    h,w=img.shape[:2]
    l,t,r,b=(round(v) for v in g.box.offset(-region.left,-region.top))
    crop=img[max(0,round(t*h/region.h)):round(b*h/region.h),
             max(0,round(l*w/region.w)):round(r*w/region.w)]
    if min(crop.shape[:2])<60 or crop.ndim!=3:return False
    if (np.ptp(crop,axis=2)>20).mean()<.25:return False
    gray=cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY)
    if gray.std()<32 or np.count_nonzero(np.bincount(gray.ravel())>gray.size*.0008)<90:
        return False
    # Even highly coloured blank forms have long, straight horizontal and
    # vertical edges. Require both axes to lack these before rejecting.
    edges=cv2.Canny(gray,48,116)
    for axis in (edges,edges.T):
        n=max(8,axis.shape[1]//6)
        straight=cv2.morphologyEx(axis,cv2.MORPH_OPEN,np.ones((1,n),np.uint8))
        if (straight>0).mean(axis=1).max()>.55:return False
    return True


def diagram_grid(img,region,g,words):
    """Reject a dense pseudo-grid only with weak dividers AND little cell content."""
    if min(g.cols,g.rows)<5 or len(g.cells)<32 or any(c.nested for c in g.cells.values()):
        return False
    from bisect import bisect_right
    occupied={(bisect_right(g.ys,t.box.y),bisect_right(g.xs,t.box.x))
              for t in words if t.text.strip() and g.box.contains(t.box.x,t.box.y)}
    if len(occupied)>.4*len(g.cells):
        return False
    h,w=img.shape[:2]
    xs=np.rint((np.asarray(g.xs)-region.left)*w/region.w).astype(int).clip(0,w)
    ys=np.rint((np.asarray(g.ys)-region.top)*h/region.h).astype(int).clip(0,h)
    if xs[-1]-xs[0]<80 or ys[-1]-ys[0]<80:
        return False
    ink=np.uint8(cv2.cvtColor(img[ys[0]:ys[-1],xs[0]:xs[-1]],cv2.COLOR_BGR2GRAY)<180)
    def weak(plane,dividers,length):
        mask=cv2.morphologyEx(plane,cv2.MORPH_OPEN,np.ones((max(12,length//70),1),np.uint8))
        # Check the whole span at each proposed interior divider. Do not
        # count short strokes of diagram lettering as structural rules.
        for x in dividers[1:-1]-dividers[0]:
            if mask[:,max(0,x-4):x+5].max(axis=1).mean()>.55:
                return False
        return True
    return weak(ink,xs,h) or weak(ink.T,ys,w)


def robust_tables(img,region):
    """Keep well-formed grids. Retry faint, broken rules with local contrast."""
    basic=raster_tables(img,region)
    if min(img.shape[:2])<350 or any(c.nested for g in basic for c in g.cells.values()):
        return basic
    fragmented=any(a.box.overlap(b.box)>.04 or b.box.overlap(a.box)>.04
                   for i,a in enumerate(basic) for b in basic[i+1:])
    second=[]
    if basic and not fragmented:
        if any(missing_dividers(old) for old in basic):
            candidates=raster_tables(img,region,repair=1)
            for i,old in enumerate(basic):
                if not missing_dividers(old):
                    continue
                for fresh in candidates:
                    if not same_rules(old,fresh) or len(fresh.cells)<len(old.cells)+3:
                        continue
                    # Preserve every existing boundary and intact spanning title/footer.
                    if any((r,c) not in fresh.cells or
                           (cell.across==old.cols and fresh.cells[r,c].across!=old.cols) or
                           cell.down!=fresh.cells[r,c].down for (r,c),cell in old.cells.items()):
                        continue
                    if corroborated_grid(img,region,fresh,second):
                        basic[i]=fresh
                        break
        return basic
    photo=photo_grid(img,region)
    if photo and all(g.box.overlap(photo.box)>.85 for g in basic):
        return [photo]
    recovered=[]
    for g in raster_tables(img,region,repair=1):
        g=compact_axes(g)
        if (g.rows==2 and g.cols>=4 and len(g.cells)==g.cols*2
                and g.box.w>.50*region.w and g.box.h>.060*region.h
                and min(np.diff(g.xs))>10 and min(np.diff(g.ys))>14
                and corroborated_grid(img,region,g,second)):
            recovered.append(g)
            continue
        if not (g.cols>=3 and g.rows>=3 and g.box.w>.35*region.w
                and g.box.h>.09*region.h and min(np.diff(g.xs))>8
                and len(g.cells)>=g.rows*1.8):
            continue
        recovered.append(g)
    if recovered and all(any(g.box.overlap(new.box)>.85 for new in recovered) for g in basic):
        return recovered
    return basic


def faint_separator(gray,row,left,right,tol):
    """A short rule can vanish in morphological opening. Require both white shoulders."""
    trim=max(3,min(tol,(right-left)//6))
    if right-left-2*trim<15 or row<tol+5 or row+tol+5>=gray.shape[0]:
        return False
    band=gray[row-tol-4:row+tol+5,left+trim:right-trim]
    for i in range(4,len(band)-4):
        line=band[i].astype(np.int16)
        surround=np.minimum(band[i-4],band[i+4])
        if np.mean((line<206)&(surround-line>=34))>.88:
            return True
    return False


def raster_tables(img,region,*,repair=0):
    """Connected components isolate separate tables; a missing interior rule implies a potential merge."""
    h,w=img.shape[:2]
    if min(w,h)<60:
        return []
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    ink=np.uint8(gray<155)
    if repair:
        ink=cv2.adaptiveThreshold(gray,1,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY_INV,35,11)
    def opened(width,height):
        layer=ink
        if repair:
            cross=np.ones((repair,1) if width>1 else (1,repair),np.uint8)
            along=np.ones((1,7) if width>1 else (7,1),np.uint8)
            layer=cv2.morphologyEx(cv2.dilate(ink,cross),cv2.MORPH_CLOSE,along)
        return cv2.morphologyEx(layer,cv2.MORPH_OPEN,cv2.getStructuringElement(cv2.MORPH_RECT,(width,height)))
    hor=opened(max(28,w//18),1)
    ver=opened(1,max(28,h//22))
    mask=cv2.dilate(hor|ver,np.ones((5,5),np.uint8))
    contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    tables=[]
    for contour in contours:
        x,y,ww,hh=cv2.boundingRect(contour)
        if ww<w*.15 or hh<h*.036 or ww*hh<w*h*.015:
            continue
        xs=[x+i for i in axes(ver[y:y+hh,x:x+ww],0,round(3*w/region.w))]
        ys=[y+i for i in axes(hor[y:y+hh,x:x+ww],1,round(4*h/region.h))]
        # Glyph stems in a small screenshot may look like short dividers.
        # A true divider spans at least one row, including its intersections.
        if not (3<=len(xs)<=64 and 2<=len(ys)<=250 and len(xs)*len(ys)<12000):
            continue
        if xs[-1]-xs[0]<ww*.8 or ys[-1]-ys[0]<hh*.8:
            continue
        parent=inset_table(xs,ys,hor,ver,region)
        if parent:
            tables.append(parent)
            continue
        if len(ys)>1:
            tol=max(3,round((3.6 if len(ys)==2 else 1.8)*w/region.w))
            xs=[xx for xx in xs if any(np.mean(np.any(ver[a:b,max(0,xx-tol):xx+tol+1],1))>.70
                                      for a,b in zip(ys,ys[1:]))]
        if len(xs)<3:
            continue
        if len(ys)==2:
            # One-row continuation: two long, unbroken edges, four or more
            # columns and substantial height. Avoid form fields and underlines.
            if len(xs)<5 or hh<40*h/region.h or any(
                    np.mean(np.any(hor[max(0,y0-tol):y0+tol+1,xs[0]:xs[-1]],0))<.82 for y0 in ys):
                continue
        if xs[-1]-xs[0]<ww*.8 or ys[-1]-ys[0]<hh*.8:
            continue
        grid=Grid([region.left+i*region.w/w for i in xs],
                  [region.top+i*region.h/h for i in ys],{},"raster")
        roots={(i,j):(i,j) for i in range(grid.rows) for j in range(grid.cols)}
        def find(a):
            while a!=roots[a]:
                roots[a]=roots[roots[a]]
                a=roots[a]
            return a
        def join(a,b):
            roots[find(b)]=find(a)
        tol=max(4,int(max(ww,hh)*.006))
        for i,(top,bot) in enumerate(zip(ys,ys[1:])):
            for j,(left,right) in enumerate(zip(xs,xs[1:])):
                if j and np.mean(np.any(ver[top:bot,max(0,left-tol):left+tol+1],axis=1))<.32:
                    join((i,j-1),(i,j))
                if (i and np.mean(np.any(hor[max(0,top-tol):top+tol+1,left:right],axis=0))<.32
                        and not faint_separator(gray,top,left,right,tol)):
                    join((i-1,j),(i,j))
        groups=defaultdict(list)
        for slot in roots:
            groups[find(slot)].append(slot)
        for slots in groups.values():
            rows,cols=zip(*slots)
            a,b=min(rows),min(cols)
            down,across=max(rows)-a+1,max(cols)-b+1
            if down*across==len(slots):
                grid.cells[a,b]=Cell(a,b,down,across)
            else:
                for i,j in slots:
                    grid.cells[i,j]=Cell(i,j)
        if len(grid.cells)>=4:
            tables.append(grid)
    return sorted(tables,key=lambda g:g.box.top)


def mark_header(grid):
    first=grid.row(0)
    text="".join(c.text for c in first)
    # A paragraph spilling into the middle of a previous row is not a heading,
    # even if it contains words such as 项目 or 金额.
    if sum(bool(c.text) for c in first)<2:
        return
    if len(first)>=2 and (re.search("序号|项目|规格|单价|金额|编号|同比|季度|名称|合计",text)
                          or sum(bool(c.fill) for c in first)>1):
        grid.repeat=min(grid.rows-1,max(c.down for c in first))


def repeated_heading(head,tail):
    """Compare every row including merged spans before folding duplicate headings."""
    n=head.repeat
    if not n or n>=tail.rows or n>=head.rows:
        return 0
    def header(g):
        return [(c.row,c.col,c.down,c.across,re.sub(r"\s","",c.text))
                for i in range(n) for c in g.row(i)]
    left=header(head)
    if not any(t[-1] for t in left) or left!=header(tail):
        return 0
    for g in (head,tail):
        if any(c.row+c.down>n or c.pictures or c.nested
               for i in range(n) for c in g.row(i)):
            return 0
    if n>1 or len(head.row(0))<head.cols:
        if (head.origin!='vector' or tail.origin!='vector' or tail.repeat!=n
                or any(abs((head.ys[i]-head.ys[0])-(tail.ys[i]-tail.ys[0]))>1.5
                       for i in range(1,n+1))):
            return 0
    return n


def stitch(pages):
    """Join only isolated table continuations with equal geometry and a verified row sequence."""
    for pos in range(1,len(pages)):
        a,b=pages[pos-1],pages[pos]
        if a.absorbed or b.number!=a.number+1 or not a.tables or len(b.tables)!=1 or b.lines or b.pictures:
            continue
        head,tail=a.tables[-1],b.tables[0]
        if (not head.repeat or head.cols!=tail.cols or head.rows<2 or tail.rows<2 or abs(a.width-b.width)>2
                or head.box.bottom<a.height*.74 or tail.box.top>b.height*.22
                or any(abs(x-y)>3 for x,y in zip(head.xs,tail.xs))
                or any(l.box.top>head.box.bottom for l in a.lines)):
            continue
        last=head.row(head.rows-1)
        first=tail.row(0)
        if not first or len(last)!=head.cols or not last[0].text.isdecimal():
            continue
        skip=repeated_heading(head,tail)
        if not skip and (len(first)!=head.cols or tail.repeat and head.repeat>1):
            continue
        extra=tail.row(skip)
        if not extra:
            continue
        split=not extra[0].text and any(c.text for c in extra[1:])
        next_row=tail.row(skip+int(split))
        if not next_row or next_row[0].text!=str(int(last[0].text)+1):
            continue
        if split and (len(extra)!=head.cols or any(c.down>1 or c.pictures for c in extra)):
            continue
        first_end=head.ys[-1]
        if not skip and b.footer:
            # Joining adds a repeating header that may not exist in the original
            # second sheet. Keep two editable tables if it encroaches on the footer.
            start=min([l.box.top for l in a.lines]+[t.box.top for t in a.tables])
            title=head.ys[head.repeat]-head.ys[0]
            if start+title+tail.box.h>b.footer.box.top-2:
                b.warnings.append("重复表头可能挤占页脚，保留两页独立表格")
                continue
        if split:
            # Word can move a reconstituted row in its entirety onto the next
            # sheet. Don't join if the row plus the remaining tail cannot fit.
            required=(head.ys[-1]-head.ys[-2])+(tail.ys[-1]-tail.ys[skip])
            header_height=head.ys[head.repeat]-head.ys[0]
            first_top=min(line.box.top for line in a.lines) if a.lines else head.box.top
            if required+header_height+first_top>b.height*.92:
                b.warnings.append("跨页长行合并后可能多出一页，保留原分页")
                continue
        # Retain only pages whose objects will actually be mutated. A printed
        # continuation may need its two original sections back.
        a.before_join=deepcopy((a,b))
        if split:
            for old,new in zip(last,extra):
                # Rebase continuation tokens below the preceding line so text order is stable.
                shift=old.tokens[-1].box.bottom-new.tokens[0].box.top+3 if old.tokens and new.tokens else 0
                for t in new.tokens:
                    t.box=t.box.offset(0,shift)
                old.tokens.extend(new.tokens)
            head.ys[-1]+=tail.ys[skip+1]-tail.ys[skip]
            skip+=1
        head.first_end=first_end
        offset=head.rows-skip
        for (r,j),c in tail.cells.items():
            if r>=skip:
                c.row=r+offset
                head.cells[c.row,j]=c
        for i in range(skip,tail.rows):
            head.ys.append(head.ys[-1]+tail.ys[i+1]-tail.ys[i])
        head.repeat=max(1,head.repeat)
        head.continued+=1
        b.absorbed=True
        b.warnings.append("续表已合入上一页，分页由 Word 自动计算")
        b.tables.clear()
