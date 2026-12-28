"""Bounded visual batches and local coverage checks. Never invent a missing observation."""
from __future__ import annotations

import re
from copy import deepcopy

from .clients import ServiceError
from .grounded import digest, render
from .study_summary import _prose, canonical

# Leave room for the text, JSON envelope and a continuation in a 48 MiB inline request.
MAX_BYTES = 38*1024*1024
MAX_PICTURES = 600


def groups(pairs, capacity, overhead=0):
    batch, size = {}, overhead
    for ref, im in pairs:
        weight = len(im["data"])+256
        if weight > MAX_BYTES:
            raise ServiceError(f"{ref} 超出单次图片容量，未截断或跳过。")
        if batch and (size+weight>MAX_BYTES or len(batch)>=capacity):
            yield batch
            batch, size = {}, 0
        batch[ref] = im
        size += weight
    if batch:
        yield batch


def identifiers(batch):
    return {k:dict(number=v["number"],sha256=digest("data:"+v["mime"]+";base64,"+v["data"]))
            for k,v in batch.items()}


def checks(obj, refs):
    found = {}
    for item in obj.get("checks",[]) if isinstance(obj.get("checks"),list) else []:
        if not isinstance(item,dict) or not isinstance(item.get("ref"), str):
            raise ServiceError("图表回执缺少编号。")
        ref = item["ref"]
        if ref not in refs or ref in found:
            raise ServiceError("图表回执中存在重复或未发送的编号。")
        if type(item.get("readable")) is bool and isinstance(item.get("observation"),str) and item["observation"].strip():
            found[ref] = {k:item[k] for k in ("ref","observation","readable")}
            if isinstance(item.get("concern"),str) and item["concern"].strip():
                found[ref]["concern"] = " ".join(item["concern"].split())
    return found


def observe(session,batch,*,detail=False):
    refs = list(batch)
    instruction = ('请只核对附图，按图号和子图保留对象、条件、可见结果、单位和图文冲突。只输出 '
                   '{"checks":[{"ref":"P1","observation":"图号、子图、算法框原题及观察","readable":true,"concern":""}]}。'
                   '图例、图注、表头与正文的对象、单位或方向矛盾时，在 concern 保留双方原字和位置，未见冲突留空。'
                   '每个编号一条，不能确认的内容不推断，不可辨时标记 false。')
    if detail:
        instruction += "同一页按左上、右上、左下、右下顺序放大，共用一个编号。"
    images = list(batch.values()) if not detail else next(iter(batch.values()))
    return session.checked("局部读图 "+",".join(refs), instruction+canonical(refs),
                           lambda d:checks(d,refs),images,repair_invalid=False)


def complete_checks(session,batch,initial,fill,meta):
    reports = checks(initial,batch)
    absent = {r:v for r,v in batch.items() if r not in reports}
    if fill and absent:
        session.usage["supplements"] += 1
        reports.update(observe(session,absent))
    for ref in batch:
        item = reports.get(ref)
        if not item:
            reports[ref]=dict(ref=ref,readable=False,observation="缺少可核对的图像回执",concern="missing")
        elif fill and not item["readable"] and ref.startswith("P"):
            tiles = render(meta["pdf_path"],[int(ref[1:])],quadrants=True)
            session.usage["supplements"] += 1
            fixed = observe(session,{ref:tiles},detail=True)
            if ref in fixed:
                reports[ref] = fixed[ref]
                reports[ref]["magnified"] = [digest(p["data"]) for p in tiles]
    return reports


def section_coverage(obj, outline):
    studies = obj["studies"]
    links = {sec["ref"]:set() for sec in outline}
    for m in obj.get("sections",[]) if isinstance(obj.get("sections"),list) else []:
        if isinstance(m,dict) and isinstance(m.get("ref"),str) and m["ref"] in links and isinstance(m.get("units"),list):
            links[m["ref"]].update(i for i in m["units"] if type(i) is int and 1<=i<=len(studies))
    for i,study in enumerate(studies,1):
        refs = {r for cat in ("workflow","results") for item in study[cat] for r in item["evidence"]}
        for sec in outline:
            if refs.intersection(sec["lines"]):
                links[sec["ref"]].add(i)
    return [dict(ref=s["ref"],title=s["title"],units=sorted(links[s["ref"]])) for s in outline]


