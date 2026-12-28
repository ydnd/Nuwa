"""Reconcile incompatible font bounding boxes on a shared PDF baseline."""
from collections import defaultdict
from dataclasses import replace
from statistics import median
import re

def reconcile(tokens,faces,height):
    rows=defaultdict(list)
    for i,t in enumerate(tokens):
        if t.rotated or t.confidence is not None or t.field_fill or t.inline_math:continue
        c=faces.get((round(t.box.left,2),round(t.box.top,2)))
        if not c or not c.get('matrix') or abs(c['matrix'][1])>.002 or t.box.top>.38*height:continue
        rows[round(c['matrix'][5],1)].append((i,c['fontname'].split('+')[-1]))
    if not rows:return
    fixed=0
    for baseline,items in rows.items():
        mono=[tokens[i]for i,f in items if f.startswith(('NimbusMon','Courier','CMTT','SFTT'))]
        if len(mono)<10 or not any(t.text=='@'for t in mono):continue
        em=median(t.size for t in mono)
        if not 6<=em<=21 or sum(.56<t.box.w/em<.64 for t in mono)<len(mono)*.88:continue
        top=median(t.box.top for t in mono)
        for i,face in items:
            t=tokens[i]
            if abs(t.size-em)>.12*em:continue
            if not face.startswith(('NimbusMon','Courier','CMTT','SFTT')) and not (
                    face.startswith('CMSY') and t.text in ('{','}')):continue
            if len(t.text)!=1:continue
            tokens[i]=replace(t,font='Courier New',box=t.box._replace(top=top,bottom=top+em),
                              measured_advance=round(em*2)*.30)
            fixed+=1
    if not fixed:return
    # Author affiliations are raised only with an adjacent, larger letter
    # run on the lower baseline. Avoid unrelated digits and ordinary body text.
    major=[(y,i)for y,items in rows.items()for i,f in items if tokens[i].text.isalpha()
           and f.startswith(('NimbusRom','Times','CMR'))]
    for y,items in rows.items():
        if len(items)>18:continue
        for i,f in items:
            t=tokens[i]
            if not re.fullmatch(r'[0-9*∗†‡]',t.text) or not f.startswith(('CMR','CMSY','Times')):continue
            matches=[(y-z,tokens[j])for z,j in major if .52<t.size/tokens[j].size<.79
                     and .22<(y-z)/tokens[j].size<.48 and
                     min(abs(t.box.right-tokens[j].box.left),abs(t.box.left-tokens[j].box.right))<.39*t.size]
            if not matches:continue
            up,base=matches[0]
            if any(abs(d-up)>.35 for d,_ in matches):continue
            tokens[i]=replace(t,font='Times New Roman',rise=round(2*up),
                 box=t.box._replace(top=base.box.top,bottom=base.box.bottom))
