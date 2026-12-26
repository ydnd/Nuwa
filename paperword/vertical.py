"""Selective second pass for upright letters printed in vertical columns."""
import re
import cv2
import numpy as np


def glyphs(column):
    """Split only on whitespace. Preserve adjacent components of a single syllable."""
    gray=column[:,:,0]
    width=gray.shape[1]
    ink=np.where((gray<155).sum(1)>max(1,width*.038))[0]
    groups=[]
    for group in np.split(ink,np.flatnonzero(np.diff(ink)>max(1,width*.028))+1):
        if len(group)<2:
            continue
        top,bottom=int(group[0]),int(group[-1])+1
        if groups and top-groups[-1][1]<width*.14 and bottom-groups[-1][0]<width*.69:
            groups[-1]=(groups[-1][0],bottom)
        else:
            groups.append((top,bottom))
    result=[]
    for y,bottom in groups:
        roi=column[y:bottom]
        x=np.where((roi[:,:,0]<155).sum(0)>1)[0]
        if len(x)<3 or len(roi)<3:continue
        crop=roi[:,x[0]:x[-1]+1]
        result.append(cv2.copyMakeBorder(cv2.resize(crop,(40,40)),5,5,4,4,
                                        cv2.BORDER_CONSTANT,value=(255,255,255)))
    return result


def horizontal(parts,padding):
    return np.concatenate([cv2.copyMakeBorder(p,padding,padding,padding,padding,
                           cv2.BORDER_CONSTANT,value=(255,255,255)) for p in parts],axis=1)


def restore_hangul(parts,hangul,hanja,read):
    """Context can disambiguate isolated Jamo. Only fill gaps between known glyphs."""
    if sum(s>=.72 and bool(re.fullmatch('[一-鿿]',c)) for c,s in hanja)<2:
        return hangul
    out=list(hangul)
    anchors=[i for i,(c,s) in enumerate(hangul) if s>=.7 and re.fullmatch('[가-힣]',c)]
    if len(anchors)<4:return out
    markers=[-1]+[i for i,(c,s) in enumerate(hanja) if s>=.72 and re.fullmatch('[一-鿿]',c)
                  and i not in anchors]+[len(parts)]
    for prev,stop in zip(markers,markers[1:]):
        start=prev+1
        known=[i for i in anchors if start<=i<stop]
        if len(known)<4 or len(known)==stop-start:continue
        # Small punctuation or brackets can sit between scripts. Try the
        # full segment and two shorter endings, requiring exact alignment.
        ends=range(stop,max(known[-1],stop-3),-1)
        outputs=read([horizontal(parts[start:end],pad) for end in ends for pad in (0,7,13)])
        for pos,end in enumerate(ends):
            candidates=[t for t,s in outputs[3*pos:3*pos+3] if s>=.69 and len(t)==end-start
                        and all(t[i-start]==hangul[i][0] for i in known)]
            if len(candidates)<2:continue
            for j,chars in enumerate(zip(*candidates)):
                i=j+start
                if i in known or re.fullmatch('[가-힣ㄱ-ㅣ]',out[i][0]):continue
                for c in chars:
                    if chars.count(c)>=2 and re.fullmatch('[가-힣ㄱ-ㅣ]',c):
                        out[i]=(c,.73)
                        break
            break
    return out


def japanese_votes(base,rows):
    """Use matching horizontal readings to verify old forms, never shift text."""
    from difflib import SequenceMatcher
    text,conf=base
    votes=[[] for _ in text]
    for candidate,score in rows:
        if score<.72 or len(candidate)<.75*len(text):continue
        for op,a,b,c,d in SequenceMatcher(None,text,candidate,autojunk=False).get_opcodes():
            if op!='replace' or b-a!=d-c or b-a>2:continue
            for j,ch in enumerate(candidate[c:d]):
                if re.fullmatch('[一-鿿ぁ-ゖァ-ヺ]',ch):votes[a+j].append(ch)
    result=list(text)
    for i,chars in enumerate(votes):
        if (len(chars)>=2 and len(set(chars))==1 and re.fullmatch('[一-鿿ぁ-ゖァ-ヺ]',text[i])
            and (conf<.91 or len(chars)>=3)):
            result[i]=chars[0]
    return ''.join(result),conf


def mixed_column(hangul,hanja):
    glyph=[]
    matched=0
    for (k,ks),(h,hs) in zip(hangul,hanja,strict=True):
        if hs>=.72 and re.fullmatch('[一-鿿]',h) and (not re.fullmatch('[가-힣]',k) or hs>ks+.15):
            glyph.append((h,hs))
            matched+=1
        elif ks>=.45 and re.fullmatch('[가-힣ㄱ-ㅣ]',k):
            glyph.append((k,ks))
    if matched<2 or len(glyph)<len(hangul)*(.59 if matched>=6 else .69):
        return None
    return ''.join(c for c,_ in glyph),min(sum(s for _,s in glyph)/len(glyph),
                                          .8 if len(glyph)<len(hangul)*.9 else 1.)


