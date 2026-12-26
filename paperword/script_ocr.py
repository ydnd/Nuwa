"""Page-local OCR selection. The language probes reuse the detector's crops."""
import re
import weakref
import numpy as np
from . import languages

SCRIPT = {'ja':re.compile('[ぁ-ゖァ-ヺ]'), 'ko':re.compile('[가-힣]'), 'ru':re.compile('[А-Яа-яЁё]')}


def evidence(code, rows):
    n=matched=weight=0
    for text,conf in rows:
        if conf < .52 or not np.isfinite(conf):
            continue
        count=len(SCRIPT[code].findall(text))
        n+=len(text.strip())
        matched+=count
        weight+=count*conf
    if matched<2 or (matched<4 and n>16):
        return 0.
    minimum=.64 if matched>=10 else .79
    if weight < matched*minimum:
        return 0.
    return weight/max(1,n)**.65


def choose(samples,reader,*,latin=False):
    """Probe representative text. Kana, Hangul and Cyrillic trump Latin lookalikes."""
    wide=sorted((s for s in samples if s.shape[1]>=2*s.shape[0]),
                key=lambda s:-s.shape[1]/s.shape[0])
    if not wide:return 'zh'
    # Avoid padding a whole batch to the width of a single banner.
    probes=[wide[i] for i in sorted({0,min(1,len(wide)-1),len(wide)//4,len(wide)//2})]
    scores={'zh':0.}
    english=False
    latin_match=False
    for code in ('ja','ru','ko'):
        rec=reader(code)
        if rec is None:continue
        rows=rec(probes)[0]
        scores[code]=evidence(code,rows)
        if scores[code]>.8:return code
        if code=='ja':
            reliable=''.join(s for s,c in rows if c>=.925)
            han=len(re.findall('[一-鿿]',reliable))
            if han>=15 and not any(SCRIPT['ja'].search(s) for s,c in rows):
                return 'zh'
            candidates=''.join(s for s,c in rows if c>=.66)
            english=(latin and not han and len(re.findall('[A-Za-z]',candidates))>=18 and
                     not SCRIPT['ja'].search(reliable))
        if code=='ru' and english and not scores['ru'] and not scores.get('ja'):
            # Compare an independent Latin reading to guard against Russian
            # transliterations and unsupported scripts.
            eng=reader('en')
            if eng is not None:
                guess=eng(probes)[0]
                letters=''.join(s for s,c in guess if c>=.9)
                if len(re.findall('[A-Za-z]',letters))>=22 and not re.search(r'[一-鿿가-힣]',letters):
                    latin_match=True
    if latin_match:
        # URLs and phone numbers often dominate the widest lines in a
        # translated leaflet. Sample shorter labels before choosing English.
        if len(wide)>=12 and (re.search(r'(?:www|\.[a-z]{2,4}/|https?:|\.gov)',letters,re.I)
                              or sum(c>=.9 for s,c in guess)<len(probes)):
            rest=[wide[i] for i in (len(wide)//3,3*len(wide)//5,3*len(wide)//4,5*len(wide)//6)]
            for code in ('ko','ja','ru'):
                rec=reader(code)
                if rec and evidence(code,rec(rest)[0])>.9:return code
        return 'en'
    if not max(scores.values()) and len(wide)>len(probes) and len(wide)<=16:
        # Short forms may have a wide numeric row and narrow script labels.
        rest=[s for s in wide if all(s is not v for v in probes)][:3]
        for code in ('ja','ru','ko'):
            rec=reader(code)
            if rec and rest:
                scores[code]=evidence(code,rec(rest)[0])
    return max(scores,key=scores.get)


def infer(samples,reader):
    return choose(samples,reader)


class SecondLook:
    """Recheck a bounded set of weak lines without changing numeric strings."""
    def __init__(self,reader,language):
        self.reader,self.language=reader,language
        self.rec_batch_num=getattr(reader,'rec_batch_num',6)
        self.recovered=0
        self.missed=0

    def __call__(self,crops,return_word_box=False):
        rows,seconds=self.reader(crops,return_word_box)
        if return_word_box or not isinstance(crops,list):return rows,seconds
        ids=[i for i,(_,c,*_) in enumerate(rows) if c<.78 and
             4*crops[i].shape[0]<crops[i].shape[1]<50*crops[i].shape[0] and crops[i].shape[0]>=10]
        if not ids:return rows,seconds
        out=list(rows)
        import cv2
        ids=ids[:6]
        strips=[]
        for i in ids:
            im=crops[i]
            gray=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY) if im.ndim==3 else im
            gray=cv2.normalize(gray,None,0,255,cv2.NORM_MINMAX)
            pad=max(2,round(.085*len(gray)))
            img=cv2.copyMakeBorder(gray,pad,pad,2*pad,2*pad,cv2.BORDER_REPLICATE)
            strips.append(cv2.cvtColor(img,cv2.COLOR_GRAY2BGR))
        checks,elapsed=self.reader(strips,False)
        script=SCRIPT.get(self.language) or re.compile('[A-Za-z]' if self.language=='en' else '[一-鿿A-Za-z]')
        for i,(s,c,*_) in zip(ids,checks):
            prev,conf=rows[i][:2]
            if (c>=.91 and c>conf+.14 and len(s)>=max(4,.85*len(prev)) and
                len(script.findall(s))>=3 and not re.search(r'\d',s+prev) and
                (not prev or conf<.5 or len(s)<1.6*len(prev))):
                out[i]=(s,c)
                self.recovered+=1
            elif conf<.5 and len(s.strip())>=4 and c>=.62:
                self.missed+=1
        return out,seconds+elapsed


class Batches:
    """Expose actual completed line counts, retaining RapidOCR's aspect-ratio sorting."""
    def __init__(self,reader,stage):
        self.reader,self.stage=reader,stage

    def __call__(self,crops,return_word_box=False):
        if return_word_box or not isinstance(crops,list) or not crops:
            return self.reader(crops,return_word_box)
        order=np.argsort([a.shape[1]/a.shape[0] for a in crops])
        total=len(crops)
        out=[None]*total
        seconds=0.
        self.stage('lines',0,0,total)
        batch=getattr(self.reader,'rec_batch_num',6)
        step=batch*max(1,(total+batch*14-1)//(batch*14))
        for start in range(0,total,step):
            ids=order[start:start+step]
            rows,t=self.reader([crops[i] for i in ids],False)
            for i,row in zip(ids,rows,strict=True):
                out[i]=row
            seconds+=t
            self.stage('lines',0,start+len(ids),total)
        return out,seconds


class Profiles:
    """One detector and orientation classifier, lazy verified local recognizers."""
    def __init__(self,ocr,model):
        self.ocr=weakref.proxy(ocr)
        self.model=model
        self.crops=model.get_crop_img_list
        self.cls=model.text_cls
        self.readers={ocr.language:model.text_rec}
        self.active=False
        self.base_cache=ocr.cache
        self.check=None

    def reader(self,code):
        if code not in self.readers:
            if code=='en':
                from .figure_text import english_reader
                try:self.readers[code]=english_reader()
                except (OSError,RuntimeError,ValueError):self.readers[code]=None
                return self.readers[code]
            from .hybrid import load_fast
            try:
                path=languages.profile(code)
            except FileNotFoundError:
                self.readers[code]=None
            else:
                from .ocr import session
                self.readers[code]=session(('reader',str(path)),lambda:load_fast(path))
        return self.readers[code]

    def select(self,language):
        from .ocr import CheckRotation
        ocr=self.ocr
        ocr.language=language
        ocr.font="Arial" if language=="en" else languages.FONTS[language]
        ocr.recognizer=None if language=="en" else languages.profile(language)
        if self.base_cache:
            ocr.cache=self.base_cache/('auto-'+language)
        self.model.text_rec=self.reader(language)
        self.model.text_cls=self.cls
        if language!='zh':
            self.model.text_cls=CheckRotation(self.model)

    def __call__(self,image,boxes):
        crops=self.crops(image,boxes)
        if not self.active:
            return crops
        self.active=False
        ocr=self.ocr
        m=self.model
        if ocr.auto:
            if ocr.stage:ocr.stage('language')
            self.select(choose(crops,self.reader,latin=True))
        reader=self.readers[ocr.language]
        if ocr.auto:
            self.check=reader=SecondLook(reader,ocr.language)
        m.text_rec=Batches(reader,ocr.stage) if ocr.stage else reader
        return crops

    def finish(self):
        self.active=False
        self.model.text_rec=self.readers[self.ocr.language]
