"""Normalize overprinted PDF blanks without changing deliberate spacing."""
from dataclasses import replace


def enabled():
    return True


def restore(page):
    if not enabled():return
    dropped=0
    for line in page.lines:
        if line.equation or line.rtl or line.section_gap is not None or '\xa0' not in line.text:
            continue
        if any(t.field_fill or t.rotated or t.inline_math or t.confidence is not None
               or t.leader for t in line.tokens):continue
        clean=[]
        count=0
        for t in line.tokens:
            if (clean and (clean[-1].text,t.text)in ((' ','\xa0'),('\xa0',' '))
                    and abs(clean[-1].box.x-t.box.x)<.13*line.size
                    and min(t.box.w,clean[-1].box.w)>0
                    and min(t.box.right,clean[-1].box.right)-max(t.box.left,clean[-1].box.left)
                    >=.72*min(t.box.w,clean[-1].box.w)):
                earlier=clean[-1]
                clean[-1]=replace(earlier if earlier.text==' 'else t,box=earlier.box.union(t.box))
                count+=1
            else:clean.append(t)
        if not count:continue
        line.tokens=[replace(t,font='Segoe UI')if t.font=='SegoeUI'else t for t in clean]
        dropped+=count
    if dropped:
        page.regions.append(dict(type='overprinted-spaces',count=dropped))
