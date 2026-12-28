"""Explainable review priorities. Scores flag observed risks, not OCR accuracy."""
from collections import Counter
from statistics import mean

RISK = {
    'amount': (24, {'amount-edge','amount-mismatch','balance-mismatch','decimal-suspect',
                    'decimal-review','decimal-recovered','price-split','price-suffix-review',
                    'overlap-price','decimal-confirmed'}),
    'table': (21, {'fixed-row-risk','cross-cell-review','cross-cell-split','cell-end-review',
                  'cell-disagreement','numeric-cell-review','cell-recovered','cell-end-recovered'}),
    'missing': (30, {'source-content-review','recognized-content-review','unread-line','heading-review','print-content-review','graphics-review'}),
    'overlap': (21, {'blank-glyphs','overlapping-glyphs'}),
    'overflow': (22, {'isolated-folio'}),
    'formula': (12, {'formula-verify','formula-uncertain'}),
    'seal': (10, {'ink-overlap','stamp-image-only','possible-seal','monochrome-seal-row'}),
    'photo': (16, {'photo-quality','handwriting-review'}),
    'image': (55,set()),
    'ocr': (8, set()),
}
KIND = {reason:k for k,(_,reasons) in RISK.items() for reason in reasons}


def script_reviews(page):
    """Prompt review for mixed-script OCR where confidence alone is misleading."""
    import re
    if page.mode!='scan':return
    languages={r.get('language') for r in page.regions if r.get('type')=='scan'}
    if not languages.intersection(('ru','ko','ja','zh')):return
    existing={tuple(r['bbox']) for r in page.review if r.get('bbox') and
              r.get('reason') in ('mixed-script','link-review')}
    for line in page.lines:
        for t in line.tokens:
            if t.confidence is None or tuple(t.box) in existing:continue
            if re.search(r'(?:https?://|www\.|[a-z0-9-]+\.[a-z]{2,6}/)\S+',t.text,re.I):
                reason='link-review'
            elif ('ru' in languages and re.search(r'[А-Яа-яЁё][A-Za-z]|[A-Za-z][А-Яа-яЁё]',t.text)):
                reason='mixed-script'
            else:continue
            page.review.append(dict(reason=reason,bbox=list(t.box),text=t.text[:120],
                                    confidence=round(t.confidence,3)))
            existing.add(tuple(t.box))


def graphics_review(data):
    """Warn only on the final print of a single physical page, once per source."""
    pages={p['page']:p for p in data['pages']}
    for measurement in data.get('calibration',{}).get('measurements',[]):
        pg=pages.get(measurement.get('page'))
        if not pg or pg.get('continuation') or pg.get('mode')=='image-only':continue
        if any(r.get('reason')=='graphics-review' for r in pg.get('review',())):continue
        failures=[]
        repeated=[]
        graphic=any(r.get('type') in ('source-panel','editable-cluster','graphic','plot-layer','plot-review')
                    for r in pg.get('regions',()))
        for key in ('after','secondary_after'):
            side=measurement.get(key) or {}
            loss=side.get('colour_loss')
            if (side.get('pages')!=1 or type(loss) not in (int,float)
                    or not 0<=loss<=1.00001):continue
            if loss>=.68:failures.append(key)
            if graphic and loss>=.45:repeated.append(key)
        if len(repeated)==2:failures=repeated
        if not failures:continue
        pg.setdefault('review',[]).append(dict(reason='graphics-review',viewers=failures,
                    text='成稿彩色区域与原稿差异较大，请核对图线、图例与标注。'))


