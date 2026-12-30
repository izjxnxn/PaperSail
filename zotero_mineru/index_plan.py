"""Local inventory for discovery. A planned page is never a model receipt."""
from __future__ import annotations

import re
from pathlib import Path

from .clients import ServiceError
from .grounded import _pdf_lock, digest, passages, render
from .summary import estimate_tokens, extract_figures

# A caption can span pages. Keep every matching page, even with the same number.
_CAP = re.compile(r"(?im)^\s*(?:#+\s*)?(?:\*{1,2})?(fig(?:ure)?s?\.?|table|图|表|plate|scheme|chart|算法|algorithm)"
                  r"\s*([sSaA]?\d+(?:[.-]\d+)*|[IVXLCDM]+)(?![a-zA-Z0-9])")
_HEADER = re.compile(r"^\s*#{1,6}\s+(.+)")
_SECTION = re.compile(r"methods?|materials?|experiments?|results?|findings?|discussion|conclusions?|"
                      r"validation|evaluation|analysis|theor(?:y|em)|proof|algorithm|simulation|data|design|"
                      r"研究|方法|实验|试验|设计|模型|结果|讨论|结论|验证|分析|证明|定理|模拟|数据|材料|流程", re.I)
_MARK = re.compile(r"\[(?:图|Figure) (\d+)\]")


def captions(text):
    def key(m):
        kind = m[1].lower()
        if kind.startswith('fig') or kind == '图':
            kind = 'fig'
        if kind == '表':
            kind = 'table'
        return kind+' '+m[2].upper()
    return list(dict.fromkeys(key(m) for m in _CAP.finditer(text)))


def sections(anchors):
    """Return ranges of identifiable content sections, not arbitrary chunks of text."""
    active = None
    items = []
    for ref, a in anchors.items():
        heading = _HEADER.match(a["quote"])
        if heading:
            title = heading[1].strip()
            active = None
            numbered = re.match(r"(?:\d+(?:\.\d+)*\.?|[IVX]+\.|第[一二三四五六七八九十\d]+[章节])\s*",title)
            first_title = (a["quote"].startswith("# ") and not numbered and
                           (len(title.split())>5 or len(title)>45))
            if (numbered or _SECTION.search(title)) and not first_title and not re.search(
                    r"references|bibliography|acknowledg|参考文献|致谢|introduction|引言|绪论",title,re.I):
                active = dict(ref=ref, title=title, lines=[])
                items.append(active)
        if active is not None:
            active["lines"].append(ref)
    entries = [s for s in items if len(s["lines"])>1]
    if not entries and anchors:
        return [dict(ref=next(iter(anchors)),title="正文 / Full text",lines=list(anchors))]
    return entries


def pdf_inventory(path):
    """Keep captionless photos, vectors, ruled tables, continued tables and scans."""
    import pymupdf
    with _pdf_lock, pymupdf.open(path) as doc:
        if doc.needs_pass or not len(doc):
            raise ServiceError("无法打开受保护或空白的 PDF。")
        pages = {}
        for i, page in enumerate(doc,1):
            text = page.get_text()
            labels = captions(text)
            tags = []
            if labels:
                tags.append("caption")
            if page.get_image_info():
                tags.append("raster")
            if not text.strip():
                tags.append("scan")
            # Thin short horizontal fraction bars alone need no duplicate rendering.
            paths = page.get_drawings()
            if any(d["rect"].height > 1 or d["rect"].width > page.rect.width * .25 for d in paths):
                tags.append("vector")
            if len(re.findall(r"(?m)^.*\S[ \t]{2,}\S.*[ \t]{2,}\S.*$",text)) >= 2:
                tags.append("columns")
            pages[i] = dict(tags=tags, captions=labels)
        return pages


def _caption_links(text, pages):
    """Associate adjacent cutouts only with a numbered caption also found on the PDF."""
    labels = {}
    for no, page in pages.items():
        for label in page["captions"]:
            labels.setdefault(label,[]).append("P"+str(no))
    links = {}
    pending = []
    for line in text.splitlines():
        if not line.strip():
            continue
        pending.extend("I"+n for n in _MARK.findall(line))
        named = captions(line)
        if named:
            for ref in pending:
                if named[0] in labels:
                    links[ref] = labels[named[0]]
            pending.clear()
        elif not _MARK.search(line) and not re.fullmatch(r"\s*[\(\[]?[a-zA-Z0-9][\)\].]?\s*",line):
            pending.clear()
    return links