def short_upright(ocr,img,rows):
    """Verify stacked Hangul by reading segmented glyphs in their upright orientation.

    A sideways paragraph can have the same tall detection boxes. Require several
    independent short strips to decode as complete Korean words before skipping
    rotation, and never replace a confident reading with a weaker one.
    """
    if not 6<=len(rows)<=120:return None
    jobs=[]
    for i,(pts,text,conf) in enumerate(rows):
        x,y,w,h=cv2.boundingRect(np.int32(pts))
        if w<10 or x<0 or y<0 or not 1.5*w<h<8*w:continue
        parts=glyphs(img[y:y+h,x:x+w])
        if not 2<=len(parts)<=10 or not .5*w<=h/len(parts)<=1.22*w:continue
        jobs.append((i,parts))
    if len(jobs)<5:return None
    reads=ocr.read_cells([horizontal(parts,pad) for _,parts in jobs for pad in (0,4,9)])
    result=list(rows)
    anchors=changed=0
    for j,(i,parts) in enumerate(jobs):
        pts,text,conf=rows[i]
        candidates=[(s.strip(),float(c)) for s,c in reads[j*3:j*3+3]
                    if len(s.strip())==len(parts) and re.fullmatch('[가-힣ㄱ-ㅣ]+',s.strip())]
        if not candidates:continue
        def support(s):return sum(1 for t,c in candidates if t==s and c>=.55)
        value,score=max(candidates,key=lambda a:(support(a[0]),a[1]))
        if support(value)<2 or score<.74:continue
        if len(parts)>=3 and score>=.78:anchors+=1
        if value!=text and (score>conf+.015 or len(text.strip())<len(parts) and score>=.8):
            result[i]=[pts,value,score]
            changed+=1
    if anchors<3:return None
    return result,changed


def reread(ocr,img,rows):
    from .inference import private_runtime
    private_runtime()
    from rapidocr_onnxruntime import RapidOCR
    ids=[i for i,(b,t,c) in enumerate(rows) if len(t)>=4 and
         np.ptp(np.asarray(b)[:,1])>5*np.ptp(np.asarray(b)[:,0]) and
         min(np.ptp(np.asarray(b),axis=0))>=9]
    if not ids or len(ids)>110:
        return rows,0
    # Reuse the original PDF raster instead of the detector's scaled page.
    strips=RapidOCR.get_crop_img_list(ocr.model,img,np.float32([rows[i][0] for i in ids]))
    result=list(rows)
    changed=0
    if ocr.language=='ja':
        def strength(pair):
            t,c=pair
            return (c-.42)*max(1,len(t.strip()))**.69
        binary=[cv2.cvtColor(cv2.threshold(a[:,:,0],175,255,cv2.THRESH_BINARY)[1],
                             cv2.COLOR_GRAY2BGR) for a in strips]
        votes=ocr.read_cells(strips+binary)
        probes={}
        views=[]
        best=[]
        for j,i in enumerate(ids):
            _,text,score=rows[i]
            new,s=max((votes[j],votes[j+len(ids)]),key=strength)
            if not (s>=.75 and len(new)>=.92*len(text) and strength((new,s))>strength((text,score))):
                new,s=text,score
            best.append((new,s))
            if len(new)<10 or s>.97:continue
            parts=glyphs(np.rot90(strips[j],-1))
            if .75*len(new)<=len(parts)<=min(80,1.45*len(new)):
                probes[j]=len(views)
                views.extend(horizontal(parts,pad) for pad in (0,6,11))
        checks=ocr.read_cells(views) if views else []
        for j,i in enumerate(ids):
            box,text,score=rows[i]
            new,s=best[j]
            if j in probes:
                offset=probes[j]
                new,s=japanese_votes((new,s),checks[offset:offset+3])
            if new!=text:
                result[i]=[box,new,s]
                changed+=1
    else:
        if ocr.profiles:
            ja=ocr.profiles.reader('ja')
        else:
            from .languages import profile
            from .hybrid import load_fast
            try:ja=load_fast(profile('ja'))
            except FileNotFoundError:return rows,0
        if ja is None:return rows,0
        # Older Korean printing can contain Hanja missing from the Hangul recognizer.
        for i,a in zip(ids,strips):
            box,text,score=rows[i]
            parts=glyphs(np.rot90(a,-1))
            if not 6<=len(parts)<=80:continue
            hanja=ja(parts)[0]
            hangul=restore_hangul(parts,ocr.read_cells(parts),hanja,ocr.read_cells)
            other=mixed_column(hangul,hanja)
            if other and len(other[0])>=len(''.join(text.split())) and other[1]>=.72:
                result[i]=[box,*other]
                changed+=1
    return result,changed
