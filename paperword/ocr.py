"""Local PP-OCR inference. No network requests and no persistent cache by default."""
import hashlib
import json
from pathlib import Path
import math
import re
from collections import OrderedDict
from copy import copy,deepcopy
from contextvars import ContextVar
from contextlib import contextmanager
import cv2
import numpy as np

from .model import Box, Token
from . import languages


_sessions=ContextVar("ocr_sessions",default=None)


@contextmanager
def batch_models():
    """Reuse only inference sessions across a desktop queue. Never share document state."""
    token=_sessions.set({})
    try:
        yield
    finally:
        _sessions.reset(token)


def session(key,create):
    pool=_sessions.get()
    if pool is None:return create()
    if key not in pool:
        if len(pool)>=5:pool.pop(next(iter(pool)))
        pool[key]=create()
    return pool[key]


def red_mask(bgr):
    b,g,r=cv2.split(bgr)
    return (r>110) & (cv2.subtract(r,g)>48) & (cv2.subtract(r,b)>45)


def deskew(img):
    gray=cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h,w=gray.shape
    length=max(60,min(h,w)//4)
    edges=cv2.Canny(gray,80,190)
    # A large ruled page can have hundreds of thousands of edge pixels.
    # Only skip the expensive unrestricted vote on strong horizontal evidence.
    if min(h,w)>=650:
        rules=cv2.HoughLines(edges,1,np.pi/1800,max(180,int(w*.32)),
                             min_theta=np.deg2rad(83),max_theta=np.deg2rad(97))
        if rules is not None and len(rules)>=5:
            top=rules[:24,0]
            level=np.abs(np.rad2deg(top[:,1])-90)<.22
            if level.mean()>=.85 and np.ptp(top[level,0])>h*.20:
                return img,0
    segs=cv2.HoughLinesP(edges,1,np.pi/1800,90,
                         minLineLength=length,maxLineGap=15)
    if segs is None:
        return img,0
    angles=[math.degrees(math.atan2(y1-y0,x1-x0)) for x0,y0,x1,y1 in segs[:,0] if abs(x1-x0)>length*.9]
    if len(angles)<3:
        return img,0
    angle=float(np.median(angles))
    if not .35 < abs(angle) < 6:
        return img,0
    matrix=cv2.getRotationMatrix2D((w/2,h/2),angle,1)
    return cv2.warpAffine(img,matrix,(w,h),borderValue=(255,255,255)),round(angle,2)


class CheckRotation:
    """Verify only the 180-degree proposals. The built-in classifier can flip upright Hangul."""
    def __init__(self, model):
        self.classify, self.read = model.text_cls, model.text_rec

    def __call__(self, crops):
        chosen, labels, elapsed = self.classify(list(crops))
        flipped = [i for i, (label, score) in enumerate(labels)
                   if label == '180' and score > self.classify.cls_thresh]
        if flipped:
            alternatives = [a[i] for a in (crops, chosen) for i in flipped]
            results, seconds = self.read(alternatives)
            elapsed += seconds
            for j, i in enumerate(flipped):
                a, b = results[j], results[j + len(flipped)]
                if (a[1] - .5)*max(1,len(a[0])) > (b[1] - .5)*max(1,len(b[0])):
                    chosen[i] = crops[i]
                    labels[i] = ['0', a[1]]
        return chosen, labels, elapsed


def vertical_script(language, rows):
    if language not in ('ja', 'ko'):
        return False
    script = r'[ぁ-ヿ]' if language == 'ja' else r'[가-힣]'
    columns = [text for box,text,conf in rows if conf >= (.60 if language=="ko" else .72) and len(text) >= 4
               and np.ptp(np.asarray(box)[:,1]) > 2.7*np.ptp(np.asarray(box)[:,0])]
    return (len(columns) >= 4 and sum(map(len,columns)) > .5*sum(len(t) for _,t,_ in rows)
            and len(re.findall(script,''.join(columns))) >= 8)


class LocalOCR:
    def __init__(self, cache=None, recognizer=None, detector=None,fast_recognizer=None,language="zh"):
        languages.validate(language, recognizer, fast_recognizer)
        self.auto=language=="auto"
        if self.auto:language="zh"
        self.stage=None
        self.profiles=None
        self.language=language
        self.font=languages.FONTS[language]
        self.model=None
        self.route=None
        # Lifetime is a single conversion. Keep OCR rows, never page bitmaps.
        self.recent=OrderedDict()
        self.scans=OrderedDict()
        self.gpu=False
        self.provider='cpu'
        self.gpu_fallback=False
        self.hits=0
        self.calls=0
        self.fast_recognizer=Path(fast_recognizer) if fast_recognizer else None
        if self.fast_recognizer and not self.fast_recognizer.is_file():
            raise FileNotFoundError(self.fast_recognizer)
        self.cache=Path(cache) if cache else None
        self.recognizer=Path(recognizer) if recognizer else languages.profile(language)
        self.detector=Path(detector) if detector else None
        if self.detector:
            if not self.detector.is_file():
                raise FileNotFoundError(self.detector)
            if self.cache:
                self.cache=self.cache/hashlib.sha256(self.detector.read_bytes()).hexdigest()
        if self.recognizer:
            if not self.recognizer.is_file():
                raise FileNotFoundError(self.recognizer)
            if self.cache:
                digest=hashlib.sha256(self.recognizer.read_bytes()).hexdigest()
                self.cache=self.cache/digest

    def ensure_model(self):
        if self.model is None:
            from .inference import private_runtime
            ort=private_runtime()
            from rapidocr_onnxruntime import RapidOCR
            extra={"rec_model_path":str(self.recognizer.resolve())} if self.recognizer else {}
            if self.detector:
                extra["det_model_path"]=str(self.detector.resolve())
            if self.gpu:
                if 'DmlExecutionProvider' in ort.get_available_providers():
                    extra['det_use_dml']=True
                else:self.gpu_fallback=True
            def make():
                return RapidOCR(intra_op_num_threads=3,inter_op_num_threads=1,**extra)
            try:
                model=copy(session(('main',tuple(extra.items())),make))
                if extra.get('det_use_dml'):
                    if 'DmlExecutionProvider' in model.text_det.infer.session.get_providers():
                        self.provider='directml'
                    else:self.gpu_fallback=True
            except Exception:
                if not extra.pop('det_use_dml',False):raise
                self.gpu_fallback=True
                model=make()
            if self.language != "zh":
                model.text_cls = CheckRotation(model)
            if self.fast_recognizer:
                from .hybrid import RoutedRecognition,load_fast
                self.route=RoutedRecognition(load_fast(self.fast_recognizer),model.text_rec)
                model.text_rec=self.route
            if self.auto or self.stage:
                import weakref
                from .script_ocr import Profiles
                self.profiles=Profiles(self,model)
                model.get_crop_img_list=weakref.proxy(self.profiles)
            self.model=model
        return self.model

    def remember(self,key,value):
        if len(value)<=1024:
            self.recent[key]=deepcopy(value)
            while len(self.recent)>80:self.recent.popitem(last=False)
        return value

    def read_cells(self,images):
        if not images:return []
        # Repeated table labels and numeric cells are common across pages.
        # Batch only the missing crops without changing their original order.
        if not self.cache:
            keys=[]
            missing={}
            result={}
            for img in images:
                key=('cell',self.language,img.shape,img.dtype.str,hashlib.blake2b(np.ascontiguousarray(img),digest_size=16).digest())
                keys.append(key)
                if key in self.recent:result[key]=self.recent[key]
                else:missing[key]=img
            self.hits+=len(images)-len(missing)
            if missing:
                model=self.ensure_model()
                results,_=(self.route.accurate if self.route else model.text_rec)(list(missing.values()))
                for k,r in zip(missing,results,strict=True):
                    result[k]=self.remember(k,(r[0],float(r[1])))
            return [result[k] for k in keys]
        if self.cache:
            self.cache.mkdir(parents=True,exist_ok=True)
            key=hashlib.sha256(b"cells-v1-1.4.4")
            for img in images:
                key.update(str(img.shape).encode())
                key.update(img.tobytes())
            file=self.cache/(key.hexdigest()+".json")
            if file.exists():
                return json.loads(file.read_text(encoding="utf8"))
        model=self.ensure_model()
        results,_=(self.route.accurate if self.route else model.text_rec)(images)
        data=[(r[0],float(r[1])) for r in results]
        if self.cache:
            file.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
        return data

    def read(self,img, classify=True):
        choosing=self.auto and self.profiles and self.profiles.active
        if choosing:
            key=('auto',classify,img.shape,img.dtype.str,hashlib.blake2b(
                np.ascontiguousarray(img),digest_size=16).digest())
            if key in self.recent:
                language,rows=self.recent[key]
                self.profiles.select(language)
                self.profiles.active=False
                self.recent.move_to_end(key)
                self.hits+=1
                return deepcopy(rows)
            self.calls+=1
            rows=self.ensure_model()(img,use_cls=classify)[0] or []
            if len(rows)<=500:self.remember(key,(self.language,rows))
            return rows
        if not self.cache:
            key=('page',self.language,classify,img.shape,img.dtype.str,hashlib.blake2b(np.ascontiguousarray(img),digest_size=16).digest())
            if key in self.recent:
                self.hits+=1
                self.recent.move_to_end(key)
                return deepcopy(self.recent[key])
        if self.cache:
            self.cache.mkdir(parents=True,exist_ok=True)
            version = "v4" if self.language == "zh" else self.language+"-rotation1"
            key=hashlib.sha256(f"{version}-1.4.4-{img.shape}-{classify}".encode())
            key.update(img.tobytes())
            file=self.cache/(key.hexdigest()+".json")
            if file.exists():
                return json.loads(file.read_text(encoding="utf8"))
        self.calls+=1
        result,_=self.ensure_model()(img,use_cls=classify)
        rows=result or []
        if self.cache:
            file.write_text(json.dumps(rows,ensure_ascii=False),encoding="utf8")
        return rows if self.cache else self.remember(key,rows)

    def orient(self,img):
        """Use detected writing direction, then test both reading orders without the line classifier."""
        rows=self.read(img)
        vertical=sum(len(text) for box,text,_ in rows
                     if np.ptp(np.array(box)[:,1])>1.4*np.ptp(np.array(box)[:,0]))
        total=sum(len(text) for _,text,_ in rows)
        if (total and vertical<.36*total) or vertical_script(self.language,rows):
            return img,rows,0
        if self.language=='ko':
            from .vertical import short_upright
            try:verified=short_upright(self,img,rows)
            except (RuntimeError,OSError,cv2.error):verified=None
            if verified:
                rows,self.short_columns=verified
                return img,rows,0
        def score(items):
            return sum((s-.55)*len(t) for _,t,s in items)
        # An upright sample and its reverse are enough for most sideways tables.
        # Preserve the full-page comparison for short or ambiguous evidence.
        crops=[]
        for box,_,_ in rows:
            x,y,w,h=cv2.boundingRect(np.int32(box))
            if h>2.5*w and w>=9 and x>=0 and y>=0:
                crops.append(img[y:y+h,x:x+w])
        if len(crops)>=3:
            samples=sorted(crops,key=lambda c:-c.shape[0])[:5]
            turns=[np.ascontiguousarray(np.rot90(c,k)) for k in (-1,1) for c in samples]
            try:
                rec=self.read_cells(turns)
            except (RuntimeError,OSError,cv2.error):
                rec=[]
            if len(rec)==len(turns):
                def strength(batch):
                    return sum((s-.55)*min(24,len(t)) for t,s in batch)
                a,b=strength(rec[:len(samples)]),strength(rec[len(samples):])
                if max(a,b)>5 and abs(a-b)>max(3,.25*max(a,b)):
                    angle=90 if a>b else 270
                    rotated=np.ascontiguousarray(np.rot90(img,-angle//90))
                    candidate=self.read(rotated)
                    if score(candidate)>=max(2,score(rows)*.7):
                        return rotated,candidate,angle
        variants=[]
        for angle in (90,270):
            variant=np.ascontiguousarray(np.rot90(img,-angle//90))
            trial=self.read(variant,False)
            variants.append((score(trial),angle,variant))
        best,angle,img2=max(variants,key=lambda item:item[0])
        if best<max(2,score(rows)*.7):
            return img,rows,0
        return img2,self.read(img2),angle

    def recognize(self,img,region,page,rotate=False):
        before=(self.route.total,self.route.checked) if self.route else (0,0)
        angle=0
        self.short_columns=None
        # A right-angle orientation change commutes with a small deskew.
        # Work on the corrected pixels immediately, avoiding a redundant OCR pass.
        if self.stage:self.stage("detect")
        img,skew=deskew(img)
        if self.auto or self.stage:
            self.ensure_model()
            self.profiles.active=True
            self.profiles.check=None
        try:
            try:
                if rotate:img,rows,angle=self.orient(img)
                else:rows=self.read(img)
            except Exception:
                if self.provider!='directml':raise
                # A driver may accept session creation but reject a particular tensor shape.
                self.gpu=False
                self.gpu_fallback=True
                self.provider='cpu'
                self.model=self.profiles=None
                if self.auto:
                    self.language='zh'
                    self.recognizer=None
                    self.font=languages.FONTS['zh']
                self.ensure_model()
                if self.profiles:self.profiles.active=True
                if rotate:img,rows,angle=self.orient(img)
                else:rows=self.read(img)
        finally:
            if self.profiles:self.profiles.finish()
        check=getattr(self.profiles,'check',None)
        if check and check.missed:
            page.review.append(dict(reason='unread-line',count=check.missed))
        if check and check.recovered:
            page.review.append(dict(reason='line-recovered',count=check.recovered))
        if self.stage:self.stage("layout")
        short=self.short_columns is not None
        vertical=not angle and (short or vertical_script(self.language,rows))
        recovered=self.short_columns or 0
        if vertical and not short:
            from .vertical import reread
            try:rows,recovered=reread(self,img,rows)
            except (RuntimeError,OSError,cv2.error):
                page.warnings.append('竖排复读失败，保留首轮结果。')
        if rotate:
            if angle:
                page.width,page.height=page.height,page.width
                page.rotation=angle
                region=Box(0,0,page.width,page.height)
                page.warnings.append("根据文本方向旋转了扫描页，请核对阅读顺序")
        # Suppress a seal for OCR only. Preserve long red headings and the original graphic separately.
        red=red_mask(img)
        has_red=red.mean()>.0008
        # Large solid coloured backgrounds often contain reversed type.
        # A red-channel knockout would delete complete headings.
        colour=bool(has_red and self.language in ('en','ko','ru') and
                    ((red.mean()>.10 and red.mean(axis=1).max()>.68) or reversed_banner(red,rows)))
        if has_red and not colour and needs_red_pass(img,red,rows):
            mono=cv2.cvtColor(img[:,:,2],cv2.COLOR_GRAY2BGR)
            clean=self.read(mono)
            if clean:
                # Suppressing red ink can erase strokes of an identifier underneath a seal.
                # Use both readings only for spatially aligned alphanumeric identifiers.
                for j,(pts,text,conf) in enumerate(clean):
                    if not re.fullmatch(r"[A-Za-z0-9_-]*\d{4,}[A-Za-z0-9_-]*",text):
                        continue
                    box=Box(*np.min(pts,0),*np.max(pts,0))
                    for original in rows:
                        candidate=original[1]
                        if (candidate!=text and len(text)==len(candidate)
                                and re.fullmatch(r"[A-Za-z0-9_-]+",candidate)
                                and Box(*np.min(original[0],0),*np.max(original[0],0)).overlap(box)>.85
                                and original[2]>.95 and original[2]-conf>.06):
                            clean[j]=original
                            page.review.append(dict(reason="red-channel-disagreement",original=candidate,
                                filtered=text,text=candidate,bbox=list(box.offset(region.left,region.top,
                                region.w/img.shape[1]))))
                            break
                for row in rows:
                    x0,y0,x1,y1=cv2.boundingRect(np.int32(row[0]))
                    if (x1>3*y1 and x1>img.shape[1]*.25
                            and red[max(0,y0):y0+y1,max(0,x0):x0+x1].mean()>.12):
                        heading=Box(x0,y0,x0+x1,y0+y1)
                        # Both channels may already contain the same red title.
                        clean=[item for item in clean if
                               Box(*np.min(item[0],0),*np.max(item[0],0)).overlap(heading)<.65]
                        clean.append(row)
                rows=clean
        sy=region.h/img.shape[0]
        sx=region.w/img.shape[1]
        tokens=[]
        for box,text,conf in rows:
            pts=np.array(box)
            (x0,y0),(x1,y1)=pts.min(0),pts.max(0)
            b=Box(float(region.left+x0*sx),float(region.top+y0*sy),
                  float(region.left+x1*sx),float(region.top+y1*sy))
            if not text.strip() or b.w<=0 or b.h<=0:
                continue
            char_units=sum(.55 if ord(c)<256 or 0x400<=ord(c)<=0x52f else 1 for c in text)
            size=max(6,min(52,b.h*.88,b.w/max(1,char_units)))
            color="000000"
            if (has_red and not colour and b.w>region.w*.25 and b.w>3*b.h
                    and red[int(y0):int(y1),int(x0):int(x1)].mean()>.13):
                color="BF2222"
            tokens.append(Token(b,text.strip(),round(size*2)/2,self.font,size>=17,color,float(conf)))
        meta={"language":self.language,"deskew":skew,"red_channel":bool(has_red),"lines":len(tokens),
              "detector_provider":self.provider,"gpu_fallback":self.gpu_fallback}
        if colour:meta.update(color_background=True)
        if check:
            meta.update(rechecked_lines=check.recovered,weak_lines=check.missed)
        if vertical:
            meta.update(vertical_script=self.language,vertical_reread=recovered)
            if short:meta.update(short_vertical=True)
        if self.route:
            meta.update(ocr_lines=self.route.total-before[0],ocr_rechecked=self.route.checked-before[1])
        return img,region,tokens,meta


def reversed_banner(red,rows):
    """White headings on a solid red panel must not be filtered as a stamp."""
    h,w=red.shape
    if red.mean()<.018:return False
    found=0
    for pts,text,_ in rows:
        x,y,a,b=cv2.boundingRect(np.int32(pts))
        if (len(text)<5 or a<.20*w or a<4*b or b<.012*h or
                not (y<.23*h or y>.77*h)):continue
        panel=red[max(0,y-3):y+b+3,max(0,x):x+a]
        if panel.size and panel.mean()>.51 and (panel.mean(0)>.40).mean()>.72:
            if (a>.60*w and len(text)>=15 and (y<.1*h or y>.89*h)
                    and (red[max(0,y-4):y+b+4].mean(1)>.82).sum()>=max(3,b*.18)):
                return True
            found+=1
    return found>=2


def needs_red_pass(img,red,rows):
    """A separate, purely red heading cannot obscure a black identifier."""
    for box,text,conf in rows:
        if not intersects_ink(red,box):continue
        x,y,w,h=cv2.boundingRect(np.int32(box))
        sl=np.s_[max(0,y):y+h,max(0,x):x+w]
        if (w>max(3*h,img.shape[1]*.25) and red[sl].mean()>.12 and
                conf>=.88 and not any(c.isdecimal() for c in text) and
                (img[sl][:,:,2]<110).mean()<.003):
            continue
        return True
    return False


def intersects_ink(mask,points):
    x,y,w,h=cv2.boundingRect(np.int32(points))
    region=mask[max(0,y):y+h,max(0,x):x+w]
    return region.size and region.mean()>.002


def stamp_echoes(img,region,tokens,seals):
    """Recognized stamp pixels can survive red-channel suppression. Require a retained image."""
    if not seals:
        return
    sx,sy=img.shape[1]/region.w,img.shape[0]/region.h
    for t in tokens:
        if t.color!="000000" or not re.fullmatch(r"[一-鿿]+",t.text):
            continue
        if not any(t.box.overlap(p.box)>.8 for p in seals):
            continue
        duplicate=len(t.text)>=4 and any(t.text in other.text and len(other.text)>len(t.text)
            and abs(t.box.y-other.box.y)<region.h*.12 for other in tokens)
        if not duplicate and not (len(t.text)==1 and t.confidence is not None and t.confidence<.75):
            continue
        b=t.box
        crop=img[max(0,int((b.top-region.top)*sy)):int((b.bottom-region.top)*sy),
                 max(0,int((b.left-region.left)*sx)):int((b.right-region.left)*sx)]
        if crop.size:
            red=red_mask(crop)
            if red.mean()>.1 and np.mean((crop[:,:,2]<155)&~red)<.006:
                yield t
