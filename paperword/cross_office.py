"""Test the same DOCX in both renderers and require non-regression on both sides."""
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from shutil import copyfile
import subprocess

from .calibrate import (evaluate, better, colour_regression, style_guards,
                        style_variants, restore_overflows)
from .writer import build


class CrossOffice:
    """Two user-independent sessions. Fallback only applies at startup."""
    name='Word + LibreOffice'

    def __init__(self):
        self.stack=ExitStack()
        self.sessions=[]

    def __enter__(self):
        from .word import WordSession
        from .office import LibreOffice
        try:
            for create in (lambda:WordSession(max_workers=1),LibreOffice):
                try:
                    self.sessions.append(self.stack.enter_context(create()))
                except (ImportError,OSError,ValueError,RuntimeError,subprocess.SubprocessError):
                    continue
            if not self.sessions:
                raise RuntimeError('无法启动 Word 或 LibreOffice，请选择本地转换。')
            return self
        except BaseException:
            self.stack.close()
            raise

    def __exit__(self,*args):
        self.stack.close()
        self.sessions.clear()


def consistent(old,trial):
    """Unchanged is allowed in one viewer. New pages, glyph loss or worse ink are not."""
    return (trial.chars==old.chars and trial.count<=old.count and trial.error<=old.error
            and (old.detail is None or trial.detail is not None and trial.detail<=old.detail)
            and not colour_regression(old,trial))


def preference(old,trial):
    """Deterministic, renderer-order-independent ranking; None means keep the source."""
    if len(trial)!=2 or len(old)!=2:return None
    pairs=list(zip(old,trial))
    if not all(consistent(a,z) for a,z in pairs):return None
    if not any(better(a,z) for a,z in pairs):return None
    return (sum(q.count for q in trial),max(q.error for q in trial),sum(q.error for q in trial),
            sum(q.detail or 0 for q in trial))


def suggestions(active,plans):
    possible=[p for p in active if not any(x.get('type')=='vision-frames' for x in p.regions)]
    variants,updates=style_variants(possible,plans)
    alternates={abs(p.number):p for p in variants}
    result={}
    for page in possible:
        i=page.number
        if i in alternates:
            alt=alternates[i]
            result[i]=(replace(alt,number=i),updates[alt.number])
        elif i in plans:result[i]=(page,plans[i])
    return result


