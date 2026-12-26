"""One combined proposal per source section and a separate, verified final proof."""
from dataclasses import replace
from shutil import copyfile
from tempfile import TemporaryDirectory
from .calibrate import evaluate,better,style_variants,style_guards,restore_overflows
from .writer import build


def fast_calibrate(source,pages,doc,session,proof):
    with TemporaryDirectory(prefix='pw-fit-') as folder:
        renders=[]
        def render(d,stem):
            r=session.render(d,folder,stem,sum(not p.absorbed for p in pages))
            renders.append(r.lanes)
            return r
        # Keep the initial proof whole. A rollback can use it without a fourth export.
        initial=render(doc,'baseline')
        split,expected,numbers=restore_overflows(pages,initial.spans)
        restored=[]
        if numbers:
            separate=build(split)
            checked=session.render(separate,folder,'separate',len(expected))
            renders.append(checked.lanes)
            if [b-a for a,b in checked.spans]==expected:
                pages[:]=split
                doc,initial,restored=separate,checked,numbers
        active=[p for p in pages if not p.absorbed]
        reference={'remaining':128*1024*1024}
        base,plans=evaluate(source,pages,initial,True,reference)
        # Page-relative frames bypass flow corrections in writer.build.
        # Re-exporting them with a flow proposal would reproduce the same DOCX.
        positioned={p.number for p in active if any(r.get('type')=='vision-frames' for r in p.regions)}
        plans={k:v for k,v in plans.items() if k not in positioned}
        variants,proposals=style_variants([p for p in active if p.number not in positioned],plans)
        # The last variant includes table positioning when available.
        by_id={abs(p.number):p for p in variants}
        chosen_plans={**plans,**{k:proposals[p.number] for k,p in by_id.items()}}
        def assemble(eligible):
            subjects=[replace(by_id[p.number],number=p.number) if p.number in by_id and p.number in eligible
                      else p for p in pages]
            return build(subjects,{k:chosen_plans[k] for k in eligible})
        before=initial
        winner=doc
        scores=base
        tests={}
        accepted=set()
        failures=[]
        if chosen_plans:
            trial_doc=assemble(chosen_plans)
            trial=render(trial_doc,'trial')
            tests,_=evaluate(source,pages,trial,reference=reference)
            accepted={k for k in chosen_plans if better(base[k],tests[k])}
            if accepted:
                if accepted==chosen_plans.keys() and trial.lanes==1:
                    proposed,printed,final=trial_doc,trial,tests
                else:
                    proposed=assemble(accepted)
                    printed=render(proposed,'verified')
                    final,_=evaluate(source,pages,printed,reference=reference)
                failures=style_guards(active,doc,proposed,printed,base,final,accepted)
                if failures:
                    accepted.clear()
                else:
                    winner,before,scores=proposed,printed,final
        if proof:
            copyfile(before.path,proof)
        return winner,dict(renderer=getattr(session,'name','Microsoft Word'),build=initial.build,
            verification='combined',spans=before.spans,proof_lanes=renders,renders=len(renders),
            reused_office=bool(getattr(session,'helper',None)),office_fallback=getattr(session,'fallback',None),
            corrected=len(accepted),rollback=bool(failures),failed_sections=failures,
            restored_pages=restored,fine_selected=0,parallel_error=getattr(session,'parallel_error',None),
            style_candidates=len(by_id),style_selected=sorted(set(by_id)&accepted),
            measurements=[dict(page=k,before=v.summary(),after=scores[k].summary(),
                               adjusted=k in accepted,changes=chosen_plans[k] if k in accepted else {},
                               candidate=tests[k].summary() if k in tests else None)
                          for k,v in base.items()])
