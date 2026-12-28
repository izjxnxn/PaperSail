"""Local bilingual search labels. Do not modify evidence, claims, quantities or their conditions."""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from .vocabulary import COMMON

HAN = re.compile(r"[\u3400-\u9fff]")
SPACING = re.compile(r"[\s\-‐‑‒–—]+")
PROTECTED = re.compile(r'https?://\S+|10\.\d{4,9}/\S+|"[^"]*"|“[^”]*”|\$[^$]*\$|\x60[^\x60]*\x60', re.I)
TOKEN = re.compile(r"[+\-−]?\d+(?:\.\d+)?\s*(?:[kMGT]?Pa|[munµμ]?m|[mk]?N|[mk]?W|%)(?![A-Za-z0-9])"
                   r"|[+\-−]?[\wµμ]+(?:[.′/-][\wµμ]+)*", re.UNICODE)


def _key(s):
    return SPACING.sub(" ", unicodedata.normalize("NFKC",s).casefold()).strip()


def _parse(text):
    for n,line in enumerate(text.splitlines(),1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        values = tuple(dict.fromkeys(" ".join(w.split()) for w in line.split("|")))
        if (len(values)<2 or not all(values) or not re.search("[A-Za-z]",values[0])
                or HAN.search(values[0]) or not HAN.search(values[1])
                or any(len(w)>100 or re.search(r"[<>{}\[\]\x00-\x1f]",w) or not re.search(r"[A-Za-z\u3400-\u9fff]",w) for w in values)):
            raise ValueError(f"检索词表第 {n} 行格式无效，请按 英文 | 中文 | 其他别名 填写。")
        yield n,values


def _phrase(word):
    text = r"[\s\-‐‑‒–—]+".join(re.escape(x) for x in SPACING.split(word))
    if not (word.isascii() and (word.isupper() or any(c.isdigit() for c in word))):
        text = "(?i:"+text+")"
    if not HAN.match(word):
        text = r"(?<![a-zA-Z0-9_])"+text
    if not HAN.search(word[-1]):
        text += r"(?![a-zA-Z0-9_])"
    return r"(?<!非)(?<!\bnon-)(?<!\bnon )"+text


@lru_cache(maxsize=8)
def lexicon(custom=""):
    """Do not merge different concepts through a shared ambiguous abbreviation."""
    groups, owner = {}, {}
    for source in (COMMON,custom):
        for n,words in _parse(source):
            primary = _key(words[0])
            for w in words:
                if owner.setdefault(_key(w),primary)!=primary:
                    raise ValueError(f"检索词表第 {n} 行的 {w} 已属于其他概念，请改用无歧义的完整术语。")
            group=groups.setdefault(primary,[])
            group.extend(w for w in words if w not in group)
    phrases=sorted({w for g in groups.values() for w in g},key=lambda w:(-len(w),w))
    return re.compile("|".join(map(_phrase,phrases))),{key:tuple(groups[g]) for key,g in owner.items()}


def spans(text,custom=""):
    pattern,terms=lexicon(custom)
    excluded=[m.span() for m in PROTECTED.finditer(text)]
    for m in pattern.finditer(text):
        if any(m.start()<end and m.end()>start for start,end in excluded):
            continue
        if text[:m.start()].endswith(("非","无","未")) or re.search(r"\bnon[\-‐‑ ]$",text[:m.start()],re.I):
            continue
        yield m.start(),m.end(),terms[_key(m.group())]


def unique(items):
    return list(dict.fromkeys(items))


def label(records,custom=""):
    """Project search labels from original keywords and study terms, without chaining expansions."""
    paper=next(r for r in records if r["kind"]=="paper")
    studies=[r for r in records if r["kind"]=="study"]
    labels=[]
    for row in [paper,*studies]:
        original = row["keywords"] if row is paper else row.get("original_terms",row["terms"])
        groups = unique(g for word in original for _,_,g in spans(word,custom))
        aliases = unique(w for g in groups for w in g if w not in original)
        if row is not paper:
            # V0.10.2 extension reads 'terms'. Preserve initial terms separately for future projections.
            row["original_terms"] = list(original)
            row["terms"] = list(original) + aliases
        row["search_aliases"] = aliases
        labels.extend(w for g in groups for w in g)
    return unique([*paper["keywords"],*labels])


def expand(query,custom=""):
    """English first, original always retained. No cartesian product or removal of qualifiers."""
    query=query.strip()
    if not query:
        raise ValueError("请输入检索内容。")
    matches=list(spans(query,custom))
    def render(index):
        words=[]
        last=0
        for a,b,group in matches:
            words.extend([query[last:a].strip(),group[index]])
            last=b
        words.append(query[last:].strip())
        return " ".join(w for w in words if w)
    variants=unique([render(0),query,render(1)]) if matches else [query]
    return dict(original=query,queries=variants,concepts=[list(g) for g in unique(g for _,_,g in matches)])


def _parts(query,custom):
    terms=[]
    start=0
    for a,b,g in spans(query,custom):
        terms.extend((word,) for word in TOKEN.findall(query[start:a]))
        terms.append(g)
        start=b
    terms.extend((word,) for word in TOKEN.findall(query[start:]))
    return unique(terms)


@lru_cache(maxsize=1024)
def _literal(word):
    if word == "凸":
        return re.compile(r"(?<!非)凸|(?i:(?<!non-)(?<!non )\bconvex\b)")
    numbered = re.fullmatch(r"(?i:theorem|定理)\s*([0-9]+(?:\.[0-9]+)*)",word)
    if numbered:
        return re.compile(r"(?i:(?<![A-Za-z])theorem|定理)\s*"+re.escape(numbered[1])+r"(?![A-Za-z0-9_]|\.\d)")
    if re.search(r"\d",word) or (word.isascii() and len(word)<=3):
        quantity = re.fullmatch(r"([+\-−]?)(\d+(?:\.\d+)?)\s*([A-Za-zµμ%]*)",word)
        literal = re.escape(word)
        if quantity:
            sign,number,unit = quantity.groups()
            literal = ("[-−]" if sign in ("-","−") else re.escape(sign))+re.escape(number)
            if unit:
                # A reported value and its uncertainty often share one trailing unit.
                # Match printed units in formulae without stripping any signs, exponents or qualifiers.
                literal += r"(?:[ \t]*(?:±|\+/-)[ \t]*\d+(?:\.\d+)?)?(?:[ \t~]|\\[ ,;!])*"
                literal += r"(?:\\(?:mathrm|text){"+re.escape(unit)+r"}|"+re.escape(unit)+")"
        return re.compile(r"(?<![A-Za-z0-9_.])"+literal+r"(?![A-Za-z0-9_]|\.\d)")
    return re.compile(_phrase(word))


def search(rows,query,custom="",facet=None):
    """Return small ranked pointers. All search concepts must occur in the same study."""
    from .on_demand import FACETS
    if facet and facet not in FACETS:
        raise ValueError("未知研究分类。")
    plan=expand(query,custom)
    terms=_parts(re.sub(r"(?i)\b(theorem|定理)\s+(?=\d)",r"\1",plan["original"]),custom)
    if not terms:
        raise ValueError("检索内容需要包含文字或数字。")
    results=[]
    for row in rows:
        visual = "visual_id" in row
        if visual and not row.get("readable"):
            continue
        indexed_terms="\n".join(row["terms"])
        main=row["heading"]+"\n"+indexed_terms
        facts=[f for f in row.get("findings",[]) if f.get("review") not in ("pending","source_conflict")]
        evidence="\n".join(f["claim"]+" "+f["condition"] for f in facts)
        fields = [(facet,2,row.get(facet,""))] if facet else [
            ("terms",4,main), *((name,2,row.get(name,"")) for name in FACETS), ("finding",1,evidence)]
        if facet in (None,"method") and not visual:
            fields.extend(("method_action",2,step["action"]) for step in row.get("steps",[]) if step.get("action"))
        if visual and facet:
            raise ValueError("图页索引不支持研究分类筛选。")
        matches=[]
        score=0
        for words in terms:
            for field,weight,text in fields:
                found=next((w for w in words if _literal(w).search(text)),None)
                if found:
                    match=dict(term=found,field=field)
                    if field=="method_action":
                        match["steps"]=[s["id"] for s in row["steps"] if _literal(found).search(s.get("action",""))]
                    matches.append(match)
                    score+=weight
                    # Prefer terms indexed for this study over passing mentions.
                    # A term alone must never satisfy a category restriction.
                    if facet and any(_literal(w).search(indexed_terms) for w in words):
                        score+=1
                    break
            if not found:
                break
        if len(matches)!=len(terms):
            continue
        pointers=[f['id'] for f in facts if any(_literal(w).search(f["claim"]+" "+f["condition"])
                                                for group in terms for w in group)]
        record = {k:row[k] for k in ("item_key","revision_id","heading","summary_file")}
        if visual:
            record.update(visual_id=row["visual_id"],pdf_page=row["pdf_page"])
            if "related_units" in row:
                record["related_units"]=row["related_units"]
        else:
            record.update(unit_id=row["unit_id"],candidate_results=[] if facet else pointers)
        if row.get("visual_alerts"):
            record["visual_alerts"]=row["visual_alerts"]
        results.append(dict(record,matches=matches,score=score))
    results.sort(key=lambda v:(-v["score"],v["item_key"],v.get("unit_id") or v.get("visual_id")))
    return dict(**plan,results=results,verify_before_citation=True)
