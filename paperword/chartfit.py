"""Free horizontal space for edits without scaling or moving existing runs."""

def extra(page,line,width):
    b=line.box
    if (line.size>=16 and b.top<page.height*.18
            and any(r.get('type')=='verified-series' for r in page.regions)):
        # Reserve enough room for Writer's substituted bold face in the
        # title. The visual extent of the text is still measured from PDF.
        return max(0,min(page.width-b.left-width-1,b.w*.35))
    compact=any(r.get('route') in ('paired-plots','sloped-lines') for r in page.regions)
    if (line.axis_rotation or line.rtl or not 5<=len(line.text)<=(104 if compact else 52) or
            not any(c.isalpha() for c in line.text) or not 4<=line.size<=24 or
            not any(r['type']=='source-panel' and r.get('route') in ('series','inset','chart-sheet','chart-inset','handout','paired-plots','sloped-lines')
                    for r in page.regions)):return 0
    gap=max(2,line.size*.4)
    edge=page.width-gap
    for obj in page.labels+page.tables:
        if obj is line:continue
        other=obj.box
        if other.left<=b.left or min(b.bottom,other.bottom)-max(b.top,other.top)<.22*line.size:continue
        edge=min(edge,other.left-gap)
    return max(0,min(edge-b.left-width,9*line.size))
