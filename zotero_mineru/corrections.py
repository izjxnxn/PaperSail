"""Source-bounded claim patches and independent verification, before any attachment is published."""
from __future__ import annotations

import re
from collections import defaultdict

from .clients import ServiceError
from . import attribution
from .summary_refresh import digest as file_digest
from .study_summary import ORIGINS, _array, _field, canonical

REFERENCE = re.compile(r"(?<![a-zA-Z0-9])(?:P\d+|I\d+|L\d+(?:\.\d+)?)")
FIELDS = ("claim", "condition", "origin")
CLOSED = ("retained", "corrected")


def level(issue):
    decision = issue.get("decision", {})
    if decision:
        return decision["severity"] if decision.get("state") in CLOSED else "block"
    # Conservative handling of old 1.3 drafts and allegations outside the result graph.
    if (issue["level"] == "conflict" and issue.get("detected") != "claim"
            and issue.get("verification", {}).get("status") == "source_conflict"):
        return "warning"
    return "block"


def _view(row, index):
    return dict(**{k: row[k] for k in FIELDS}, refs=[index[k]["ref"] for k in row["evidence_ids"]])


def _refs(raw, available):
    refs = _array(raw, "refs", empty=True)
    if any(not isinstance(v, str) or v not in available for v in refs) or len(refs) != len(set(refs)):
        raise ServiceError("纠错材料编号缺失、重复或超出本批原件。")
    return refs


def _parse(obj, targets, available, audit):
    options = ("supported", "documented", "reject", "uncertain") if audit else ("keep", "replace", "hold")
    rows = _array(obj, "items")
    if [_field(r, "id") for r in rows] != targets:
        raise ServiceError("按以下顺序各返回一项，禁止改号或拆分同一目标："+canonical(targets))
    parsed = {}
    for r in rows:
        action = _field(r, "action")
        if action not in options:
            raise ServiceError("无法辨认纠错结论。")
        refs = _refs(r, available)
        if action not in ("hold", "reject", "uncertain") and not refs:
            raise ServiceError("必须指出直接支持这条成果的材料编号。")
        v = dict(action=action, reason=_field(r, "reason"), refs=refs)
        if action == "replace":
            v.update({k: _field(r, k) for k in FIELDS})
            if v["origin"] not in ORIGINS:
                raise ServiceError("修改后的来源类别无效。")
        parsed[r["id"]] = v
    return parsed


PROPOSE = """逐项纠错。核实每条成果及对应的全部质疑，只修正有原文依据的具体错误、漏掉的必要条件和证据错位。
已正确时用 keep。无法核实、需要调整组别/步骤、补做实验或增添研究项时用 hold。不要为了过审删去关键数字、争议或结论。
replace 给出完整单条 claim、condition、origin 和最小充分 refs。保留成立条件、对照、范围、数值、单位、出处及未量化项。
原文内部有冲突时准确记录两端位置和差异，不自行推导或选一端。质疑可能误判，逐字对照图表单位、图例、式号和上下标。
只在引文错误时也用 replace，保留其他字段。图片结论附本次实发的 P 或 I。不得将模型的评论当成作者结果。
若夹带自行推演、算术复算、尺度分析、统计配对或补证，只保留作者原文明确给出的内容和必要条件。不得改换 origin 来规避。derived 仅限原文刊载的推导。直接引用准确分片和必要的整页。分开作者文字、图表和未解决的冲突。
按指定顺序只返回 {"items":[{"id":"U1.R1","action":"replace","claim":"...","condition":"...","origin":"measured","refs":["L7"],"reason":"..."}]}。
keep 和 hold 只填 id、action、refs、reason。origin 可取 """ + ", ".join(ORIGINS)

