"""Offline PaperWord pilot feedback summary. Accept no filenames, document text or identifiers beyond a response nonce."""
from collections import Counter
from pathlib import Path
import argparse,json,re

DURATIONS=['unknown','zero','1-5','6-15','16-30','31+']
FIELDS={'kind':['tender','contract','finance','paper','office','other'],
        'version':['0.13.0','0.14.0','0.15.0','0.16.0','0.17.0','0.18.0','0.19.0b1','1.0.0','1.0.0b1','v1.0.0 beta','1.0.1b1','v1.0.1 beta','1.1.0b1','v1.1.0 beta'],'outcome':['ready','minor','major','failed'],
        'mode':['unknown','local','independent','efficient','calibrate'],
        'ocr':['unknown','auto','off','always','draft','smart'],'pages':['unknown','1-5','6-20','21-100','101+'],
        'before':DURATIONS,'after':DURATIONS}
ISSUES=['layout','number','missing','cell','edit','slow','install','image','crash']

def unique(pairs):
    result=dict(pairs)
    if len(pairs)!=len(result):
        raise ValueError('duplicate field')
    return result

def parse(raw):
    if len(raw)>2048:
        raise ValueError('size')
    obj=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=unique)
    if not isinstance(obj,dict) or set(obj)!=set(FIELDS)|{'id','issues'}:
        raise ValueError('schema')
    if any(not isinstance(obj[k],str) or obj[k] not in options for k,options in FIELDS.items()):
        raise ValueError('choice')
    if not isinstance(obj['id'],str) or not re.fullmatch('[0-9a-f]{32}',obj['id']):
        raise ValueError('invalid nonce')
    issues=obj['issues']
    if not isinstance(issues,list) or any(i not in ISSUES for i in issues) or len(set(issues))!=len(issues):
        raise ValueError('issues')
    return obj

def summarize(folder):
    seen=set()
    duplicate=rejected=0
    counts={k:Counter() for k in ['kind','outcome','mode','ocr','pages','issues','repair_time','by_kind','by_ocr']}
    for f in sorted(Path(folder).glob('PW-feedback-*.json')):
        try:
            if not f.is_file() or f.is_symlink():
                raise ValueError('not regular')
            with f.open('rb') as stream:
                row=parse(stream.read(2049))
        except (OSError,ValueError,RecursionError):
            rejected+=1
            continue
        if row['id'] in seen:
            duplicate+=1
            continue
        seen.add(row['id'])
        for k in ['kind','outcome','mode','ocr','pages']:
            counts[k][row[k]]+=1
        counts['by_kind'][row['kind']+'/'+row['outcome']]+=1
        counts['by_ocr'][row['ocr']+'/'+row['outcome']]+=1
        counts['issues'].update(row['issues'])
        a,b=(DURATIONS.index(row[k]) for k in ('before','after'))
        time='unknown' if not a or not b or row['outcome']=='failed' else 'shorter' if b<a else 'longer' if b>a else 'same_band'
        counts['repair_time'][time]+=1
    n=len(seen)
    usable=sum(counts['outcome'][k] for k in ['ready','minor'])
    return dict(valid=n,duplicate=duplicate,rejected=rejected,ready_or_minor=usable,
                usable_share=round(usable/n,4) if n else None,**counts)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    opts=parser.parse_args()
    if not opts.folder.is_dir():
        parser.error('Provide a local directory containing only voluntarily returned feedback.')
    print(json.dumps(summarize(opts.folder),ensure_ascii=False,indent=2))