def inventory(meta, text, figures, vision=True, mode="all", limit=0, ignored=0):
    from .discovery import sample
    if mode not in ("all","sample","pages","off"):
        raise ServiceError("请重新选择检索型总结的看图方式。")
    mode = mode if vision else "off"
    path = meta.get("pdf_path") if meta.get("pdf_sha256") else None
    pages = pdf_inventory(path) if path and mode!="off" else {}
    if mode=="pages" and not pages:
        raise ServiceError("完整 PDF 逐页阅读需要可读取的原始 PDF。")
    refs = {}
    for no,page in pages.items():
        if page["tags"] or mode=="pages":
            refs[f"P{no}"]=page
    links = _caption_links(text, pages)
    cuts = {}
    if mode != "off":
        for im in figures:
            ref = "I"+str(im["number"])
            if ref in links:
                continue
            key = digest(im["data"])
            if key in cuts:
                links[ref] = [cuts[key]]
            else:
                cuts[key] = ref
                refs[ref] = dict(tags=["cutout"],captions=[])
    chosen = list(refs)
    if mode == "sample":
        chosen = sample([r for r in refs if refs[r]["captions"]] or chosen, limit or 4)
    table_lines = [i for i,line in enumerate(text.splitlines(),1)
                   if re.search(r"(?i)<table\b|^\s*\|?\s*:?-{3,}:?\s*\|",line)]
    return dict(mode=mode, pdf_total=len(pages), entries=refs, selected=chosen,
                covered_cuts={k:v for k,v in links.items() if all(x in chosen for x in v)},
                markdown_images=len(figures), unavailable=ignored if mode!="off" else 0, table_lines=table_lines,
                markdown_captions=captions(text))


def get_images(manifest, meta, figures, cancelled):
    from .summary import Cancelled
    for ref in manifest["selected"]:
        if cancelled():
            raise Cancelled()
        n = int(ref[1:])
        if ref.startswith("P"):
            im = render(meta["pdf_path"],[n])[0]
        else:
            im = dict(figures[n-1],label=f"[I{n}]")
        yield ref, im


def estimate(text, manifest, prompt="", *, output=None):
    # These are planning scenarios including reasoning. Neither value is an output limit.
    n = len(manifest["selected"])
    size = estimate_tokens(text+prompt)
    images = 1024*n
    low, high = (output,output) if output is not None else (12000,24000)
    return dict(characters=len(text), text_estimate=size, visuals=n, image_input_ceiling=images,
                output_scenarios=[low,high], low=tariff(size+images,low), high=tariff(size+images,high),
                basis="deepseek-flash · CNY · 2026-12-27 · 单轮，未命中缓存，图片按上限，输出含推理")


def tariff(prompt, completion, hit=0):
    """DeepSeek Flash list prices per million tokens, currency in CNY."""
    if not 0 <= hit <= prompt or completion<0:
        raise ValueError("输入、缓存和输出用量不一致。")
    micro = prompt-hit + hit*.02 + completion*4
    return dict(off_peak=round(micro/1_000_000,8), peak=round(micro*2/1_000_000,8))


def estimate_text(data):
    a,b=data["low"],data["high"]
    return (f"正文与提示约 {data['text_estimate']:,} tokens，图页或切图 {data['visuals']} 张，"
            f"图像输入至多 {data['image_input_ceiling']:,} tokens。"
            f"Flash 单轮参考，空闲 ¥{a['off_peak']:.3f}–{b['off_peak']:.3f}，"
            f"高峰 ¥{a['peak']:.3f}–{b['peak']:.3f}。"
            "按输出含推理 1.2 万与 2.4 万估算，分批、补读及实际输出可能超出。")


def preflight(markdown, pdf=None, *, mode="all", limit=0, lang="zh", focus="", bilingual=False):
    """No application profile, external calls or writes. Same inventory as generation."""
    from .discovery import INSTRUCTIONS
    from .grounded import SYSTEM
    file = Path(markdown)
    raw = file.read_text(encoding="utf-8-sig")
    stats = {}
    text, figs = extract_figures(raw,lang,0 if mode=="off" else None,file.parent,counts=stats,detailed=True)
    meta = dict(pdf_path=str(pdf),pdf_sha256=True) if pdf else {}
    plan = inventory(meta,text,figs,mode=mode,limit=limit,ignored=stats["ignored"])
    if bilingual:
        from .paper_summary import SYSTEM as task, GUIDE
        return dict(plan=plan, estimate=estimate(text,plan,task+GUIDE))
    anchors = passages(text)
    body = "\n".join(f"[{k}] {a['quote']}" for k,a in anchors.items())
    return dict(plan=plan, estimate=estimate(body,plan,SYSTEM+focus+INSTRUCTIONS+str(plan["selected"])),
                sections=[{k:v for k,v in s.items() if k!="lines"} for s in sections(anchors)])
