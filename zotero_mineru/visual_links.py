"""Local, paper-scoped navigation. Inferred links never enter the evidence graph."""
from __future__ import annotations

import html
import re
from collections import defaultdict

# Keep figure/table namespaces separate. A panel reference locates its parent figure,
# not an individual panel, and PDF page numbers are never taken as figure numbers.
_LABEL = re.compile(r"(?<![A-Za-z])(?P<kind>fig(?:ure)?\.?|table|algorithm|图|表|算法)"
                    r"\s*(?:(?P<no>[AS]?\d+(?:[.-]\d+)*)(?:[a-z])?|(?P<roman>[IVXLCDM]+))(?![a-z0-9])", re.I)
_TITLE = re.compile(r'["“「]([^"”」\n]{8,160})["”」]')
_CODE = re.compile(r"(?<![a-zA-Z0-9])([A-Z][A-Z0-9]{0,7})[-‐‑–]([A-Za-z0-9]{1,8})(?![a-zA-Z0-9])")
_CELL = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>",re.I|re.S)
_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>",re.I|re.S)
_TABLE = re.compile(r"<table\b[^>]*>(.*?)</table>",re.I|re.S)
_INLINE = re.compile(r"</?(?:sup|sub|b|i|em|strong)\s*>",re.I)


def labels(text):
    for m in _LABEL.finditer(_INLINE.sub("",text)):
        kind = m["kind"].lower()
        kind = "fig" if kind.startswith("fig") or kind=="图" else {"表":"table","算法":"algorithm"}.get(kind,kind)
        yield kind+" "+(m["no"] or m["roman"]).upper()


def _norm(s):
    return " ".join(s.casefold().split())


def _dictionaries(lines):
    """Only use a table that explicitly pairs a group code with a named entity."""
    source="\n".join(lines.values())
    if "<table" not in source.lower():
        return
    locations=[key for key,value in lines.items() for _ in range(1+value.count("\n"))]
    for match in _TABLE.finditer(source):
        ref=locations[source.count("\n",0,match.start())]
        markup_rows=_ROW.findall(match[1])
        rows = [[html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in _CELL.findall(row)]
                for row in markup_rows]
        if not rows or not rows[0] or not re.fullmatch(
                r"code|id|group code|sample code|编号|代号|代码|编码",rows[0][0],re.I):
            continue
        header = next((i for i,c in enumerate(rows[0]) if re.fullmatch(
            r"name|material|sample|treatment|group|species|名称|材料|组别|物种|样品|处理",c,re.I)),None)
        if header is None:
            continue
        # A spanning code column can include a second column for layer or group.
        spans = re.findall(r"<t[dh]\b([^>]*)>", markup_rows[0], re.I)
        for attr in spans[:header]:
            if span:=re.search(r"""colspan\s*=\s*["']?(\d{1,3})""",attr,re.I):
                header+=int(span[1])-1
        names=defaultdict(set)
        skip=0
        for row,markup in zip(rows[1:],markup_rows[1:]):
            if skip:
                skip-=1
                continue
            if span:=re.match(r"""\s*<t[dh]\b[^>]*rowspan\s*=\s*["']?(\d{1,4})""",markup,re.I):
                skip=max(0,int(span[1])-1)
            if len(row)>header and re.fullmatch(r"[A-Z][A-Z0-9]{0,7}",row[0]) and len(row[header])>=3:
                names[row[0]].add(row[header])
        if len(names)>=2 and all(len(v)==1 for v in names.values()):
            yield ref,{k:next(iter(v)) for k,v in names.items()}


def _mismatch(pic, captions, dictionaries):
    """Flag a possible disagreement. Don't pick a winner or infer a material from a letter alone."""
    observation=pic["observation"]
    figures=[label for label in pic["labels"] if label.startswith("fig ")]
    if len(figures)!=1 or not re.search(r"图例|legend",observation,re.I):
        return
    label=figures[0]
    codes=defaultdict(set)
    legend_text=" ".join(piece for piece in re.split(r"[。；;\n]",observation)
                         if re.search(r"图例|legend",piece,re.I))
    for code, suffix in _CODE.findall(legend_text):
        codes[code].add(suffix)
    candidates=[]
    for table, mapping in dictionaries:
        legend=[c for c in codes if c in mapping]
        if len(legend)!=1 or len(codes[legend[0]])<2:
            continue
        code=legend[0]
        for ref,caption in captions.get(label,[]):
            mentioned=[c for c,name in mapping.items() if _norm(name) in _norm(caption)]
            if len(mentioned)!=1 or mentioned[0]==code:
                continue
            examples=", ".join(code+"-"+s for s in sorted(codes[code]))
            text=f"{label} · {ref} {mapping[mentioned[0]]} ({mentioned[0]}) ↔ {pic['id']} {examples} ({table} {mapping[code]})"
            candidates.append(dict(kind="caption_legend",label=label,ref=pic["id"],caption_ref=ref,
                                   table_ref=table,detail=text))
    if len(candidates)==1:
        yield candidates[0]


