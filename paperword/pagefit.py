"""Recover local column bands and bounded table layout without a renderer."""
from dataclasses import replace
from statistics import median

def plan(page,pg):
    if (page.labels or page.fields or page.rotation or page.mode!='text'
            or not 18<=len(page.lines)<=130 or max(page.width,page.height)>1440
            or any(r['type'] in ('reading-columns','native-zones','editable-math','native-details')
                   for r in page.regions)
            or any(l.equation or l.rtl or any(t.rotated or t.field_fill or t.inline_math or
                   t.confidence is not None for t in l.tokens) for l in page.lines)):
        return {}
    if len(page.tables)==1 and not page.pictures:
        g=page.tables[0]
        if g.origin!='vector' or any(c.nested or c.pictures for c in g.cells.values()):return {}
        box=g.box
        if (not any(c.text.strip() for c in g.cells.values()) and 80<box.h<.35*page.height
                and .18*page.width<box.w<.48*page.width and len(pg.curves)<1200
                and any(c.get('stroke') and len(c.get('pts',()))>=12 and
                        c['width']>.7*box.w and c['height']>.45*box.h and
                        box.left<=c['x0'] and c['x1']<=box.right and
                        box.top<=c['top'] and c['bottom']<=box.bottom for c in pg.curves)):
            ticks=[l for l in page.lines if box.top<l.box.y<box.bottom
                   and any(t.text.isdecimal() and box.right<t.box.x<box.right+40 for t in l.tokens)]
            if len(ticks)>=3:return dict(route='axis')
        if (page.footer and 10<=g.rows<=32 and 3<=g.cols<=9 and .72*page.height<box.bottom
                and 0<page.footer.box.top-box.bottom<60 and
                sum(l.box.top>=box.bottom and l.size<9 for l in page.lines)>=2
                and all(c.down==1 and c.across==1 for c in g.cells.values())
                and median(b-a for a,b in zip(g.ys,g.ys[1:]))<16):
            return dict(route='notes')
        return {}
    if (page.tables or any(p.kind!='header-rule' for p in page.pictures)
            or len(page.lines)<35 or page.lines[-1].box.bottom<page.height*.83):
        return {}
    lines=page.lines
    # A title or a wide table masks the gutter in the global column detector.
    # Require evidence of staggered rows before trying a shorter window.
    if sum(b.box.top-a.box.top<.85*min(a.size,b.size)
           for a,b in zip(lines,lines[1:]))<3:return {}
    from .columns import detect
    starts=[i for i in range(1,len(lines)-23)
            if lines[i].box.top-lines[i-1].box.bottom>max(4,.5*lines[i].size)]
    for i in starts[:10]:
        r=detect(replace(page,lines=lines[i:]))
        if not r or r['columns']!=2 or r['first']>1:continue
        a=i+r['first'];z=i+r['end']
        if len(lines)-z>4 or abs(r['cuts'][0]-.5*page.width)>.075*page.width:continue
        if any(t.leader for l in lines[a:z] for t in l.tokens):continue
        r.update(first=a,end=z)
        return dict(route='band',layout=r)
    return {}


def place(page,decision):
    from .native_zones import _parts
    r=decision['layout']
    a=r['first']
    head=page.lines[:a]
    # A column-spanning table with staggered row labels must not consume
    # an extra line for each cell. Retain the editable words at their origins.
    if (a>=10 and any(p.kind=='header-rule' for p in page.pictures)
            and sum(sum(c.isdecimal() for c in l.text)>=5 for l in head)>=6):
        anchored=[x for l in head for x in _parts(l.tokens,split=.62)]
        if (len(anchored)<=225 and ''.join(''.join(l.text.split()) for l in head)
                ==''.join(''.join(l.text.split()) for l in anchored)):
            page.labels=anchored
            page.lines=page.lines[a:]
            r.update(first=0,end=r['end']-a)
    page.regions.extend([r,dict(type='section-fit',route='band',anchored=len(page.labels))])