ACCEPT = """独立验收。当前提供的两种文本均可能有错。只按本次原文查验待验文本，不将疑问、说明和旧文当作论文证据。
逐项查验待验文本的材料、工况、数字和正负号、单位、来源类型、必要前提与证据编号。必须审查整句，逐条回应所列疑问。
核对其自身 refs 是否直接充分。不得靠未引的相邻段兜底。不得靠删数字、删限定或换组别消除问题。
supported 表示本句直接有据且质疑已消除。documented 表示原件确有冲突且本句已经忠实并列两端和位置。
错读、漏引、损失关键信息或未说明冲突用 reject。看不清或缺材料用 uncertain。保持客观，不自行证明或评判作者理论。
refs 只填待验文本自身的直接证据编号，图上事实须含实发图号。reason 说明核查结果。
即使记录了冲突，也不得接受读者新增的推导、计算或解读。自行计算与原件报告混写必须 reject。不得因数学上成立而认定为作者结论。裁图存在截断时必须核整页、图注及表头。逐一核对每个分片。
按指定顺序只返回 {"items":[{"id":"U1.R1","action":"supported","refs":["L7"],"reason":"..."}]}。"""


def _receipts(s, label, instruction, ids, material, available, images, audit):
    """Keep valid receipts and repair only missing, duplicated or malformed targets."""
    def request(expected):
        return (instruction.replace('"id":"U1.R1"', '"id":"'+expected[0]+'"')
                + "\n严格按此 ID 数组逐项返回，每个目标只返回一项，合并该目标的所有质疑："
                + canonical(expected) + "\n" + material)
    def repair(obj):
        good, seen = {}, set()
        if not isinstance(obj.get("items"),list):
            return None
        for row in obj["items"]:
            rid = row.get("id") if isinstance(row,dict) else None
            if rid not in ids:
                continue
            if rid in seen:
                good.pop(rid,None)
                continue
            seen.add(rid)
            try:
                _parse({"items":[row]},[rid],available,audit)
                good[rid]=row
            except ServiceError:
                continue
        missing=[rid for rid in ids if rid not in good]
        if missing:
            partial=s.request(request(missing)+"\n仅补交上列编号，材料中的其他编号不需要返回。",images)
            _parse(partial,missing,available,audit)
            good.update({r["id"]:r for r in partial["items"]})
        return {"items":[good[k] for k in ids]}
    return s.checked(label,request(ids),lambda obj:_parse(obj,ids,available,audit),images,repair=repair)


def _material(ids, issues, index, anchors, meta, figures):
    from .grounded import render, digest
    refs, rows = {}, []
    for rid in ids:
        r = index[rid]
        before = _view(r, index)
        related = [index[k] for k in r["cases"] + r["from_steps"]]
        questions = [v["detail"] for v in issues[rid]]
        rows.append(dict(id=rid, original=before, scope=r["scope"], questions=questions,
                         context=[{k:v for k,v in t.items() if k != "evidence_ids"} for t in related]))
        wanted = list(before["refs"])
        for q in issues[rid]:
            wanted.extend(q.get("verification", {}).get("refs", []))
            wanted.extend(REFERENCE.findall(q["detail"]))
        for ref in wanted:
            if ref in anchors and anchors[ref].get("readable", True):
                refs[ref] = None
                for page in anchors[ref].get("context_pages",[]):
                    if page in anchors and anchors[page].get("pdf_page") and anchors[page]["readable"]:
                        refs[page] = None
    # Include neighbouring complete MD lines, even when the old pointer was a split fragment.
    lines = {anchors[k]["md_line"] for k in refs if k.startswith("L")}
    text = {k:v["quote"] for k,v in anchors.items() if k.startswith("L") and
            any(abs(v["md_line"]-line) <= 3 for line in lines)}
    pages = [k for k in refs if k.startswith("P")]
    cuts = [k for k in refs if k.startswith("I")]
    images = render(meta["pdf_path"], [int(k[1:]) for k in pages]) if pages else []
    images += [dict(figures[int(k[1:])-1], label=f"[{k}]") for k in cuts]
    for k, im in zip(pages+cuts, images):
        if digest("data:"+im["mime"]+";base64,"+im["data"]) != anchors[k]["sha256"]:
            raise ServiceError("纠错前图像内容已改变，未采用建议。")
    return rows, text, pages + cuts, images


def _apply(row, value, index, records, anchors):
    # Keep all original IDs stable, including references shared by unaffected records.
    u = index[row["unit_id"]]
    ids = {index[k]["ref"]:k for k in u["evidence_ids"]}
    for ref in value["refs"]:
        if ref not in ids:
            eid = f"{u['id']}.E{len(u['evidence_ids'])+1}"
            label = {"L":"MD ", "I":"Markdown image ", "P":"PDF page "}[ref[0]]
            ev = dict(kind="evidence", id=eid, unit_id=u["id"], locator=label+ref[1:],
                      ref=ref, scope=ref, **anchors[ref])
            records.append(ev)
            index[eid] = ev
            ids[ref] = eid
            u["evidence_ids"].append(eid)
    row.update({k:value[k] for k in FIELDS}, evidence_ids=[ids[k] for k in value["refs"]])


