"""Conservative recovery of faint outer columns beside a complete rectangular core."""
import cv2
import numpy as np
from .model import Grid,Cell
from .tables import raster_tables


def side_text(words,g,left,right):
    ys=[t.box.y for t in words if left<t.box.x<right and g.ys[0]<t.box.y<g.ys[-1]]
    return any(y<g.ys[1] for y in ys) and any(y>g.ys[1] for y in ys)


def edge_grid(img,region,g,words):
    # Do not expand nested / spanning cells. They need a separate merge decision.
    if (g.origin!='raster' or g.rows<3 or g.cols<3 or len(g.cells)!=g.cols*g.rows
            or any(c.nested for c in g.cells.values())):
        return g
    left,right=g.xs[0],g.xs[-1]
    reach=region.w*.20
    if not (side_text(words,g,left-reach,left) or side_text(words,g,right,right+reach)):
        return g

    def extensions(thickness):
        for candidate in raster_tables(img,region,repair=thickness):
            if (not g.cols<candidate.cols<=g.cols+2 or
                    abs(g.ys[0]-candidate.ys[0])>2 or abs(g.ys[-1]-candidate.ys[-1])>2 or
                    any(min(abs(y-z) for z in candidate.ys)>2 for y in g.ys)):
                continue
            xs=candidate.xs
            n=int(xs[0]<left-10)
            if not all(abs(x-y)<=2 for x,y in zip(g.xs,xs[n:])) or len(xs)-len(g.xs)-n>1:
                continue
            sides=[]
            if n:
                sides.append((xs[0],left))
            if xs[-1]>right+10:
                sides.append((right,xs[-1]))
            if len(sides)==candidate.cols-g.cols and all(
                    10<b-a<=reach and side_text(words,g,a,b) for a,b in sides):
                yield xs,sides
    first=list(extensions(1))
    if not first:
        return g
    others=list(extensions(2))
    for xs,sides in first:
        if not any(len(xs)==len(x) and all(abs(i-j)<1.5 for i,j in zip(xs,x)) for x,_ in others):
            continue
        h,w=img.shape[:2]
        gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        ink=cv2.adaptiveThreshold(gray,1,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY_INV,35,11)
        def closed(a,b):
            x1,x2=[round((x-region.left)*w/region.w) for x in [a,b]]
            ys=[round((y-region.top)*h/region.h) for y in g.ys]
            pad=max(3,round(2*w/region.w))
            if x2-x1<16 or min(x1,ys[0])<pad or x2+pad>=w or ys[-1]+pad>=h:
                return False
            # Require a continuous rule at every row boundary, with two closed sides.
            return (all(np.any(ink[y-pad:y+pad+1,x1:x2],axis=0).mean()>.77 for y in ys)
                    and all(np.any(ink[ys[0]:ys[-1],x-pad:x+pad+1],axis=1).mean()>.77 for x in (x1,x2)))
        if all(closed(a,b) for a,b in sides):
            # Adaptive recognition may see extra lines inside the table. Keep original rows.
            fixed=([xs[0]] if xs[0]<left-10 else [])+g.xs+([xs[-1]] if xs[-1]>right+10 else [])
            return Grid(fixed,g.ys.copy(),{(r,c):Cell(r,c) for r in range(g.rows) for c in range(len(fixed)-1)},'raster')
    return g