def fill_sections(session, obj, outline, anchors, fill, budget, validate):
    """Return coverage and insertion points. No prose edits before source checks."""
    links = section_coverage(obj,outline)
    if not fill:
        return links, []
    pending, snippets = {}, []
    from .summary import estimate_tokens
    remaining = budget
    for section, mapping in zip(outline,links):
        if mapping["units"]:
            continue
        source = "\n".join("["+n+"] "+anchors[n]["quote"] for n in section["lines"])
        cost = estimate_tokens(source)
        if cost>remaining:
            continue
        remaining -= cost
        pending[section["ref"]] = section
        snippets.append(source)
    if not snippets:
        return links, []
    studies = obj["studies"]
    titles = [[i,s["title"],[w["action"] for w in s["workflow"]],[v["claim"] for v in s["results"]]]
              for i,s in enumerate(studies,1)]
    prompt = """本章缺少关联。只补充下列材料中作者明示、目录未覆盖的实质步骤或主要发现。禁止自行推断。
仅返回 {"patches":[{"ref":"L1","unit":1,"after":1,"workflow":[{"input":"…","action":"…","output":"…","requires":[],"evidence":["L1"]}],
"results":[{"claim":"…","condition":"…","origin":"observed","steps":[1],"evidence":["L2"]}]}]}。
ref 为所补章节的首行编号，unit 为现有研究项序号。新增步骤接在已有步骤之后，按 patches 顺序连续编号。
证据只能引用对应章节已有行。重复、不能归入任何已有项或不能补齐时返回空数组，不复述已有内容。
每个补丁的 action 和 claim 将依次原样组成研究内容的一个自然段，兼作索引。用完整句写清作者怎样处理输入、得到什么，
再将各项发现放回实际组别、对照、工况、数值和单位中。condition 从 claim 逐字摘取适用条件。按研究过程衔接上下文，不用提纲，不虚构动机或因果。
不同阶段分成不同补丁。after 是该项原正文的段落序号，从1起，表示插在该段之后，0 表示开头。未附正文时省略 after。
目录含研究项序号、名称、步骤和成果。\n"""
    request = prompt+canonical(titles)+"\n"+"\n".join(snippets)
    if estimate_tokens(request)>budget:
        return links, []
    # Preserve the budget for the missing source sections first.
    context = "\n原正文（研究项序号、原段落列表，仅用于衔接，不是新证据）\n"+canonical([
        [i,_prose(s,"research_content").split("\n\n")] for i,s in enumerate(studies,1)])
    with_context = estimate_tokens(request+context)<=budget
    if with_context:
        request += context
    session.usage["supplements"] += 1
    def checked_patch(result):
        candidate=deepcopy(obj)
        positions = _merge(result,pending,candidate["studies"],with_context)
        validate(candidate)
        return candidate["studies"],positions
    obj["studies"],positions = session.checked("合并补读未关联章节",request,checked_patch,repair_invalid=False)
    return section_coverage(obj,outline),positions


def _merge(result,pending,studies,with_context):
    positions = []
    for patch in result.get("patches",[]) if isinstance(result.get("patches"),list) else []:
        if not isinstance(patch,dict) or not isinstance(patch.get("ref"),str) or patch["ref"] not in pending:
            continue
        section = pending[patch["ref"]]
        target = patch.get("unit")
        if type(target) is not int or not 1<=target<=len(studies):
            continue
        additions = {k:patch.get(k,[]) for k in ("workflow","results")}
        if not all(isinstance(part,list) for part in additions.values()):
            continue
        allowed = set(section["lines"])
        if not all(isinstance(v,dict) and isinstance(v.get("evidence"),list) and v["evidence"]
                   and all(isinstance(r,str) and r in allowed for r in v["evidence"])
                   for part in additions.values() for v in part):
            continue
        study=studies[target-1]
        # Reject an ambiguous index shift instead of linking a result to a different step.
        previous = {v["action"] for v in study["workflow"]}
        names = [v.get("action") for v in additions["workflow"]]
        if (not all(isinstance(n,str) for n in names) or len(set(names))!=len(names) or previous.intersection(names)):
            continue
        accepted = []
        for kind,items in additions.items():
            for item in items:
                label = "action" if kind=="workflow" else "claim"
                if all((item.get(label),item.get("condition"))!=(v.get(label),v.get("condition")) for v in study[kind]):
                    study[kind].append(item)
                    accepted.append((kind,len(study[kind])-1))
        if accepted:
            positions.append((target,patch.get("after") if with_context else None,accepted))
    return positions


def _sentence(row, zh):
    """Keep different experimental conditions separate even if the reported values coincide."""
    text = row["action"] if row["kind"]=="step" else row["claim"]
    end = "。" if zh else "."
    if text.endswith(("。","！","？",".","!","?")):
        text,end = text[:-1],text[-1]
    if row["kind"]=="result":
        condition = row["condition"].rstrip("。.")
        if condition and condition not in text:
            text += f"（{condition}）" if zh else f" ({condition})"
    return text+end


def sync_narrative(records, positions, lang):
    """Use only newly accepted sentences. Preserve the original paragraph numbering."""
    if not positions:
        return
    from .on_demand import usable
    rows = {r["id"]:r for r in records}
    grouped = {}
    for target,after,accepted in positions:
        grouped.setdefault(f"U{target}",[]).append((after,accepted))
    for uid,patches in grouped.items():
        study = rows[uid]
        original = study["research_content"].split("\n\n")
        slots = [[] for _ in range(len(original)+1)]
        seen = {s.strip() for s in re.split(r"(?<=[。！？])|(?<=[.!?])\s+|\n+",study["research_content"])}
        for after,accepted in patches:
            if type(after) is not int or not 0<=after<=len(original):
                after = len(original)
            sentences = []
            for kind,index in accepted:
                row = rows[study[kind][index]]
                if kind=="results" and not usable(row):
                    continue
                text = _sentence(row,lang=="zh")
                if text not in seen:
                    seen.add(text)
                    sentences.append(text)
            if sentences:
                slots[after].append(("" if lang=="zh" else " ").join(sentences))
        paragraphs = list(slots[0])
        for p,following in zip(original,slots[1:]):
            paragraphs.append(p)
            paragraphs.extend(following)
        study["research_content"] = "\n\n".join(paragraphs)