def assess(data):
    pages=data['pages']
    rows=[Counter() for p in pages]
    positions={p['page']:i for i,p in enumerate(pages)}
    sections=[]
    severity=[0]*len(pages)
    printed=data.get('audit',{}).get('printed',{})
    calibration=data.get('calibration',{})
    spans=calibration.get('spans') or []
    estimated=[]
    for i,pg in enumerate(pages):
        if not sections or not pg.get('continuation'):
            sections.append([])
        sections[-1].append(i)
        if pg.get('mode')=='image-only':
            rows[i]['image']+=1
        seen=set()
        weak=0
        lines=sum(r.get('lines',0) for r in pg.get('regions',()) if r.get('type') in ('scan','image-ocr'))
        if not printed and any(r.get('estimated_overflow') for r in pg.get('regions',())):
            estimated.append(i)
        for issue in pg.get('review',()):
            reason=issue.get('reason')
            if not reason:continue
            conf=issue.get('confidence',1)
            if conf is None:conf=0
            if reason in ('number','column-review') and not issue.get('suggested') and conf>=.95:
                continue
            kind=KIND.get(reason,'ocr')
            if issue.get('bbox'):
                key=(kind,tuple(round(x,1) for x in issue['bbox']))
                if key in seen:continue
                seen.add(key)
            if reason in ('low-confidence','column-review') and conf<.8:weak+=1
            rows[i][kind]+=max(1,issue.get('count',1)) if reason in ('unread-line','line-recovered') else 1
        # A page with widespread weak recognition merits priority over
        # a long numeric table with the same absolute number of reminders.
        if lines and weak>=2:
            severity[i]+=round(26*min(1,weak/lines))

    audit=data.get('audit',{})
    mapped={}
    # Quick editable conversion already paginates the document, even
    # when a full ink audit was not requested.
    if ((printed or calibration.get('flow')) and len(spans)==len(sections) and spans and spans[0][0]==0 and
        (not printed or spans[-1][1]==printed.get('pages')) and all(a<b and (not j or a==spans[j-1][1])
        for j,(a,b) in enumerate(spans))):
        for ids,(a,b) in zip(sections,spans):
            if b-a!=len(ids):
                rows[ids[0]]['overflow']+=1
            for j in range(a,b):
                mapped[j+1]=ids[j-a] if b-a==len(ids) else ids[0]
    if not mapped:
        for i in estimated:rows[i]['overflow']+=1
    for number in calibration.get('disagreement',()):
        if number in positions:
            rows[positions[number]]['overflow']=max(1,rows[positions[number]]['overflow'])
    general=Counter()
    if printed and not mapped and printed.get('pages')!=len(pages):
        general['overflow']+=1
    def add(issue,index):
        dest=general if index is None else rows[index]
        if index is not None and issue.get('missing_count',0)>=8:
            severity[index]=max(severity[index],min(32,issue['missing_count']//2))
        if issue.get('check_values'):
            dest['amount']+=sum(issue['check_values'].values())
            if not issue.get('missing_count'):return
        dest[KIND.get(issue.get('reason'),'ocr')]+=1
    for issue in audit.get('issues',()):
        ids=issue.get('pages') or []
        sect=issue.get('section',0)
        # Merged tables are audited as a unit. Only the start is a safe jump.
        index=(positions.get(ids[0]) if ids and not audit.get('whole_document')
               else sections[sect-1][0] if 0<sect<=len(sections) else None)
        add(issue,index)
    for issue in printed.get('issues',()):
        add(issue,mapped.get(issue.get('page')))

    def score(counts):
        return max(0,100-sum(RISK[k][0]+min(15,3*(n-1)) for k,n in counts.items()))
    flagged=[]
    scores=[max(0,score(c)-v) for c,v in zip(rows,severity)]
    for i,counts in enumerate(rows):
        if counts:
            flagged.append(dict(index=i,page=pages[i]['page'],score=scores[i],issues=dict(counts)))
    flagged.sort(key=lambda r:(r['score'],r['index']))
    # A severe issue on one page must not disappear inside a long document.
    total=0
    if rows:
        worst=min(scores)
        total=max(0,round(.65*mean(scores)+.35*worst)-(100-score(general)))
    # A relative score alone cannot approve a document with local evidence of loss.
    scope='document' if general else 'pages' if flagged else 'spot'
    return dict(score=total,reviewScope=scope,flagged=flagged,globalIssues=dict(general),
                printed=bool(printed),checkedScans=len(audit.get('recognized_pages',[])),
                noText=len(audit.get('no_text_layer',[])),total=len(rows))