def _judge(before, proposed, check):
    if not check:
        return "held", "block"
    refs = set(proposed["refs"])
    visual = {k for k in refs if k.startswith(("P", "I"))}
    if (check["action"] not in ("supported", "documented")
            or not set(check["refs"]) <= refs or not check["refs"]
            or (visual and not visual.intersection(check["refs"]))
            or (before["origin"] == "figure_estimate" and not visual)
            or (proposed["origin"] == "figure_estimate" and not visual)):
        return "held", "block"
    state = "retained" if before == proposed else "corrected"
    return state, "warning" if check["action"] == "documented" else "info"


def _supplement(s, audit, checks, text, visual, images):
    """A receipt mentioning other sources is not an approval. Re-read just the proposed union."""
    extra, changes = [], {}
    for item in audit:
        rid, candidate = item["id"], item["candidate"]
        check = checks[rid]
        more = [k for k in check["refs"] if k not in candidate["refs"]]
        if not more or check["action"] not in ("supported","documented"):
            continue
        expanded = dict(candidate, refs=candidate["refs"]+more)
        changes[rid] = expanded
        extra.append(dict(item, candidate=expanded, added=more))
    if not extra:
        return {}
    allowed = {ref for obj in extra for ref in obj["candidate"]["refs"]}
    excerpt = {k:v for k,v in text.items() if k in allowed}
    media = [(k,im) for k,im in zip(visual,images) if k in allowed]
    prompt = ("\n本次只核验补引。每个 added 都要指出它具体支持什么。若只是关联、同页、无关组别、"
              "模型自行推导或资料未载明的分析，必须 reject。出现新的理论论证、改写作者公式或补充未报告数字也要 reject。"
              "通过时 refs 列出所有必要新增编号。不得借用其他成果的证据。\n"
              + canonical(extra) + "\n材料\n" + canonical(excerpt) + "\n附图\n" + canonical([k for k,_ in media]))
    receipts = _receipts(s,"补引后再验收 · "+", ".join(changes),ACCEPT,list(changes),
                         prompt,allowed,[im for _,im in media],True)
    for item in extra:
        rid = item["id"]
        if not set(item["added"]) <= set(receipts[rid]["refs"]):
            receipts[rid]["incomplete"] = True
    return {rid:(value,receipts[rid]) for rid,value in changes.items()}