def calibrate_pair(source,pages,doc,sessions,folder,proof,*,editable=False):
    """Compare full prints. Do not assume a section remains stable after recombination."""
    if len(sessions)!=2:raise ValueError('需要两种排版软件')
    base_dir=Path(folder)
    work=[base_dir/'word',base_dir/'writer']
    for p in work:p.mkdir(exist_ok=True)
    cache={'remaining':128*1024*1024}
    rendered=0
    original=doc
    active=[p for p in pages if not p.absorbed]

    def prints(document,tag,sections):
        nonlocal rendered
        rendered+=2
        return [app.render(document,root,tag,sections) for app,root in zip(sessions,work)]

    initial=prints(doc,'cross-source',len(active))
    restored=[]
    # Only undo a merge if a whole-document reprint confirms it helps
    # one viewer and does not change the expected layout of the other.
    if not editable and any(pg.before_join for pg in active):
        union=[(0,max(a[1]-a[0],z[1]-z[0])) for a,z in zip(initial[0].spans,initial[1].spans)]
        split,_,numbers=restore_overflows(pages,union)
        if numbers:
            trial=build(split)
            tested=prints(trial,'unmerged',sum(not p.absorbed for p in split))
            wanted=set(numbers)
            if all([b-a for a,b in test.spans]==[v for pg,(x,y) in zip(active,start.spans)
                    for v in ([1]*len(pg.before_join) if pg.number in wanted else [y-x])]
                   for start,test in zip(initial,tested)):
                pages[:]=split
                restored=numbers
                active=[p for p in pages if not p.absorbed]
                original=trial
                initial=tested

    references=[evaluate(source,pages,pr,not editable,cache) for pr in initial]
    base=[v[0] for v in references]
    base_proofs=initial
    winner=original
    best=base
    proposed=[]
    chosen={}
    failures=[]
    valid=set()
    trials=[]
    if editable:
        from .natural import fit_overflow
        for v in range(2):
            if not any(z-a>1 for a,z in initial[v].spans):continue
            fitted,_,n=fit_overflow(doc,pages,sessions[v],work[v],initial[v])
            rendered+=n-1
            if fitted is doc:continue
            test=prints(fitted,'flow-candidate',len(active))
            scores=[evaluate(source,pages,p,False,cache)[0] for p in test]
            numbers={p.number for p in active if any(
                scores[j][p.number].count<base[j][p.number].count for j in range(2))}
            if numbers and all(preference([v0[t] for v0 in base],[v1[t] for v1 in scores]) is not None
                               for t in numbers):
                winner,base_proofs,best,valid=fitted,test,scores,numbers
            break
    else:
        def assemble(decisions):
            return build([decisions[p.number][0] if p.number in decisions else p for p in pages],
                         {n:choice[1] for n,choice in decisions.items()})
        for _,changes in references:
            choices=suggestions(active,changes)
            if not choices:continue
            candidate=assemble(choices)
            if any(candidate._element.xml==prev[0]._element.xml for prev in trials):continue
            proofset=prints(candidate,'proposal'+str(len(trials)),len(active))
            scores=[evaluate(source,pages,p,False,cache)[0] for p in proofset]
            trials.append((candidate,proofset,scores))
            proposed.append(choices)
        for p in active:
            i=p.number
            ranks=[]
            for idx,(_,_,scores) in enumerate(trials):
                if i not in proposed[idx]:continue
                rank=preference([v[i] for v in base],[v[i] for v in scores])
                if rank is not None:ranks.append((rank,idx))
            if ranks:chosen[i]=min(ranks)[1]
        if chosen:
            valid=set(chosen)
            same=next((i for i,t in enumerate(proposed) if valid==set(t) and set(chosen.values())=={i}),None)
            if same is not None:winner,base_proofs,best=trials[same]
            else:
                winner=assemble({k:proposed[j][k] for k,j in chosen.items()})
                base_proofs=prints(winner,'joint-final',len(active))
                best=[evaluate(source,pages,p,False,cache)[0] for p in base_proofs]

    rejected=[]
    for attempt in range(2):
        if not valid:break
        # Preserve the ordinary textual, cell, adjacent-section and glyph checks.
        # On either side a strictly improved section must pass the normal better()
        # check. A neutral one is audited as an unchanged section as well.
        from .audit import printed_check
        for v in range(2):
            gains={i for i in valid if better(base[v][i],best[v][i])}
            failures.extend(style_guards(active,original,winner,base_proofs[v],base[v],best[v],gains))
            if gains!=valid:
                touched={j+1:p.number for p,(a,z) in zip(active,base_proofs[v].spans) if p.number in valid-gains
                         for j in range(a,z)}
                for issue in printed_check(base_proofs[v].path,only=set(touched))['issues']:
                    if issue['reason'] in ('blank-glyphs','overlapping-glyphs','isolated-folio'):
                        failures.append(touched.get(issue['page'],'neutral-glyph'))
        failures.extend(i for i in valid if preference([s[i] for s in base],[s[i] for s in best]) is None)
        if not failures:break
        if not editable and not attempt and set(failures)<valid:
            # An isolated bad cell must not invalidate unrelated sections.
            # Rebuild once and subject *both* complete proofs to every check again.
            rejected=sorted(set(failures))
            valid.difference_update(rejected)
            failures=[]
            winner=assemble({k:proposed[chosen[k]][k] for k in valid})
            base_proofs=prints(winner,'joint-recheck',len(active))
            best=[evaluate(source,pages,p,False,cache)[0] for p in base_proofs]
            continue
        if failures:
            valid.clear()
            winner,base_proofs,best=original,initial,base
    if proof:copyfile(base_proofs[0].path,proof)
    # Report per-section differences even when both documents have equal totals.
    counts=[[y-x for x,y in pr.spans] for pr in base_proofs]
    mismatch=[p.number for p,a,z in zip(active,*counts) if a!=z]
    return winner,dict(renderer='Word + LibreOffice',verification='cross',build=sessions[0].build,
        builds=[s.build for s in sessions],spans=base_proofs[0].spans,secondary_spans=base_proofs[1].spans,
        renders=rendered,corrected=len(valid),restored_pages=restored,rollback=bool(failures),
        failed_sections=failures,rejected_sections=rejected,disagreement=mismatch,viewer_totals=[sum(c) for c in counts],
        measurements=[dict(page=i,before=base[0][i].summary(),after=best[0][i].summary(),
             secondary_before=base[1][i].summary(),secondary_after=best[1][i].summary(),adjusted=i in valid)
             for i in base[0]])
