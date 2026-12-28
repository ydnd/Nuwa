"""Measure a printed DOCX against the original, apply bounded corrections and verify them.

The objective is blurred ink overlap. It is used only for choosing between editable
representations. No rendered page is ever put into the output by this module.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import lru_cache
from shutil import copyfile
from statistics import median
from tempfile import TemporaryDirectory
import unicodedata

import cv2
import numpy as np
import pypdfium2 as pdf

from .model import Box, Grid
from .writer import blocks,build,combine_sections,compose_trials


def compact(s):
    return "".join(c for c in unicodedata.normalize("NFKC",s) if c.isalnum())


@lru_cache(maxsize=8192)
def normalized_char(code):
    return compact(chr(code))


def bounded(v,limit):
    return round(float(max(-limit,min(limit,v))),3)


class Glyphs:
    """Find exact text runs, skipping duplicate phrases rather than matching the wrong line."""
    def __init__(self,page):
        self.h=page.get_height()
        self.textpage=page.get_textpage()
        self.idx=[]
        parts=[]
        for i in range(self.textpage.count_chars()):
            code=pdf.raw.FPDFText_GetUnicode(self.textpage,i)
            if 0<code<=0x10ffff:
                norm=normalized_char(code)
                if norm:
                    parts.append(norm)
                    self.idx.extend([i]*len(norm))
        self.text="".join(parts)
        self.can_match=page.get_rotation()==0 and all(abs(n)<.1 for n in page.get_bbox()[:2])

    def find(self,key):
        if not self.can_match or len(key)<3:
            return None
        i=self.text.find(key)
        if i<0 or self.text.find(key,i+1)>=0:
            return None
        indexes=[i,i+(len(key)-1)//2,i+len(key)-1]
        boxes=[]
        for j in indexes:
            x,b,r,t=self.textpage.get_charbox(self.idx[j])
            if r<=x or t<=b:
                return None
            boxes.append(Box(x,self.h-t,r,self.h-b))
        if max(b.y for b in boxes)-min(b.y for b in boxes)>max(3,boxes[0].h*.6):
            return None
        rect=boxes[0].union(boxes[-1])
        if rect.w<=0 or boxes[0].x>=boxes[-1].x:
            return None
        return rect

    def close(self):
        self.textpage.close()


def image(page,angle=0,scale=1.35):
    scale=min(scale,1900/max(page.get_size()))
    bitmap=page.render(scale=scale,rotation=angle,grayscale=True,draw_annots=False)
    try:
        return bitmap.to_numpy().reshape(bitmap.height,bitmap.width).copy()
    finally:
        bitmap.close()


def ink_error(ref,got):
    """0 is identical. Compare foreground only so margins do not artificially boost scores."""
    if got.shape!=ref.shape:
        got=cv2.resize(got,(ref.shape[1],ref.shape[0]),interpolation=cv2.INTER_AREA)
    def ink(a):
        return cv2.GaussianBlur(cv2.subtract(255,a),(9,9),1.65)
    a,b=ink(ref),ink(got)
    return round(float(cv2.sumElems(cv2.absdiff(a,b))[0]/max(1,cv2.sumElems(a)[0]+cv2.sumElems(b)[0])),6)


def line_changes(group,original,printed,fine=None):
    samples=[]
    widths={}
    coarse={}
    for i,line in enumerate(group):
        key=compact(line.text)
        actual=printed.find(key)
        if actual is None:
            continue
        target=original.find(key)
        if not target and len(line.tokens)==1 and line.tokens[0].confidence is not None:
            target=line.box
        if not target or abs(target.y-actual.y)>42 or abs(target.left-actual.left)>24:
            continue
        samples.append((i,target.left-actual.left,target.y-actual.y))
        if len(key)>=5 and actual.w>=48 and .84<target.w/actual.w<1.16:
            ratio=target.w/actual.w
            if abs(1-ratio)>.006:
                widths[i]=1+bounded((ratio-1)*.94,.09)
                if abs(1-ratio)>.025:
                    coarse[i]=widths[i]
    if not samples:
        return {}
    pitch=0.
    if len(samples)>=3:
        first,last=samples[0],samples[-1]
        pitch=bounded((last[2]-first[2])/(last[0]-first[0]),.50)
    y=median(s[2]-s[0]*pitch for s in samples)
    x=median(s[1] for s in samples)
    if fine is not None:
        fine.update(x=bounded(x,5),stretch=widths)
    return dict(x=bounded(x,5) if abs(x)>.35 else 0.,y=bounded(y,12),pitch=pitch,stretch=coarse)


class Proposal(dict):
    """Regular corrections and optional finer alternatives from the same glyph measurements."""
    def __init__(self):
        super().__init__()
        self.fine={}


def rule_delta(ref,got,box,width,height):
    """Subpixel line centroids around the predicted four table edges."""
    def edges(gray):
        h,w=gray.shape
        sx,sy=w/width,h/height
        x0,x1=max(0,round(box.left*sx)),min(w,round(box.right*sx))
        y0,y1=max(0,round(box.top*sy)),min(h,round(box.bottom*sy))
        if x1-x0<30 or y1-y0<14:
            return [None]*4
        def edge(profile,position,scale):
            start=max(0,round((position-9)*scale))
            run=profile[start:round((position+9)*scale)+1]
            if not len(run) or run.max()<42:
                return None
            mid=int(np.argmax(run))
            a=max(0,mid-1)
            weights=np.clip(run[a:mid+2]-18,0,None)
            return float((start+a+.5+np.average(np.arange(len(weights)),weights=weights))/scale)
        ink=cv2.subtract(255,gray)
        x=np.mean(ink[y0:y1],axis=0)
        y=np.mean(ink[:,x0:x1],axis=1)
        return [edge(x,box.left,sx),edge(y,box.top,sy),edge(x,box.right,sx),edge(y,box.bottom,sy)]
    a,b=edges(ref),edges(got)
    return [None if x is None or y is None else x-y for x,y in zip(a,b)]


def propose(page,source,print_page,ref,got,overflow):
    if any(r.get('type') in ('reading-columns','math-block','scaled-poster','editable-math') for r in getattr(page,'regions',[])):
        return Proposal()
    orig,actual=Glyphs(source),Glyphs(print_page)
    plan=Proposal()
    dense=None
    try:
        for index,block in enumerate(blocks(page)):
            if isinstance(block,Grid):
                dense=None
                if overflow:
                    plan[index]={"tight":.98}
                    if block.origin=='vector' and not block.continued:
                        plan.fine[index]={"tight":.98,"position":"guard"}
                    continue
                b=block.box
                dx,dy,_,db=rule_delta(ref,got,b,page.width,page.height)
                adj={"flow":True}
                # A paragraph per line can push the bottom border down when
                # dense descriptions wrap again in Word. Test a narrower
                # variant on the same physical page, subject to both scores.
                if b.h>page.height*.45 and any(len(c.tokens)>65 and c.down==1 for c in block.cells.values()):
                    dense=index
                if dx is not None:
                    adj["x"]=bounded(dx,2)
                if dy is not None:
                    adj["y"]=bounded(dy,6)
                    if db is not None and b.h>40:
                        adj["height"]=1+bounded((db-dy)/b.h,.02)
                if adj:
                    plan[index]=adj
            else:
                if overflow and page.tables:
                    continue
                fine={}
                change=line_changes(block,orig,actual,fine)
                # Keep the fine text proposal when the original table fits.
                # Tighten only with evidence that the next paragraph has
                # been pushed down by at least half a typical line.
                if dense is not None and change:
                    if change["y"]<-max(5.,block[0].size*.5):
                        plan.fine[dense]={"tight":.90}
                    dense=None
                if (fine and page.mode=="text" and not overflow and
                        (abs(change["x"]-fine["x"])>=.025 or change["stretch"]!=fine["stretch"])):
                    plan.fine[index]={**change,**fine}
                if overflow:
                    # Shorten leading only when a physical page has split in Word.
                    if len(block)>1:
                        change["pitch"]=min(-.35,change.get("pitch",0))
                    change["y"]=min(-min(12,block[0].box.top*.018),change.get("y",0))
                    change["stretch"]={j:min(.98,change.get("stretch",{}).get(j,1))
                                       for j,l in enumerate(block) if l.box.w>page.width*.65}
                if change:
                    plan[index]=change
    finally:
        orig.close()
        actual.close()
    return plan


def chromatic_grid(page,angle=0):
    """Bin saturated lines by coarse hue and location, discounting solid fills."""
    bitmap=page.render(scale=min(1.,850/max(page.get_size())),rotation=angle,draw_annots=False)
    try:
        frame=bitmap.to_numpy()
        if frame.ndim<3 or frame.shape[2]<3:return None
        bgr=cv2.resize(frame[:,:,:3],(384,512),interpolation=cv2.INTER_AREA)
    finally:bitmap.close()
    h,s,v=cv2.split(cv2.cvtColor(bgr,cv2.COLOR_BGR2HSV))
    active=((s>65)&(v>58)).astype(np.uint8)
    if active.sum()<180:return None
    hue=((h.astype(np.uint16)+10)//20)%9
    fill=cv2.morphologyEx(active,cv2.MORPH_OPEN,np.ones((5,5),np.uint8))
    weights=active.astype('float32')-.82*fill
    return np.array([cv2.GaussianBlur(cv2.resize(weights*(hue==i),(12,16),
                     interpolation=cv2.INTER_AREA),(3,3),.72) for i in range(9)])


def chromatic_loss(source,target):
    if source is None:return None
    if target is None:return 1.
    return round(1.-float(np.minimum(source,target*1.35).sum())/max(.00001,float(source.sum())),5)


@dataclass
class Quality:
    count: int
    error: float
    chars: Counter
    detail: float | None = None
    colour_loss: float | None = None

    def summary(self):
        return {"pages":self.count,"ink_error":self.error,"ink_144":self.detail,"characters":self.chars.total(),
                "colour_loss":self.colour_loss}


def colour_regression(old,new):
    return (old.colour_loss is not None and
            (new.colour_loss is None or new.colour_loss>old.colour_loss+.03))


def better(base,variant):
    if variant.count>base.count or colour_regression(base,variant):
        return False
    # A spill sheet can contain one extra automatic page number, but no body
    # text may go missing. Digit-only differences are handled by stripping
    # the expected repeated folio during measurement, not ignored here.
    if base.chars!=variant.chars:
        return False
    if base.detail is not None and (variant.detail is None or variant.detail>base.detail):
        return False
    if variant.count<base.count:
        return variant.error<=base.error
    return variant.error+.001<base.error


def evaluate(source,pages,render,make_plan=False,reference=None):
    scores={}
    changes={}
    active=[p for p in pages if not p.absorbed]
    with pdf.PdfDocument(source) as original, pdf.PdfDocument(render.path) as printed:
        if any(pic.kind=='signature-appearance' for p in active for pic in p.pictures):
            from .form_appearance import enable_forms
            enable_forms(original)
        if len(render.spans)!=len(active) or render.spans[-1][-1]!=len(printed):
            raise ValueError("Word 导出页数不一致")
        for page,(start,end) in zip(active,render.spans):
            # Synthetic negative section IDs distinguish the two trials of
            # one physical page. Original input page numbers stay one-based.
            src=original[abs(page.number)-1]
            out=printed[start]
            try:
                key=(abs(page.number),page.rotation)
                cached=reference.get(key) if reference is not None else None
                if cached is None:
                    a=image(src,page.rotation)
                    large=image(src,page.rotation,2.)
                    if reference is not None and reference['remaining']>=a.nbytes+large.nbytes:
                        reference[key]=a,large
                        reference['remaining']-=a.nbytes+large.nbytes
                else:
                    a,large=cached
                b=image(out)
                chars=Counter()
                for j in range(start,end):
                    cur=out if j==start else printed[j]
                    tp=cur.get_textpage()
                    try:
                        text=compact(tp.get_text_bounded())
                        if j>start and page.footer and page.footer.text.isdecimal():
                            extra=str(int(page.footer.text)+j-start)
                            if text.startswith(extra):
                                text=text[len(extra):]
                            elif text.endswith(extra):
                                text=text[:-len(extra)]
                        elif j>start and page.footer:
                            # Only discount the exact repeating folio in the footer band.
                            footer=compact(page.footer.text)
                            if (footer.startswith('第') and footer.endswith('页') and '共' in footer
                                    and page.footer.box.top>page.height*.88
                                    and compact(tp.get_text_bounded(bottom=0,top=page.height-page.footer.box.top+5))==footer):
                                if text.startswith(footer):
                                    text=text[len(footer):]
                                elif text.endswith(footer):
                                    text=text[:-len(footer)]
                        chars.update(text)
                    finally:
                        tp.close()
                        if cur is not out:
                            cur.close()
                detail=ink_error(large,image(out,scale=2.))
                loss=None
                if (page.pictures or page.labels or any(r.get('type') in ('source-panel','native-zones')
                                                       for r in page.regions)):
                    colour_key=('colour',key)
                    if reference is not None and colour_key in reference:
                        src_grid=reference[colour_key]
                    else:
                        src_grid=chromatic_grid(src,page.rotation)
                        if reference is not None and (src_grid is None or reference['remaining']>=src_grid.nbytes):
                            reference[colour_key]=src_grid
                            if src_grid is not None:reference['remaining']-=src_grid.nbytes
                    if src_grid is not None:loss=chromatic_loss(src_grid,chromatic_grid(out))
                scores[page.number]=Quality(end-start,ink_error(a,b),chars,detail,loss)
                if make_plan and page.mode!="image-only" and not any(g.continued for g in page.tables):
                    plan=propose(page,src,out,a,b,end-start>1)
                    if plan:
                        changes[page.number]=plan
            finally:
                src.close()
                out.close()
    return scores,changes


def restore_overflows(pages,spans):
    """Only reconsider joins that demonstrably printed more sheets than the source."""
    active=[p for p in pages if not p.absorbed]
    replacements={}
    expected=[]
    for pg,(start,end) in zip(active,spans):
        if pg.before_join and end-start>len(pg.before_join):
            replacements.update((q.number,q) for q in pg.before_join)
            expected.extend([1]*len(pg.before_join))
        else:
            expected.append(end-start)
    return [replacements.get(pg.number,pg) for pg in pages],expected,list(replacements)


def trial_plans(active,actions):
    order=list(active)
    plans=dict(actions)
    for p in active:
        plan=plans.get(p.number)
        fine=getattr(plan,"fine",None)
        if fine:
            order.append(replace(p,number=-p.number))
            plans[-p.number]={**plan,**fine}
    return order,plans


def rank(score):
    return (score.count,score.detail if score.detail is not None else score.error,score.error)


def select_trials(base,plans,candidates):
    winners={}
    decisions={}
    for trial in plans:
        number=abs(trial)
        score=candidates[trial]
        eligible=better(base[number],score)
        label="fine" if trial<0 else "standard"
        decisions.setdefault(number,{})[label]=dict(**score.summary(),eligible=eligible)
        if eligible and (number not in winners or rank(score)<rank(candidates[winners[number]])):
            winners[number]=trial
    return winners,decisions


def failed_sections(base,scores,selected):
    failed=[]
    for k,b in base.items():
        s=scores[k]
        if k in selected:
            if not better(b,s):
                failed.append(k)
        elif (s.chars!=b.chars or s.count!=b.count or s.error>b.error+.001 or colour_regression(b,s)
              or b.detail is not None and (s.detail is None or s.detail>b.detail+.001)):
            failed.append(k)
    return failed


def style_variants(active,selected):
    """Positive ids try drawn bold, negative ids additionally anchor eligible table text."""
    pages=[]
    plans={}
    for original in active:
        if (original.mode not in ('text','mixed') or original.before_join or original.absorbed
                or any(t.continued for t in original.tables)):
            continue
        p=original
        n=p.number
        plan=selected.get(n,{})
        if len(p.stroke_candidates)>=3:
            p=deepcopy(original)
            for t in p.stroke_candidates:
                t.bold=True
            pages.append(p)
            plans[n]=plan
        if p.try_cell_positions and p.tables:
            table_plan=dict(plan)
            for i,block in enumerate(blocks(p)):
                if isinstance(block,Grid) and block.origin=='vector':
                    table_plan[i]=dict(plan.get(i,{}),position=True)
            if table_plan!=plan:
                pages.append(replace(p,number=-n))
                plans[-n]=table_plan
    return pages,plans


def style_guards(active,chosen,proposed,updated,old_scores,new_scores,accepted,*,ink_checked=False):
    """Require matching editable cell contents, no new visual alerts, and no worse adjacent pages."""
    from docx.oxml.ns import qn
    from .audit import printed_check
    def body_signature(doc):
        # Paragraph boundaries may become line breaks, never move text between cells.
        tags=[qn('w:'+t) for t in ('tc','tr','tbl','gridSpan','vMerge','drawing')]
        out=[]
        for el in doc._element.body.iter(qn('w:t'),*tags):
            if el.tag==qn('w:t'):
                out.append(el.text or '')
            else:
                out.append('\0'+el.tag+el.get(qn('w:val'),'')+'\0')
        return ''.join(out)
    if body_signature(chosen)!=body_signature(proposed):
        return ['body-or-cell-text']
    failed=failed_sections(old_scores,new_scores,accepted)
    for n,b in old_scores.items():
        a=new_scores[n]
        if n not in failed and (a.detail>b.detail or a.error>b.error):
            failed.append(n)
    if failed:
        return failed
    # The glyph pass has already inspected every accepted sheet of this proof.
    if ink_checked:
        return []
    changed={sheet:pg.number for pg,(begin,end) in zip(active,updated.spans)
             if pg.number in accepted for sheet in range(begin+1,end+1)}
    for item in printed_check(updated.path,only=set(changed))['issues']:
        if item['reason'] in ('blank-glyphs','overlapping-glyphs','isolated-folio'):
            failed.append(changed[item['page']])
    return failed


def calibrate(source,pages,doc,session,proof=None,quick=False):
    """Trial, page-wise selection and final verification, with full rollback on regression."""
    active=[p for p in pages if not p.absorbed]
    with TemporaryDirectory(prefix="paperword-") as folder:
        # Only the section boundaries are verified in the optional fast path.
        # A spill automatically restores the full comparison and rollback path.
        planned=[]
        cursor=0
        for p in active:
            end=cursor+max(1,len(p.before_join))
            planned.append((cursor,end))
            cursor=end
        if (quick and proof is None and cursor==len(pages)
                and getattr(type(session),'pagination',None)
                and session.pagination(doc,folder,planned) is True):
            return doc,dict(renderer="Microsoft Word",build=session.build,
                      spans=planned,renders=0,
                      corrected=0,rollback=False,restored_pages=[],rejected_sections=[],
                      failed_sections=[],proof_lanes=[],fine_selected=0,parallel_error=None,
                      measurements=[],verification="pagination",pagination_only=True)
        original=session.render(doc,folder,"quick" if quick else "initial",len(active))
        if (quick and len(original.spans)==len(active) and len(active)==len(pages)
                and all(end-start==1 for start,end in original.spans)):
            if proof:
                copyfile(original.path,proof)
            return doc,dict(renderer="Microsoft Word",build=original.build,spans=original.spans,
                    renders=1,corrected=0,rollback=False,restored_pages=[],rejected_sections=[],
                    failed_sections=[],proof_lanes=[1],fine_selected=0,parallel_error=None,
                    measurements=[],verification="pagination")
        reference={'remaining':128*1024*1024}
        attempts=1
        lanes=[original.lanes]
        restored=[]
        split,expected,numbers=restore_overflows(pages,original.spans)
        if numbers:
            separate=build(split)
            check=session.render(separate,folder,"resectioned",len(expected))
            attempts+=1
            lanes.append(check.lanes)
            if [end-start for start,end in check.spans]==expected:
                pages[:]=split
                active=[p for p in pages if not p.absorbed]
                original,doc,restored=check,separate,numbers
                for p in active:
                    if p.number in restored:
                        p.warnings.append("合并续表后出现额外分页，已复验并恢复原页表格")
        base,actions=evaluate(source,pages,original,True,reference)
        chosen,render,scores=doc,original,base
        selected={}
        winners={}
        decisions={}
        fallback=False
        rejected=[]
        failed=[]
        if actions:
            order,plans=trial_plans(active,actions)
            trial_doc=build(order,plans)
            trial=session.render(trial_doc,folder,"trial",len(order))
            lanes.append(trial.lanes)
            candidates,_=evaluate(source,order,trial,reference=reference)
            attempts+=1
            winners,decisions=select_trials(base,plans,candidates)
            selected={k:plans[trial_id] for k,trial_id in winners.items()}
            if selected:
                if len(selected)==len(plans) and trial.lanes==1:
                    chosen,render,scores=trial_doc,trial,candidates
                else:
                    if len(order)>len(active):
                        chosen=compose_trials(original.path.with_suffix(".docx"),trial_doc,active,order,winners)
                    else:
                        chosen=combine_sections(doc,trial_doc,active,selected) if hasattr(doc,"part") else None
                    if chosen is None:
                        chosen=build(pages,selected)
                    render=session.render(chosen,folder,"verified",len(active))
                    lanes.append(render.lanes)
                    scores,_=evaluate(source,pages,render,reference=reference)
                    attempts+=1
                failed=failed_sections(base,scores,selected)
                # A trial's last section or a merged run can reflow differently in
                # the full document. Isolate changed sections once, then reprint.
                if (failed and len(failed)<len(selected) and set(failed)<=selected.keys()
                        and hasattr(doc,"part") and not any(t.continued for p in active for t in p.tables
                            if p.number in failed)):
                    rejected=failed
                    for k in rejected:
                        del selected[k],winners[k]
                    chosen=build(pages,selected)
                    render=session.render(chosen,folder,"repaired",len(active))
                    lanes.append(render.lanes)
                    scores,_=evaluate(source,pages,render,reference=reference)
                    attempts+=1
                    failed=failed_sections(base,scores,selected)
                if failed:
                    chosen,render,scores=doc,original,base
                    selected={}
                    winners={}
                    fallback=True
        if render.lanes>1:
            # Neither a rejected trial nor a split initial proof is the
            # authoritative rendering of an unsplit, user-facing document.
            render=session.render(chosen,folder,"verified-base",len(active))
            scores,_=evaluate(source,pages,render,reference=reference)
            attempts+=1
            lanes.append(render.lanes)
        prior=scores
        styles={}
        style_failures=[]
        variants,style_plans=style_variants(active,selected) if not quick else ([],{})
        if variants:
            sample=build(variants,style_plans)
            trial=session.render(sample,folder,'style',len(variants))
            lanes.append(trial.lanes)
            attempts+=1
            tests,_=evaluate(source,variants,trial,reference=reference)
            for k in style_plans:
                n=abs(k)
                eligible=better(scores[n],tests[k])
                label='stroke' if k>0 else 'position'
                decisions.setdefault(n,{})[label]=dict(**tests[k].summary(),eligible=eligible)
                if eligible and (n not in styles or rank(tests[k])<rank(tests[styles[n]])):
                    styles[n]=k
            if styles:
                candidates={p.number:p for p in variants}
                subjects=[replace(candidates[styles[p.number]],number=p.number)
                          if p.number in styles else p for p in pages]
                plans={**selected,**{n:style_plans[k] for n,k in styles.items()}}
                final=build(subjects,plans)
                checked=session.render(final,folder,'style-verified',len(active))
                lanes.append(checked.lanes)
                attempts+=1
                results,_=evaluate(source,pages,checked,reference=reference)
                style_failures=style_guards(active,chosen,final,checked,scores,results,styles)
                if style_failures:
                    styles={}
                else:
                    chosen,render,scores=final,checked,results
        precision=[]
        if (not quick and hasattr(chosen,'part') and any(p.try_cell_positions and
                p.mode in ('text','mixed') for p in active)):
            from .precision import refine
            chosen,render,scores,precision=refine(source,active,chosen,render,scores,session,
                                                  folder,reference,lanes,decisions)
            attempts=len(lanes)
        if proof:
            copyfile(render.path,proof)
        return chosen,dict(renderer="Microsoft Word",build=original.build,spans=render.spans,
            renders=attempts,corrected=len(set(selected)|set(styles)|set(precision)),rollback=fallback,restored_pages=restored,
            precision_selected=precision,
            style_candidates=len({abs(i) for i in style_plans}),style_selected=sorted(styles),
            style_failures=style_failures,
            rejected_sections=rejected,failed_sections=failed,
            proof_lanes=lanes,fine_selected=sum(i<0 for i in winners.values()),
            parallel_error=getattr(session,"parallel_error",None),
            measurements=[dict(page=k,before=base[k].summary(),after=scores[k].summary(),
                               candidates=decisions.get(k,{}),before_style=prior[k].summary(),
                               style=('position' if styles.get(k,0)<0 else 'stroke' if k in styles else None),
                               winner=("fine" if winners.get(k,0)<0 else "standard" if k in winners else "initial"),
                               adjusted=k in selected or k in styles or k in precision,
                               changes=style_plans[styles[k]] if k in styles else selected.get(k,{})) for k in base])