def _batch(s, ids, issues, index, records, anchors, meta, figures):
    entries, text, visual, images = _material(ids, issues, index, anchors, meta, figures)
    if len(images) > 6 and len(ids) > 1:
        for rid in ids:
            _batch(s, [rid], issues, index, records, anchors, meta, figures)
        return
    available = set(text).union(visual)
    if not available:
        raise ServiceError("没有可核验的原始材料。")
    source = "\n材料\n" + canonical(text) + "\n附图\n" + canonical(visual)
    diagnostic = {k:[q.get("verification", {}) for q in issues[k]] for k in ids}
    prompt = "\n成果\n" + canonical(entries) + "\n回查线索\n" + canonical(diagnostic) + source
    proposals = _receipts(s,"逐条纠错 · "+", ".join(ids),PROPOSE,ids,prompt,available,images,False)
    candidates = {}
    audit = []
    for item in entries:
        rid = item["id"]
        proposal = proposals[rid]
        if proposal["action"] == "hold":
            continue
        candidate = ({k:proposal[k] for k in (*FIELDS, "refs")} if proposal["action"] == "replace"
                     else item["original"])
        candidates[rid] = candidate
        audit.append(dict(item, candidate=candidate))
    checks = {}
    if audit:
        checks = _receipts(s,"独立验收 · "+", ".join(candidates),ACCEPT,list(candidates),
                           "\n待验文本\n"+canonical(audit)+source,available,images,True)
    expanded = {}
    try:
        expanded = _supplement(s, audit, checks, text, visual, images)
    except (ValueError, ServiceError) as exc:
        if isinstance(exc, ServiceError) and (exc.auth or exc.retryable or exc.code=="billing"):
            raise
        s.log("补引回执不完整，仅保留已通过原验收的成果。")
    pending = {}
    for rid,value in candidates.items():
        if (attribution.suspect(value) or attribution.suspect(index[rid])
                or any(q.get("detected")=="attribution" or q.get("verification",{}).get("status")=="analysis"
                       for q in issues[rid])):
            pending[rid] = expanded[rid][0] if rid in expanded else value
    proofs = attribution.examine(s,pending,anchors)
    for item in entries:
        rid = item["id"]
        before = item["original"]
        change = candidates.get(rid, before)
        check = checks.get(rid)
        if rid in expanded:
            change, check = expanded[rid]
            if check["action"] in ("supported","documented") and not check.get("incomplete"):
                # First receipt covers the old sources. A supplement may list only the additions.
                check = dict(check, added_receipt=check["refs"],
                             refs=list(dict.fromkeys(checks[rid]["refs"]+check["refs"])))
                if checks[rid]["action"] == "documented":
                    check["action"] = "documented"
        state, severity = _judge(before, change, check)
        if check and check.get("incomplete"):
            state, severity = "held", "block"
        proof = proofs.get(rid)
        if proof and not attribution.cleared(proof):
            state, severity = "held", "block"
        if state!="held" and proof:
            index[rid]["attribution"]=proof
        if state=="held" and attribution.suspect(before):
            index[rid]["attribution"]=dict(basis="unverified",reason="原句仍有疑点，禁止当作已证实成果。")
        if state == "corrected":
            _apply(index[rid], change, index, records, anchors)
        info = dict(state=state, severity=severity, before=before, proposal=proposals[rid], audit=check,
                    inspected=visual)
        if rid in expanded:
            info.update(initial_audit=checks[rid], expanded_refs=change["refs"])
        if proof:
            info["attribution"]=proof
        for q in issues[rid]:
            q["decision"] = info


EDITABLE = {
    "paper":("one_line","keywords","objectives","background","theory","conclusion"),
    "study":("title","terms","research_method","research_logic","research_object","research_content",
             "innovation","highlight","limitations"),
    "step":("input","action","output","repeat","requires_if"),
    "case":("group","sample","control","varied","fixed","unknown"),
    "context":("text",),
}


def apply_edits(fields, edits):
    """Only accept exact, unique, disjoint substitutions within existing fields."""
    import copy
    revised = copy.deepcopy(fields)
    replacements = defaultdict(list)
    for edit in edits:
        field, old, new = (_field(edit, k) for k in ("field","old","new"))
        if field not in fields or old == new:
            raise ServiceError("须指定有变化的可编辑原字段。")
        value = fields[field]
        if isinstance(value, list):
            if value.count(old) != 1 or revised[field][value.index(old)] != old:
                raise ServiceError("术语未精确定位或重复修改。")
            revised[field][value.index(old)] = new
        else:
            if value.count(old) != 1:
                raise ServiceError("原文片段必须逐字匹配且只出现一次。")
            i = value.index(old)
            replacements[field].append((i,i+len(old),new))
    for field, moves in replacements.items():
        end = len(fields[field])
        for i,j,new in sorted(moves,reverse=True):
            if j > end:
                raise ServiceError("修改片段相互重叠。")
            revised[field] = revised[field][:i]+new+revised[field][j:]
            end = i
    return revised