def _prepare(pictures, plan, anchors):
    chunks=defaultdict(list)
    for ref,entry in anchors.items():
        if ref.startswith("L"):
            chunks[ref.split(".")[0]].append(entry["quote"])
    lines={key:"".join(parts) for key,parts in chunks.items()}
    sources=defaultdict(list)
    titles=defaultdict(list)
    for ref,text in lines.items():
        title=_INLINE.sub("",text).lstrip("#* ").strip()
        if 8<=len(title)<=160:
            titles[_norm(title)].append(ref)
        if _LABEL.match(title):
            sources[next(labels(title))].append((ref,title))
    dictionaries=list(_dictionaries(lines))
    for pic in pictures:
        ref,obs=pic["id"],pic["observation"]
        pic.pop("algorithm_title",None)
        pic.pop("title_ref",None)
        physical=plan["entries"].get(ref,{}).get("captions",[])
        seen=set(labels(obs))
        # Reject incidental mentions in the body or captions continued on another page.
        pic["labels"]=[k for k in physical if k in seen]
        if re.search(r"没有实际照片|仅有图注|只有图注|caption[s]? only|no actual (?:figure|image|photograph)",obs,re.I):
            pic["labels"]=[]
        elif ref.startswith("I"):
            pic["labels"]=sorted(seen.intersection(sources))
        if re.search(r"算法框|algorithm (?:box|panel)|boxed algorithm",obs,re.I):
            for title in _TITLE.findall(obs):
                refs=titles.get(_norm(title),[])
                if len(refs)==1:
                    pic["algorithm_title"]=title
                    pic["title_ref"]=refs[0]
                    break
        warnings=list(_mismatch(pic,sources,dictionaries))
        concern = pic.get("concern","")
        if concern and _norm(concern) not in ("无","无冲突","未见冲突","none","n/a"):
            item=dict(kind="model",ref=ref,detail=concern)
            keys=set(labels(concern))
            if len(keys)==1:
                item["label"]=next(iter(keys))
            warnings.append(item)
        elif note:=re.search(r"[^。；\n]{0,126}(?:待核|需核对|需复查|requires verification)[^。；\n]{0,60}",obs,re.I):
            item=dict(kind="observation_note",ref=ref,detail=note[0])
            if re.search(r"表头|table header",note[0],re.I):
                tables=[k for k in pic["labels"] if k.startswith("table ")]
                if len(tables)==1:
                    item["label"]=tables[0]
            warnings.append(item)
        pic["visual_alerts"]=warnings


def align(records, plan, anchors):
    """Attach reproducible navigation hints to studies without changing claims or citations."""
    rows={r["id"]:r for r in records}
    pictures=[p for p in records if p["kind"]=="image" and p.get("sent") and p.get("readable")
              and p["id"] in plan["selected"]]
    if not pictures:
        return 0
    _prepare(pictures,plan,anchors)
    for study in (s for s in records if s["kind"]=="study"):
        links,alerts=[],[]
        evidence={i:rows[i] for i in study["evidence_ids"]}
        targets=[rows[i] for i in study["workflow"]+study["results"]]
        mentions=defaultdict(list)
        explicit=defaultdict(set)
        for item in targets:
            source=" ".join(item.get(k,"") for k in ("input","action","output","claim","condition"))
            for key in labels(source):
                mentions[key].append((item["id"],""))
                explicit[key].add(item["id"])
            for ev in item["evidence_ids"]:
                for key in labels(evidence[ev]["quote"]):
                    mentions[key].append((item["id"],evidence[ev]["ref"]))
                    caption=_INLINE.sub("",evidence[ev]["quote"]).lstrip("#* ")
                    if _LABEL.match(caption) and next(labels(caption))==key:
                        explicit[key].add(item["id"])
        for key in labels(study["research_content"]):
            mentions[key].append((study["id"],""))
        for pic in pictures:
            ref=pic["id"]
            direct=[r["id"] for r in targets if any(evidence[e]["ref"]==ref for e in r["evidence_ids"])]
            for key in pic["labels"]:
                if not mentions.get(key):
                    continue
                ids=list(dict.fromkeys(i for i,_ in mentions[key]))
                refs=list(dict.fromkeys(v for _,v in mentions[key] if v))
                links.append(dict(ref=ref,via="number",label=key,targets=ids,lines=refs))
            if title:=pic.get("algorithm_title"):
                # Only a title which occurs verbatim in the source can anchor an unnumbered box.
                # Require a study's own citation in the block, or the method name in its terms.
                line=int(pic["title_ref"][1:])
                near=[e["ref"] for e in evidence.values() if e.get("md_line") and
                      0<=e["md_line"]-line<=10 and
                      re.match(r"(?i)\s*(?:input|initialization|general step|输入|初始化|迭代步骤)\s*[:：(（]",e["quote"])]
                method=re.sub(r"(?i)^the | method$","",_norm(title))
                if near or (len(method)>=10 and method in _norm(" ".join(study["terms"]))):
                    links.append(dict(ref=ref,via="algorithm_title",label=title,targets=[study["id"]],
                                      lines=[pic["title_ref"],*near]))
            for alert in pic["visual_alerts"]:
                matches=[v for v in links if v["ref"]==ref and
                         (not alert.get("label") or v["label"]==alert["label"])]
                if not matches and (not direct or (alert.get("label") and len(pic["labels"])!=1)):
                    continue
                # A page or paragraph may contain both a disputed figure and an unrelated table.
                # Only a specific label or an explicit page-level concern can withhold a result.
                affected=set()
                if alert["kind"]!="observation_note" and alert.get("label"):
                    affected.update(explicit[alert["label"]])
                if alert["kind"]=="model" and len(pic["labels"])<=1 and (
                        not alert.get("label") or alert["label"] in pic["labels"]):
                    affected.update(direct)
                held=[k for k in study["results"] if k in affected]
                alerts.append(dict(**alert,results=held))
                for k in held:
                    if rows[k].get("review") in ("locator","model_checked","rechecked"):
                        rows[k]["review"]="source_conflict"
        study.update(visual_links=links,visual_alerts=alerts)
    plan["visual_alerts"]=[a for p in pictures for a in p["visual_alerts"]]
    plan["suggested"] = list(dict.fromkeys(v["ref"] for s in records if s["kind"]=="study"
                                           for v in s["visual_links"] if not rows[v["ref"]].get("referenced")))
    return len(plan["visual_alerts"])
