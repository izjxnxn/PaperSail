"""Render all input, mono, dual pages and compare the same regions at 144 dpi."""
import json, re, sys, hashlib
from pathlib import Path
import numpy as np
import pymupdf as pdf
from qa_engine_papers import PAPERS

def render(page):
    pix = page.get_pixmap(matrix=pdf.Matrix(2,2),alpha=False,colorspace=pdf.csRGB)
    return np.frombuffer(pix.samples,dtype=np.uint8).reshape(pix.height,pix.width,3)

def diff(a,b):
    return round(float((np.max(np.abs(a.astype(np.int16)-b),axis=-1)>24).mean()*100),4)

def ids(page):
    return {x[4]:x for x in page.get_text('words')
            if re.fullmatch(r"\(\d+\)",x[4]) and (295 < x[2] < 302 or 558 < x[2] < 565)}

def measure(root, mode, name):
    out=root/mode/name
    event=json.loads((out/'events.log').read_bytes().splitlines()[-1])
    assert event['type']=='done' and not event['usage']['failed']
    result={k:event.get(k) for k in ('pages','cjk_chars','missing_glyphs','broken_chars','untranslated_pages',
                                     'seconds','preserved_reference_pages','glossary_error')}
    result.update(requests=event["usage"]["calls"],images=[],paths=[],right=[],left=[],equations=[],figures=[],
                  reference_ids=[],source_sha=hashlib.sha256((root/(name+".pdf")).read_bytes()).hexdigest())
    with pdf.open(out/'input.pdf') as orig,pdf.open(out/'mono.pdf') as mono,pdf.open(out/'dual.pdf') as dual:
        assert len(orig)==len(mono)==len(dual)==len(PAPERS[name])
        for i,src in enumerate(orig):
            a,b,c=render(src),render(mono[i]),render(dual[i])
            h,w=a.shape[:2]
            assert c.shape[:2]==(h,2*w) and a.shape==b.shape
            result['right'].append(diff(a,c[:,w:]))
            result['left'].append(diff(b,c[:,:w]))
            result['images'].append([len(p.get_image_info()) for p in (src,mono[i])])
            result['paths'].append([len(p.get_drawings()) for p in (src,mono[i])])
            for img in src.get_image_info():
                x,y,u,v=[round(2*n) for n in img['bbox']]
                if (u-x)>90 and (v-y)>80 and min(x,y)>=0:
                    result['figures'].append(diff(a[y:v,x:u],b[y:v,x:u]))
            if name=='quant-ph-0702225':
                original=ids(src)
                current=ids(mono[i])
                for key,(x,y,u,v,*_) in original.items():
                    l=108 if x<310 else 635
                    center=round(y+v)
                    strip=np.s_[center-11:center+11,l:int(2*x)]
                    result["equations"].append([key,key in current,diff(a[strip],b[strip])])
            if name in ('1708.02002','1401.1621') and i==len(orig)-1:
                result['ref_page_diff']=diff(a,b)
                result['reference_ids']=[len(set(re.findall(r"\[(\d+)\]",p.get_text()))) for p in (src,mono[i])]
    return result

if __name__=='__main__':
    root=Path(sys.argv[1])
    doc={mode:{name:measure(root,mode,name) for name in PAPERS} for mode in ['old','new']}
    Path(sys.argv[2]).write_text(json.dumps(doc,indent=2),encoding='utf8')
    for mode,rs in doc.items():
        print(mode)
        for name,r in rs.items():
            print(name, r['seconds'], r['cjk_chars'], max(r['right']),max(r['left']),
                  [x for x in r['images'] if x[0]!=x[1]],[x for x in r['paths'] if x[0]!=x[1]],
                  len(r['figures']),max(r['figures'] or [0]),r.get('ref_page_diff'),r['reference_ids'])
            if r['equations']:
                print('labels',len(r['equations']),sum(row[1] for row in r['equations']),
                      'strip max', max(row[2] for row in r['equations']),'differences >1%', [q for q in r['equations'] if q[2]>1])