def _other_fields(s, index, records, anchors, meta, figures):
    groups = defaultdict(list)
    for row in records:
        if row["kind"]=="issue" and index[row["target"]]["kind"] in EDITABLE:
            groups[row["target"]].append(row)
    for rid, group in groups.items():
        target = index[rid]
        fields = {k:target[k] for k in EDITABLE[target["kind"]] if target.get(k)}
        # Scope the sources to the allegations, not all anchors belonging to the parent study.
        stub = dict(claim="",condition="",origin="",cases=[],from_steps=[],scope="study",
                    evidence_ids=target.get("evidence_ids",[]) if target["kind"]!="study" else [])
        _, text, visual, images = _material([rid], groups, {**index,rid:stub}, anchors, meta, figures)
        available = set(text).union(visual)
        if not available or len(images)>6:
            continue
        source = "\n原文\n"+canonical(text)+"\n附图\n"+canonical(visual)
        entry = dict(id=rid,original=fields,questions=[q["detail"] for q in group])
        def parse(obj):
            action = _field(obj,"action")
            if action not in ("replace","keep","hold"):
                raise ServiceError("未按要求判断。")
            refs, edits = _refs(obj,available), _array(obj,"edits",empty=True)
            if bool(edits)!=(action=="replace") or (action!="hold" and not refs):
                raise ServiceError("缺少证据或替换片段。")
            changes = [{k:_field(e,k) for k in ("field","old","new")} for e in edits]
            revised = apply_edits(fields,changes)
            return dict(action=action,reason=_field(obj,"reason"),edits=changes,refs=refs),revised
        prompt = """纠正概览或步骤中的局部错误。对所有质疑只看所给原件。研究预测与实测分开，保留限制。
仅做最小必要修改，old 必须逐字摘录当前字段中唯一的短片段，不能相互重叠，术语列表须替换整条术语。
不改与质疑无关的文字。全部准确用 keep，证据不足用 hold，两者 edits 为空。禁止自行推导。
只返回 {"action":"replace","reason":"...","refs":["L1"],"edits":[{"field":"conclusion","old":"片段","new":"核实后的片段"}]}。
""" + canonical(entry)+source
        d = dict(state="held",severity="block",inspected=visual)
        try:
            proposal, revised = s.checked("核对概览与步骤 · "+rid,prompt,parse,images)
            d.update(proposal=proposal)
            if proposal["action"]!="hold":
                item = dict(entry,candidate=dict(fields=revised, refs=proposal["refs"]))
                query = "\n这里只验收受质疑和实际改动的局部，不评价无关的其他内容。须在同一 reason 内逐条说明。\n"+canonical(item)+source
                check = _receipts(s,"验收局部修订 · "+rid,ACCEPT,[rid],query,available,images,True)[rid]
                d["audit"] = check
                if (check["action"] in ("supported","documented") and set(check["refs"])<=set(proposal["refs"])
                        and not any(attribution.OWN.search(e["new"]) for e in proposal["edits"])):
                    d.update(state="corrected" if fields!=revised else "retained",
                             severity="warning" if check["action"]=="documented" else "info")
                    target.update(revised)
        except (ValueError,ServiceError) as exc:
            if isinstance(exc,ServiceError) and (exc.auth or exc.retryable or exc.code=="billing"):
                raise
            d["error"] = type(exc).__name__
        for q in group:
            q["decision"] = d


def refine(s, records, anchors, meta, figures, selected=None):
    """Group duplicate allegations by target, and never include an unflagged result in a patch."""
    index = {r["id"]:r for r in records}
    issues = defaultdict(list)
    for q in records:
        if (q["kind"] == "issue" and index[q["target"]]["kind"] == "result"
                and (selected is None or q["target"] in selected)):
            issues[q["target"]].append(q)
    start = s.usage["calls"]
    for pos in range(0, len(issues), 3):
        ids = list(issues)[pos:pos+3]
        try:
            _batch(s, ids, issues, index, records, anchors, meta, figures)
        except (ValueError, ServiceError) as exc:
            # A failed local correction is never a licence to accept or lose an entire paper.
            if isinstance(exc, ServiceError) and (exc.auth or exc.retryable or exc.code=="billing"):
                raise
            s.log("未能完成本批纠错，保留原句并阻止写回 · " + ", ".join(ids))
            for rid in ids:
                for q in issues[rid]:
                    if not q.get("decision"):
                        q["decision"] = dict(state="held",severity="block",error=type(exc).__name__)
    decisions = [group[0]["decision"] for group in issues.values()]
    if selected is None:
        _other_fields(s, index, records, anchors, meta, figures)
    s.usage.update(targets=len(issues), correction_calls=s.usage["calls"]-start,
                   **{key:sum(d["state"] == key for d in decisions) for key in (*CLOSED,"held")})
    active = [q for q in records if q["kind"] == "issue"]
    for q in active:
        q["severity"] = level(q)
    s.usage["blocking"] = sum(q["severity"] == "block" for q in active)
    for r in records:
        if r["kind"] != "result":
            continue
        deps = {"P",r["unit_id"],r["id"],*r["cases"],*r["from_steps"],*r["evidence_ids"]}
        deps.update(index[k]["ref"] for k in r["evidence_ids"])
        states = {q["severity"] for q in active if q["target"] in deps}
        if selected is None or r["id"] in selected:
            r["review"] = ("pending" if "block" in states else "source_conflict" if "warning" in states
                           else "rechecked" if any(q["target"] == r["id"] for q in active) else "model_checked")


