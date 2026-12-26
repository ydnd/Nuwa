"""Optional verified local ONNX detectors. No network or cloud inference at runtime."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from hashlib import sha256
import json,sys
import cv2
import numpy as np
from .model import Box

LAYOUT='PP-DocLayoutV4_onnx'
MATH='pix2text-mfr-1.5-onnx-cache'
LABELS=('abstract algorithm aside chart content display title caption footer footer_image '
        'footnote number header header_image image inline folio subtitle reference bibliography '
        'seal table text vertical credit').split()
FILES={'tokenizer.json':'4ffbeb2143e6a38324bb6111b7a8109530d38a076a8439aa5777535f0a32758a',
       'inference.onnx':'47e158c877ba082674a00463e01a52aa84917f3ba5a2c77731688c85eb4b6e75',
       'encoder_model.onnx':'080a3f660f08bc9ebcacdd96e34be6b6400f8c7e62d7cd0dd8251badc37f610b',
       'decoder_model_merged.onnx':'bdaca28c930e12a3d1149cac5327047fc3e63f32ea62c3cd88f578b74199662f'}

def root():
    return (Path(sys._MEIPASS) if getattr(sys,'frozen',False) else Path(__file__).resolve().parents[1]/'.lab')/'models'

def load(directory,name):
    from .inference import private_runtime
    ort=private_runtime()
    path=root()/directory/name
    if sha256(path.read_bytes()).hexdigest()!=FILES[name]:raise ValueError('视觉模型校验失败')
    opt=ort.SessionOptions()
    opt.intra_op_num_threads=4 if directory==LAYOUT else 2
    opt.inter_op_num_threads=1
    opt.log_severity_level=3
    return ort.InferenceSession(str(path),sess_options=opt,providers=['CPUExecutionProvider'])

@dataclass(frozen=True)
class Region:
    kind:str
    box:Box
    score:float

@lru_cache(maxsize=1)
def detector():
    return load(LAYOUT,'inference.onnx')

def detect(img,page):
    h,w=img.shape[:2]
    im=cv2.resize(img,(800,800),interpolation=cv2.INTER_CUBIC)
    pixels=im[:,:,::-1].transpose(2,0,1)[None].astype('f')/255
    raw=detector().run(['fetch_name_0'],dict(im_shape=np.array([[800,800]],'f'),image=pixels,
        scale_factor=np.array([[800/h,800/w]],'f')))[0]
    regions=[]
    for k,conf,*coords in raw:
        if conf<.55 or not 0<=k<len(LABELS):continue
        points=np.clip(np.array(coords).reshape(-1,2)/[w,h],0,1)*[page.width,page.height]
        b=Box(*map(float,[*points.min(axis=0),*points.max(axis=0)]))
        if b.w<3 or b.h<2:continue
        kind=LABELS[int(k)]
        if any(r.kind==kind and b.overlap(r.box)>.78 and r.box.overlap(b)>.78 for r in regions):continue
        regions.append(Region(kind,b,round(float(conf),4)))
    return regions

class FormulaReader:
    def __init__(self):
        self.enc=load(MATH,'encoder_model.onnx')
        self.dec=load(MATH,'decoder_model_merged.onnx')
        data=(root()/MATH/'tokenizer.json').read_bytes()
        if sha256(data).hexdigest()!=FILES['tokenizer.json']:
            raise ValueError('公式词表校验失败')
        vocab=json.loads(data)['model']['vocab']
        self.words={v:k for k,v in vocab.items()}

    def read(self,crop):
        from PIL import Image
        im=Image.fromarray(crop).convert('RGB').resize((384,384),Image.Resampling.BICUBIC)
        pix=np.asarray(im,dtype='f').transpose(2,0,1)[None]/127.5-1
        enc=self.enc.run(None,{'pixel_values':pix})[0]
        past={k.name:np.empty((1,8,0,32),'f') for k in self.dec.get_inputs() if k.name.startswith('past_key_values.')}
        ids=[1]
        prob=[]
        for step in range(256 if crop.shape[1]>=540 else 150):
            result=self.dec.run(None,dict(input_ids=np.array([[ids[-1]]],np.int64),
                encoder_hidden_states=enc,use_cache_branch=np.array([step>0]),**past))
            logits=result[0][0,-1]
            k=int(logits.argmax())
            prob.append(1/float(np.exp(logits-logits[k]).sum()))
            if k==2 and step:
                text=''.join(self.words[n] for n in ids[1:] if n not in (0,1,2)).replace('Ġ',' ').strip()
                if not text.isascii():raise ValueError('non ASCII formula')
                return text,round(float(np.mean(prob)),4),round(min(prob),4)
            if (k<3 and step) or (step>18 and ids[-5:]==ids[-10:-5]==ids[-15:-10]):break
            ids.append(k)
            for name,val in zip(past,result[1:],strict=True):
                if step==0 or '.decoder.' in name:past[name]=val
        raise ValueError('formula incomplete')

@lru_cache(maxsize=1)
def math_model():return FormulaReader()

def display(regions,box):
    candidates=[r for r in regions if r.kind=='display' and r.score>=.8
                and r.box.overlap(box)>.49 and box.overlap(r.box)>.5]
    if len(candidates)==1:return candidates[0].box

def matched_crop(page,gray,regions,box):
    # Never read a neighbouring caption or equation number into the expression.
    rect=display(regions,box)
    if rect is None:return
    sx,sy=gray.shape[1]/page.width,gray.shape[0]/page.height
    x,y,w,h=[round(v*s) for v,s in zip(rect,(sx,sy,sx,sy))]
    crop=gray[max(0,y-4):h+5,max(0,x-4):w+5]
    if min(crop.shape)<8 or crop.size>1500000:return
    mask=cv2.threshold(crop,0,255,cv2.THRESH_BINARY_INV+cv2.THRESH_OTSU)[1]
    a,b,dx,dy=cv2.boundingRect(mask)
    if dx<24 or dy<7:return
    return crop[b:b+dy,a:a+dx]

def normalized(tex):
    import re
    # Discard only explicitly sized whitespace and font size modifiers.
    tex=re.sub(r'\\(?:tiny|scriptsize|scriptstyle|displaystyle)\s*~?', ' ',tex)
    tex=re.sub(r'\\(?:bigg?[lr]?|Bigg?[lr]?)(?=\s*[()\[\]])','',tex)
    tex=re.sub(r'\\cfrac\b',lambda _:r'\frac',tex)
    tex=re.sub(r'\\[,!:;]', ' ',tex)
    tex=re.sub(r'\{\s*(\d+)\s*\\mathrm\s*\{\s*([A-Za-z ]+)\}\s*\}',
               lambda m:r'{\mathrm{'+m[1]+' '+m[2]+'}}',tex)
    return tex

def recognize_formula(gray,size,reader=None):
    """Accept only repeated, structurally identical supported OMML."""
    from .scanmath16 import parse
    import re
    reader=reader or math_model()
    seen={}
    for pad in (0,2,5,8,1):
        if pad==1 and (not seen or gray.shape[1]<540):break
        try:
            tex,avg,low=reader.read(cv2.copyMakeBorder(gray,pad,pad,pad,pad,0,value=255))
            if avg<.945 or low<.38 or '=' not in tex:continue
            tex=normalized(tex)
            compact=tex.replace(' ','')
            if re.search(r'\\rho[_^]|\\mathrm\{[Il][a-z]|([+-][A-Za-z]_\{[^+-]{4,32}\})\1',compact):continue
            xml=parse(tex,size)
            if xml in seen:
                return xml,tex,min(avg,seen[xml])
            seen[xml]=avg
        except (ValueError,KeyError,IndexError):continue
