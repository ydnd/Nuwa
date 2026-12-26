"""Local, bounded inference for isolated printed mathematics. No network or Office dependency."""
from pathlib import Path
from functools import lru_cache
from hashlib import sha256
import sys,json,re
import cv2
import numpy as np
from .math15 import node,symbol
from .model import Line,Box,Token
from lxml import etree as ET

HASHES={
    'decoder.onnx':'bd695497bf1b22279b7626f5916c79226e1e244c84355f8da7edfd2d921d0072',
    'encoder.onnx':'01bf5dc25539ca0cd5b1bd29296ea495977a6ba5f629dc4178277809d26e5e7d',
    'image_resizer.onnx':'e0b075c39700f64d50400f39c8fc186bbb3b5d84d31864008313f376603aca9d',
    'tokenizer.json':'1dc27b18d6a518d0d5ff3f4bb7bd98521fe80ad39e5b2a246d4109f1bb9d5019'}
def directory():
    if getattr(sys,'frozen',False):return Path(sys.executable).resolve().parent.parent/'FormulaModels'
    root=Path(__file__).resolve().parent.parent
    if root.suffix=='.zip':root=root.parent.parent
    return root/'.lab'/'formula16'

def tensor(gray):
    if not gray.size or int(gray.max())-int(gray.min())<8:raise ValueError('empty crop')
    gray=cv2.normalize(gray,None,0,255,cv2.NORM_MINMAX)
    x,y,w,h=cv2.boundingRect(np.uint8(gray<128))
    if w<6 or h<4:raise ValueError('empty crop')
    gray=gray[y:y+h,x:x+w]
    scale=min(1.,672/w,192/h)
    if scale<1:
        gray=cv2.resize(gray,(max(1,int(w*scale)),max(1,int(h*scale))),interpolation=cv2.INTER_AREA)
    h,w=gray.shape
    a=np.full(((h+31)//32*32,(w+31)//32*32),255,np.float32)
    a[:h,:w]=gray
    return ((a/255-.7931)/.1738)[None,None]

class Model:
    def __init__(self,root):
        from .inference import private_runtime
        ort=private_runtime()
        for k,h in HASHES.items():
            if sha256((root/k).read_bytes()).hexdigest()!=h:raise ValueError('模型校验失败')
        opt=ort.SessionOptions()
        opt.intra_op_num_threads=2
        opt.inter_op_num_threads=1
        opt.log_severity_level=3
        def fn(k):
            s=ort.InferenceSession(str(root/(k+'.onnx')),sess_options=opt,providers=['CPUExecutionProvider'])
            names=[i.name for i in s.get_inputs()]
            return lambda *args:s.run(None,dict(zip(names,args)))[0]
        self.resize,self.encode,self.decode=map(fn,['image_resizer','encoder','decoder'])
        self.vocab={v:k for k,v in json.loads((root/'tokenizer.json').read_text(encoding='utf8'))['model']['vocab'].items()}

    def read(self,gray):
        src=tensor(gray)
        a=src
        for _ in range(5):
            width=min(672,32*(int(self.resize(a).argmax())+1))
            if a.shape[-1]==width:break
            height=min(192,max(10,int(width*src.shape[-2]/src.shape[-1])))
            img=np.clip((src[0,0]*.1738+.7931)*255,0,255).astype(np.uint8)
            a=tensor(cv2.resize(img,(width,height),interpolation=cv2.INTER_CUBIC))
        state=self.encode(a)
        seq=[1]
        prob=[]
        for _ in range(96):
            ids=np.asarray([seq],dtype=np.int64)
            scores=self.decode(ids,np.ones(ids.shape,bool),state)[0,-1]
            index=int(scores.argmax())
            prob.append(float(1/np.exp(scores-scores[index]).sum()))
            if index==2:
                val=''.join(self.vocab.get(i,'?') for i in seq[1:]).replace('Ġ',' ').strip()
                return val,round(float(np.mean(prob)),4),round(min(prob),4)
            if index<3:break
            seq.append(index)
            if len(seq)>16 and seq[-5:]==seq[-10:-5]==seq[-15:-10]:break
        raise ValueError('decode limit')
@lru_cache(maxsize=1)
def model():return Model(directory())

# Closed grammar. Any unhandled control word rejects the entire expression.
SYMS=dict(zip('alpha beta gamma delta epsilon theta lambda mu sigma pi phi omega rho tau eta nu xi zeta psi Gamma Delta Theta Omega Sigma Phi Psi'.split(),'αβγδεθλμσπφωρτηνξζψΓΔΘΩΣΦΨ'))
SYMS.update(top='⊤',times='×',cdot='⋅',pm='±',leq='≤',geq='≥',approx='≈',neq='≠',
            infty='∞',in_='∈',partial='∂',nabla='∇',quad=' ',qquad='  ',to='→',ell='ℓ',
            log='log',sin='sin',cos='cos',exp='exp',tan='tan',ln='ln',ldots='…')
SYMS['in']='∈'
SYMS['varepsilon']='ε'
SYMS['simeq']='≃'
SYMS.update({'{':'{','}':'}','cdots':'⋯','mid':'∣','langle':'⟨','rangle':'⟩','sim':'∼',
             'propto':'∝','equiv':'≡','circ':'∘','rightarrow':'→'})
def parse(tex,size):
    if len(tex)>800:raise ValueError('long')
    # The model alternates between TeX's grouped declaration and LaTeX's
    # argument form. Only normalize a complete, single-letter bold group.
    tex=re.sub(r'\{\s*\\bf\s+([A-Za-z])\s*\}',r'\\mathbf{\1}',tex)
    tokens=re.findall(r'\\[A-Za-z]+|\\.|[^\s]',tex)
    stack=[]
    pairs={r'\}':r'\{',')':'(',']':'[',r'\rangle':r'\langle'}
    for tok in tokens:
        if tok in pairs.values():stack.append(tok)
        if tok in pairs and (not stack or stack.pop()!=pairs[tok]):raise ValueError('delimiter')
    if stack:raise ValueError('delimiter')
    idx=0
    def take():
        nonlocal idx
        if idx>=len(tokens):raise ValueError('premature end')
        t=tokens[idx];idx+=1
        return t
    def atom(s,depth):
        if depth>10:raise ValueError('too deep')
        t=take()
        if t=='{':
            items=seq(s,depth+1)
            if take()!='}' or not items:raise ValueError('group')
            return items
        if t in (r'\frac',r'\dfrac',r'\tfrac'):
            return [node('f',node('num',*atom(s,depth+1)),node('den',*atom(s,depth+1)))]
        if t==r'\sqrt':
            if idx<len(tokens) and tokens[idx]=='[':raise ValueError('root degree')
            return [node('rad',node('radPr',node('degHide',val=1)),node('deg'),node('e',*atom(s,depth+1)))]
        if t in (r'\widetilde',r'\tilde'):
            content=atom(s,depth+1)
            if len(content)!=1:raise ValueError('accent scope')
            return [node('acc',node('accPr',node('chr',val='\u0303')),node('e',*content))]
        if t in (r'\mathbf',r'\mathcal',r'\mathbb',r'\boldsymbol'):
            if take()!='{':raise ValueError('alphabet')
            ch=take()
            if t==r'\boldsymbol' and ch.startswith('\\'):
                value=SYMS.get(ch[1:],'')
                if len(value)!=1 or not value.isalpha() or take()!='}':raise ValueError('symbol')
                run=symbol(value,s)
                run.insert(0,node('rPr',node('sty',val='bi')))
                return [run]
            if not re.fullmatch('[a-zA-Z]',ch) or take()!='}':raise ValueError('alphabet')
            if t==r'\boldsymbol':t=r'\mathbf'
            r=symbol(ch,s)
            prop=node('rPr')
            if t!=r'\mathbf':
                prop.append(node('scr',val='script' if t==r'\mathcal' else 'double-struck'))
            prop.append(node('sty',val='b' if t==r'\mathbf' else 'p'))
            r.insert(0,prop)
            return [r]
        if t in (r'\mathrm',r'\operatorname',r'\text'):
            if take()!='{':raise ValueError('literal')
            text=''
            while True:
                c=take()
                if c=='}':break
                if not re.fullmatch('[a-zA-Z0-9]',c):raise ValueError('literal')
                text+=c
            if not 1<=len(text)<=22:raise ValueError('literal')
            return [symbol(text,s,True)]
        if t.startswith('\\') and t[1:] in SYMS:return [symbol(SYMS[t[1:]],s,len(SYMS[t[1:]])>1)]
        if not re.fullmatch('[a-zA-Z0-9=+().,:;|/<>−*-]|\\[|\\]',t):raise ValueError('unsupported')
        return [symbol('−' if t=='-' else t,s)]
    def seq(s,depth,operand=False):
        nonlocal idx
        if depth>10:raise ValueError('too deep')
        items=[]
        parens=0
        while idx<len(tokens) and tokens[idx]!='}':
            if operand and parens==0 and tokens[idx] in (',','.',r'\quad',r'\qquad','=',';',')',']'):break
            if tokens[idx] in ('(','[',r'\{'):parens+=1
            if tokens[idx] in (')',']',r'\}'):parens-=1
            if tokens[idx] in (r'\left',r'\right',r'\,',r'\!',r'\;',r'\:',r'\ '):
                idx+=1;continue
            op=take() if tokens[idx] in (r'\sum',r'\prod') else None
            val=[] if op else atom(s,depth)
            subs={}
            while idx<len(tokens) and tokens[idx] in ('_','^'):
                side=take()
                if side in subs:raise ValueError('duplicate')
                subs[side]=atom(max(6.,s*.78),depth+1)
            if op:
                # Never guess a missing limit. Scope the multiplicand up to
                # an expression boundary, keeping nested parentheses together.
                if set(subs)!={'_','^'}:raise ValueError('missing limit')
                expr=seq(s,depth+1,True)
                if not expr:raise ValueError('missing operand')
                props=node('naryPr',node('chr',val='∑' if op==r'\sum' else '∏'),
                           node('limLoc',val='undOvr'),node('grow',val=1))
                val=[node('nary',props,node('sub',*subs['_']),node('sup',*subs['^']),node('e',*expr))]
            elif subs:
                tag='sSubSup' if len(subs)==2 else 'sSub' if '_' in subs else 'sSup'
                args=[node('e',*val)]+[node(name,*subs[c]) for c,name in [('_','sub'),('^','sup')] if c in subs]
                val=[node(tag,*args)]
            items.extend(val)
            if operand and parens==0 and idx<len(tokens) and tokens[idx] in ('+', '-'):break
        return items
    args=seq(size,0)
    if idx!=len(tokens) or len(args)<3:raise ValueError('expression')
    return ET.tostring(node('oMath',*args))

def agree(crop,size,reader,chapter=False):
    # Independent resampling at several sizes, with exact agreement after structural parsing.
    seen={}
    scales=(.88,1.40,.95,1.24) if crop.shape[1]>6.4*crop.shape[0] else (.95,.76,1.48,1.24)
    if chapter:
        scales=(.88,.76,.95,1.24,1.4,1.6)
        x,y,w,h=cv2.boundingRect(np.uint8(crop<145))
        if not w or not h:return
        body=crop[y:y+h,x:x+w]
    for trial,scale in enumerate(scales):
        try:
            sample=crop
            if chapter:
                # Change the sampling origin too: the same aliased vertical
                # stroke otherwise reads as I instead of 1 at multiple scales.
                pad=(5,6,8)[trial%3]
                sample=cv2.copyMakeBorder(body,pad,pad,pad,pad,cv2.BORDER_CONSTANT,value=255)
            sample=cv2.resize(sample,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
            tex,avg,low=reader.read(sample)
            # In physics scans OCR confuses Latin p with Greek rho even on
            # repeated reads. Do not commit an ambiguous momentum subscript.
            if chapter:
                compact=tex.replace(' ','')
                if low<.52 or re.search(r'\\rho[_^]|\\mathrm\{[Il][a-z]',compact):continue
                if re.search(r'([+-][A-Za-z]_\{[^+-]{4,32}\})\1',compact):continue
            if not (avg>=.94 and low>=.38 and any(s in tex for s in ('=',r'\leq',r'\geq',r'\approx'))):continue
            xml=parse(tex,size)
            if xml in seen:
                return xml,tex,min(avg,seen[xml])
            seen[xml]=avg
        except (ValueError,IndexError,cv2.error):continue

def equals_ink(crop,scale):
    """Two aligned, short, thin strokes, including equations missed by text OCR."""
    _,_,stats,_=cv2.connectedComponentsWithStats(np.uint8(crop<145))
    bars=[(x,y,w) for x,y,w,h,_ in stats[1:] if 3.2*scale<w<12*scale and h<=1.2*scale and w>=4*h]
    return any(abs(x-a)<scale and abs(w-b)<scale and scale<z-y<3.7*scale
               for x,y,w in bars[:70] for a,z,b in bars[:70])

def candidates(page,gray):
    """Identify isolated, indented equalities. Require whitespace above and below."""
    h,w=gray.shape
    sx=w/page.width;sy=h/page.height
    active=(gray<145).sum(axis=1)>=max(3,w*.0016)
    just=np.flatnonzero(active)
    for band in np.split(just,np.flatnonzero(np.diff(just)>sy*3.2)+1):
        if not len(band):continue
        y0,y1=map(int,(band[0],band[-1]))
        if not sy*5<y1-y0<sy*48:continue
        rows=[l for l in page.lines if y0/sy-1<=l.box.y<=y1/sy+1]
        if any(l.box.left<page.width*.15 or l.box.top<y0/sy-6 or l.box.bottom>y1/sy+7 for l in rows):continue
        text=' '.join(l.text for l in rows)
        if len(re.findall(r'[a-zA-Z]{4,}',text))>3:continue
        if re.search(r'\b(?:USD|RMB|TOTAL|Tel|Date|VAT|Price|Email)\b|[￥$£@\u3400-\u9fff]',text,re.I):continue
        pix=np.flatnonzero((gray[y0:y1+1]<145).sum(axis=0)>=2)
        if not len(pix):continue
        # Numbering aligned against the right margin must not enter the formula crop.
        label=''
        right=pix[-1]+1
        gaps=np.flatnonzero(np.diff(pix)>max(18*sx,w*.038))
        if len(gaps) and pix[gaps[-1]+1]>w*.72:
            match=re.search(r'[（(]\s*(\d{1,3})\s*[）)]$',''.join(l.text for l in rows if l.box.right>.72*page.width).strip())
            if not match:continue
            label='('+match.group(1)+')'
            right=pix[gaps[-1]]+1
        if not (.17*w<pix[0]<.45*w and .55*w<right<.84*w and abs((pix[0]+right)/2-w/2)<w*.088):continue
        if any(l.box.right>right/sx+6 for l in rows) and not label:continue
        if not re.search('[=≈≤≥]',text) and not equals_ink(gray[y0:y1+1,pix[0]:right],sx):continue
        box=Box(pix[0]/sx,y0/sy,right/sx,(y1+1)/sy)
        if any(box.overlap(pic.box)>.48 and pic.kind!='detail' for pic in page.pictures):continue
        if any(pic.kind=='detail' and box.overlap(pic.box)>.3 and pic.box.overlap(box)<=.6 for pic in page.pictures):continue
        yield rows,box,label,gray[max(0,y0-4):y1+5,max(0,pix[0]-4):right+4]

def column_review(page,gray):
    """Leave multi-line systems in place if normal OCR joined the opposite column."""
    w=page.width
    tokens=[t for l in page.lines for t in l.tokens]
    if sum(t.box.left<w*.5<t.box.right for t in tokens)>3:return
    if min(sum(t.box.w>w*.24 and (t.box.x<w*.5)==side for t in tokens) for side in (True,False))<7:return
    sx=gray.shape[1]/w
    for lab in tokens:
        if not re.fullmatch(r'\(\d{1,3}\)',lab.text) or abs(lab.box.x-w*.47)>w*.028:continue
        local=[t for t in tokens if t.box.right<lab.box.left and abs(t.box.y-lab.box.y)<36]
        sub=[t for t in local if '=' in t.text and len(t.text)<60]
        if not sub:continue
        b=Box(max(0,min(t.box.left for t in local)-2),max(0,lab.box.y-30),lab.box.right,min(page.height,lab.box.y+30))
        if equals_ink(gray[int(b.top*sx):int(b.bottom*sx),int(b.left*sx):int(b.right*sx)],sx):
            page.review.append(dict(reason='formula-column',bbox=list(b),text='双栏公式 '+lab.text+'，请对照原件。'))
    if (len(page.lines)>=32 and not any(t.box.left<w*.5<t.box.right for t in tokens)
            and any(r['reason']=='formula-column' for r in page.review)):
        return True

def keep_column_systems(page,img,gray):
    """Crop only self-contained, numbered formula blocks between two wide gutters."""
    from .extract import encode
    from .geometry import as_lines
    from .model import Picture
    h,w=gray.shape
    sx,sy=w/page.width,h/page.height
    left=gray[:,:w//2]
    ys=np.flatnonzero((left<145).sum(axis=1)>2)
    remaining=[t for l in page.lines for t in l.tokens]
    for band in np.split(ys,np.flatnonzero(np.diff(ys)>sy*6.5)+1):
        if not len(band) or not 22*sy<band[-1]-band[0]<85*sy:continue
        a,b=max(0,int(band[0])-4),min(h,int(band[-1])+5)
        xx=np.flatnonzero((left[a:b]<145).sum(axis=0)>=2)
        if not len(xx) or xx[0]<.095*w or xx[-1]>=w*.497:continue
        x=max(0,int(xx[0])-4)
        box=Box(x/sx,a/sy,page.width/2,b/sy)
        local=[t for t in remaining if box.contains(t.box.x,t.box.y)]
        if any(t.box.overlap(box)<.78 or len(t.text)>42 for t in local):continue
        if any(t not in local and t.box.overlap(box)>.1 for t in remaining):continue
        if any(pic.box.overlap(box)>.05 for pic in page.pictures):continue
        marker=next((r for r in page.review if r['reason']=='formula-column' and
                     abs(Box(*r['bbox']).y-box.y)<6),None)
        if marker is None or not equals_ink(left[a:b,x:],sx):continue
        page.pictures.append(Picture(box,encode(img[a:b,x:w//2]),'math-block'))
        page.regions.append(dict(type='scan-equation-image',bbox=list(box)))
        marker.update(text=marker['text']+' 已保留原图，公式不可编辑。',bbox=list(box))
        remaining=[t for t in remaining if t not in local]
    page.lines=as_lines(remaining)
    page.regions.append(dict(type='reading-columns',first=0,end=len(page.lines),
                             cuts=[page.width/2],columns=2,scan=True))

def protect_math(page,img,box,rows,label,chapter=False):
    """Keep verified, isolated numbered mathematics legible when transcription fails."""
    from .extract import encode
    from .model import Picture
    if not (label or chapter) or not rows or any(len(l.text)>85 for l in rows):return False
    h,w=img.shape[:2]
    right=max(box.right,max(l.box.right for l in rows))
    b=Box(max(0,box.left-2),max(0,box.top-1.5),min(page.width,right+2),min(page.height,box.bottom+1.5))
    if any(l not in rows and l.box.overlap(b)>.05 for l in page.lines):return False
    x0,y0,x1,y1=[round(v*s) for v,s in zip(b,[w/page.width,h/page.height]*2)]
    data=img[y0:y1,x0:x1]
    if not data.size or not equals_ink(data[:,:,1],w/page.width):return False
    page.pictures=[p for p in page.pictures if not (p.kind=='detail' and p.box.overlap(b)>.55)]
    page.pictures.append(Picture(b,encode(data),'math-block'))
    page.lines=[l for l in page.lines if l not in rows]
    page.regions.append(dict(type='scan-equation-image',bbox=list(b),label=label))
    return True

def beside_art(page,gray):
    """Resolve the left text block before testing horizontal whitespace.
    Keep the right-hand caption and all its words separate from equation OCR.
    """
    from .geometry import as_lines
    from dataclasses import replace
    sx=gray.shape[1]/page.width
    for art in page.pictures:
        b=art.box
        if not (b.left>.54*page.width and b.w>.14*page.width and b.h>.10*page.height):continue
        nearby=[t for l in page.lines for t in l.tokens if b.top-10<t.box.y<b.bottom+page.height*.13]
        nums=[t for t in nearby if b.left-26<t.box.right<b.left and re.fullmatch(r'\(\d{1,3}\)',t.text)]
        body=[t for t in nearby if t.box.right<b.left and t.box.w>.32*page.width]
        if not nums or len(body)<4:continue
        cut=(b.left+max(t.box.right for t in nums))/2
        width=cut+float(np.median([t.box.left for t in body]))
        if not cut<width<page.width:continue
        sub=gray[:,:round(width*sx)].copy()
        sub[:,int(cut*sx):]=255
        part=replace(page,width=width,lines=as_lines([t for t in nearby if t.box.right<cut]))
        for rows,box,label,crop in candidates(part,sub):
            if not rows or not b.top-4<box.y<b.bottom+.13*page.height:continue
            if not equals_ink(crop,sx):continue
            if any(t.box.left<cut<=t.box.right and box.top<t.box.y<box.bottom for t in nearby):continue
            yield rows,box,label,crop,cut
        return

def margin_label(regions,detected,width,rows):
    """A wide expression may have too little whitespace to split its number."""
    marks=[r.box for r in regions if r.kind=='number' and r.score>.9
           and detected.top<r.box.y<detected.bottom and r.box.left>max(detected.right,.72*width)]
    if len(marks)!=1:return ''
    hit=[l for l in rows if l.box.contains(marks[0].x,marks[0].y,2)]
    if len(hit)!=1:return ''
    match=re.search(r'[（(]\s*(\d{1,3})\s*[）)]\s*$',hit[0].text)
    return '('+match[1]+')' if match else ''

def restore_scan(page,img,regions=()):
    if page.tables or page.rotation or not page.lines:return
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    if column_review(page,gray):
        keep_column_systems(page,img,gray)
        return
    choices=[(*item,None) for item in candidates(page,gray)]
    chapter_boxes=set()
    if sum(len(re.findall('[一-鿿]',l.text)) for l in page.lines)>=80:
        from .hanmath18 import chapter,journal
        for item in chapter(page,gray):
            chapter_boxes.add(item[1])
            if not any(item[1].overlap(v[1])>.3 for v in choices):choices.append((*item,None))
        if not choices:
            journal(page,img,gray)
            return
    for item in beside_art(page,gray):
        if not any(item[1].overlap(v[1])>.3 for v in choices):choices.append(item)
    if not choices:return
    reader=None
    done=set()
    for rows,box,label,crop,cut in choices[:8]:
        if any(id(l) in done for l in rows):continue
        size=max(8.,min(14.,float(np.median([l.size for l in rows])) if rows else 10.))
        got=None
        origin='LaTeX-OCR'
        if regions:
            from .vision import matched_crop,recognize_formula,display
            patch=matched_crop(page,gray,regions,box)
            if patch is not None:
                detected=display(regions,box)
                marker=''
                if not cut and not label:
                    marker=margin_label(regions,detected,page.width,rows)
                    if not marker and any(r.kind=='number' and r.score>.9 and
                            r.box.left>detected.right and detected.top<r.box.y<detected.bottom and
                            (r.box.overlap(box)>.35 or any(r.box.overlap(l.box)>.35 for l in rows))
                            for r in regions):
                        # Leave the row intact for protect_displays rather than
                        # replacing an unreadable number with an empty margin.
                        page.review.append(dict(reason='formula-uncertain',bbox=list(box),
                                                text='未能确认右侧公式编号，请核对原件。'))
                        continue
                try:got=recognize_formula(patch,size)
                except Exception:
                    page.warnings.append('增强公式识别不可用，已切回基础模型。')
                    regions=()
                if got:
                    origin='Pix2Text'
                    # The projection can leave an isolated upper limit above
                    # a product/sum. Only take text inside this very crop.
                    if not cut:
                        rows=list(rows)
                        if marker:
                            label=marker
                            box=box._replace(right=min(box.right,detected.right))
                        for line in page.lines:
                            if (line not in rows and line.box.overlap(detected)>.9 and
                                    re.fullmatch('[A-Za-z0-9=+-]{1,5}',line.text) and
                                    line.text in got[1].replace(' ','')):
                                rows.append(line)
                        box=box.union(detected)
        if not got and reader is None:
            try:reader=model()
            except Exception:
                reader=False
                page.warnings.append('基础扫描公式模型未就绪，未能确认的公式请核对原件。')
        if not got and reader:
            try:got=agree(crop,size,reader,True) if box in chapter_boxes else agree(crop,size,reader)
            except Exception:got=None
        if not got:
            protected=not cut and protect_math(page,img,box,rows,label,box in chapter_boxes)
            page.review.append(dict(reason='formula-uncertain',bbox=list(box),
                                    text='按原图保留，公式不可编辑' if protected else '请核查扫描公式，未自动替换',
                                    original=' '.join(l.text for l in rows)[:250]))
            continue
        xml,tex,confidence=got
        line=Line(box,[Token(box,tex,size)],equation=xml,label=label,label_right=cut)
        if cut:
            from .geometry import as_lines
            owned={id(t) for row in rows for t in row.tokens}
            preserved=[]
            for prior in page.lines:
                if not any(id(t) in owned for t in prior.tokens):
                    preserved.append(prior)
                else:
                    preserved.extend(as_lines([t for t in prior.tokens if id(t) not in owned]))
            # Do not force the caption down by the full equation height.
            for l in preserved[:]:
                if (l.box.left>=cut and box.top-3<l.box.y<box.bottom+3 and
                        not l.equation and len(l.tokens)==1 and l.tokens[0].confidence is not None):
                    page.labels.append(l)
                    preserved.remove(l)
            page.lines=preserved
        done.update(map(id,rows))
        page.lines=[l for l in page.lines if id(l) not in done]+[line]
        page.pictures=[p for p in page.pictures if not (p.kind=='detail' and p.box.overlap(box)>.6)]
        page.regions.append(dict(type='scan-equation',bbox=list(box),label=label,score=confidence,model=origin))
        page.review.append(dict(reason='formula-verify',bbox=list(box),text=tex))
    if any(l.equation for l in page.lines):
        page.lines.sort(key=lambda l:l.box.top)
        page.warnings.append('扫描公式按两次一致的结构还原，请核对变量、符号、分母和上下标。')