def reopen(s, baseline, meta, markdown, lang, selected=None, note=""):
    """Re-evaluate selected facts on a copy. All unaffected facts keep their original data."""
    import copy
    from .grounded import passages, digest, blocked
    from .study_summary import project
    from .summary import extract_figures
    source = baseline[0]
    for key in ("markdown_sha256", "pdf_sha256", "markdown_key", "pdf_key"):
        if (source.get(key) or "") != (meta.get(key) or ""):
            raise ServiceError("原件标识变化，请重新总结。")
    if source.get("item_key") != meta.get("key"):
        raise ServiceError("摘要与论文不匹配。")
    if file_digest(markdown) != source.get("markdown_sha256") or (
            source.get("pdf_sha256") and file_digest(meta["pdf_path"]) != source["pdf_sha256"]):
        raise ServiceError("原件内容发生变化，未复用。")
    records = copy.deepcopy(baseline[1:])
    for row in records:
        if row["kind"]=="study" and "original_terms" in row:
            row["terms"] = row.pop("original_terms")
        row.pop("search_aliases",None)
    text_only = source.get("coverage")=="index_text"
    text, figures = extract_figures(markdown.read_text(encoding="utf-8-sig"), lang, 0 if text_only else None,
                                    markdown.parent, detailed=True)
    anchors = passages(text)
    for row in records:
        if row["kind"] == "image":
            anchor = {k:row[k] for k in ("sha256", "image", "pdf_page", "readable")}
            if row["image"]:
                im = figures[row["image"]-1]
                if digest("data:"+im["mime"]+";base64,"+im["data"]) != anchor["sha256"]:
                    raise ServiceError("切图内容改变，未复用。")
                if row.get("context_pages"):
                    anchor["context_pages"]=row["context_pages"]
            anchors[row["id"]] = dict(**anchor, quote="", md_line=None,
                                     anchor="image" if row["image"] else "pdf_page")
    for row in records:
        if row["kind"] == "evidence" and (
                row.get("ref") not in anchors or anchors[row["ref"]]["sha256"] != row.get("sha256")):
            raise ServiceError("原证据无法复现，请重新总结。")
    if selected is not None:
        valid = {r["id"] for r in records if r["kind"] == "result"}
        if not selected or not set(selected) <= valid or not note.strip():
            raise ServiceError("请提供有效的纠错对象和核查要求。")
        if any(k not in anchors or not anchors[k].get("readable", True) for k in REFERENCE.findall(note)):
            raise ServiceError("补充的证据编号不存在或未读，请核对后再验收。")
        n = sum(r["kind"] == "issue" for r in records)
        for i, rid in enumerate(selected, n+1):
            records.append(dict(kind="issue", id=f"Q{i}", target=rid, level="error",
                                detail=note.strip(), detected="reviewer"))
        for row in records:
            if row["kind"] == "issue" and row["target"] in selected and row.get("decision"):
                row.setdefault("history", []).append(row.pop("decision"))
    refine(s, records, anchors, meta, figures, selected)
    inventory=copy.deepcopy(source.get("visual_inventory"))
    if inventory and "visual_alerts" in inventory:
        from .visual_links import align
        align(records,inventory,anchors)
    card = project(records, lang, meta, passes=source["passes"], coverage=source["coverage"],
                   segments=source["segments"],inventory=inventory)
    card["records"][0].update(parent_revision=source["revision_id"],
                             pdf_total=source.get("pdf_total"),pdf_pages=source.get("pdf_pages"),
                             review="pending" if blocked(records) else (
                                 "index_only" if any(r.get("review")=="locator" for r in records) else "rechecked"),
                             corrected=len({q["target"] for q in records if
                                            q.get("decision",{}).get("state")=="corrected"}),
                             blocking=s.usage["blocking"])
    return card
