"""Complete discovery index. Evidence IDs locate the paper, they never prove entailment."""
from __future__ import annotations

from copy import deepcopy

from .attribution import OWN, suspect
from .clients import ServiceError
from .grounded import Session, SYSTEM, passages, resolve
from .index_plan import estimate, estimate_text, get_images, inventory, sections
from .study_summary import LOGIC_RULE, ORIGINS, _array, _field, _prose, _terms, canonical, parse_studies, project
from .summary import estimate_tokens, split_parts

INSTRUCTIONS = r"""你是严谨的科研文献分析专家。逐节通读全文、公式、图表和附录，撰写完整详细、连贯易懂的论文总结。
读者只读七栏正文（研究背景、研究目标、研究对象、研究方法、模型与理论、研究内容、研究结论）也能理解作者做了什么。
研究内容是正文重点，按独立科学问题展开。把围绕同一问题的准备、建模、分析、验证和解释串起来，不要拆成孤立小项。
每项 research_content 用多句相连的自然段详细展开，必要时以 \n\n 分段。先说明问题与切入点，再按真实顺序讲清作者
怎样操作、为什么这样比较、怎样利用前一步结果推进下一步、通过什么证据验证。把全部主要发现连同具体条件、比较对象、
组别、变化方向、关键数据和单位放回相应过程，解释这些结果怎样回答原问题，保留负结果、例外、失败和未验证的边界。
用具体主语和因果或先后关系，不要短句拼接、目录、提纲、箭头或编号流水账。必要处用原章节、图表、式号和定理号定位。
读者看不到 workflow、results 和 checks。它们只作附加索引，切勿把正文细节留在索引里。研究项、段落、步骤与发现均不限条数。
对象写明来源、规模、工况和对照。方法详写实际方案、仪器或软件和关键设置。模型与理论写清依据、假设、关键原式与符号、
参数来源、适用范围、和已有方法的区别。公式用 LaTeX 并按 JSON 转义反斜杠。理论模型和数值模型分别归类，区分原理与实现。
按学科选取适用信息。实验讲样本、控制变量和评价。模拟讲几何、边界、离散、求解、标定与验证。数学讲假设、命题、证明
路线、算法的初始化、更新、停止或收敛条件。综述讲选材与证据综合，文史讲材料、互证与论证。没有的模型填空字符串。
只写原文所述，区分作者解释与依据原文归纳的思路。禁止自行推导、换算、补证、判显著性、按色标猜数或把文献转引、设想、
未来工作写成本文发现。没有交代就明确指出。创新说明比较基线。结论综合回答研究目标，保留定量结果、适用条件与局限。
首次出现的术语尽量保留原文。terms 分列本文实际采用的对象、方法、模型的中文名、英文全称、同义写法和文中缩写。
索引按真实依赖列出全部实质步骤和所有主要发现。每条 claim 写完整判断和原文位置，不能跨工况拼接。每条索引可回查原文。
逐页识别图号、表号、各子图、续表和差异，按顺序简记实际可见信息。图文冲突并列并提示待核，不代作者裁决。
逐图比对原图图例、图注、表中代码对照和正文的对象、组别、方向与单位。冲突时 concern 并列双方原字和位置，
正文也要写明待核，不能当成确定发现。无冲突时 concern 为空字符串。算法框记录原文标题。没有研究图的页如实注明。
来自图表或算法框的步骤和结果，evidence 在文字行以外必须包含已读的相应 P 或 I 编号。续表按实际所用行列关联。
无关图片不要强行关联。无法辨认标记 readable=false。研究方法写明本项采用的方法原名及常用缩写。
""" + LOGIC_RULE + r"""
按末尾指定的检查清单返回 checks。sections 列已覆盖章节的标题行编号和对应研究项序号（从1起），不能覆盖就留空。
只返回一个 JSON 对象，严格使用以下键，每个键只写一次。所有正文栏均为字符串。logic_origin 不可省略。
{"one_line":"对象、方法、发现","keywords":["中文","English"],"background":"背景、既有工作与缺口","objectives":"所要解决的具体问题",
 "theory":"模型与理论的详细阐释或论证框架","conclusion":"主要结论、定量结果、例外和适用范围","studies":[
 {"title":"对象和具体问题","research_content":"完整详细的研究正文，讲清思路、实施过程、比较、结果和意义，按逻辑分段",
 "research_object":"对象、来源、参数、条件和对照","research_method":"实际方法、关键流程和具体设置",
 "research_logic":"难点、选择理由、如何验证","logic_origin":"author 或 synthesis 或 unknown 三选一",
 "theoretical_model":"本项理论模型名称、假设与核心关系，无则空串","numerical_model":"本项数值模型名称、离散及求解，无则空串",
 "terms":["中文","英文专名"],"innovation":"贡献和比较基线","highlight":"亮点","limitations":"局限与条件",
 "workflow":[{"input":"输入","action":"处理","output":"产物","requires":[],"evidence":["L1"]}],
 "results":[{"claim":"主要发现及原文位置","condition":"适用对象、组别和条件","origin":"observed","steps":[1],"evidence":["L2"]}]}],
 "sections":[{"ref":"L3","units":[1]}],
 "checks":[{"ref":"P1","observation":"按图号和子图分列可见内容与图例","readable":true,"concern":""}]}
requires 只列本研究项前序步骤序号，steps 列本项有关步骤序号，均从 1 起。logic_origin 限 author、synthesis、unknown。
每条 evidence 必含至少一个直接相关的已有文字编号 L（保留小数点后编号），可以附可读的图像编号。
P 是 PDF 物理页，I 是切图，均不等于图号。只对实际附图按顺序逐张填 checks，无图返回空列表。
origin 只能选 """ + ", ".join(k for k in ORIGINS if k not in ("secondary", "figure_estimate")) + "，derived 仅用于作者明示推导。"


def sample(items, cap):
    if len(items) <= cap:
        return items
    if cap == 1:
        return [items[len(items)//2]]
    return [items[round(i*(len(items)-1)/(cap-1))] for i in range(cap)]


def unpack(obj, text_anchors, refs, images):
    checks = _array(obj, "checks", empty=True)
    if [_field(r, "ref") for r in checks] != refs:
        raise ServiceError("图页记录与实际发送编号不一致。")
    anchors, pictures = dict(text_anchors), []
    for ref, im, check in zip(refs, images, checks):
        if type(check.get("readable")) is not bool:
            raise ServiceError("缺少图像可读标记。")
        page = ref.startswith("P")
        info = dict(image=0 if page else im["number"], pdf_page=im["number"] if page else None,
                    readable=check["readable"], sha256=im["sha256"])
        pictures.append(dict(kind="image", id=ref, sent=True, observation=_field(check,"observation"),
                             concern=check.get("concern","") or ("" if check["readable"] else "unreadable"), **info))
        anchors[ref] = dict(anchor="pdf_page" if page else "image", quote="", md_line=None, **info)
    paper = {k:_prose(obj,k) for k in ("one_line","background","objectives","theory","conclusion")}
    paper["keywords"] = _terms(obj,"keywords")
    studies = []
    for raw in _array(obj,"studies"):
        unit = dict(raw, cases=[], context=[])
        for item in _array(unit,"workflow") + _array(unit,"results"):
            if not any(isinstance(k,str) and k.startswith("L") for k in _array(item,"evidence")):
                raise ServiceError("请补充关联的原文 L 编号。")
        for item in unit["results"]:
            item.update(cases=[], scope="study")
        studies.append(resolve(unit, anchors, paper))
    records = parse_studies(canonical(dict(**paper, studies=studies, complete=True, visual_checks=[])),
                            "", [], anchors=anchors)
    for pic in pictures:
        pic["referenced"] = any(r.get("ref")==pic["id"] for r in records)
    records.extend(pictures)
    for r in list(records):
        if r["kind"] != "result":
            continue
        r.update(review="locator", verify_before_citation=True, high_risk=suspect(r))
        if r["origin"] in ("secondary","figure_estimate") or OWN.search(r["claim"]+" "+r["condition"]):
            reason = "转引、估读或模型自行分析，不能列为作者直接报告的成果。"
            r.update(review="pending", attribution=dict(basis="unverified", witnesses=[], reason=reason))
            records.append(dict(kind="issue", id="Q"+str(1+sum(t["kind"]=="issue" for t in records)),
                                target=r["id"], level="error", severity="block", detail=reason))
    return records


def read_index(client, meta, text, figures, lang, budget, part_tokens, max_output, vision,
               limit, log, cancelled, step, focus, usage):
    from .index_review import (MAX_BYTES, MAX_PICTURES, complete_checks, fill_sections,
                               groups, identifiers, observe, sync_narrative)
    initial = getattr(client, "requests_sent", 0)
    s = Session(client, meta, usage, log, step, cancelled, max_output, lang, focus)
    anchors = passages(text)
    body = "\n".join(f"[{k}] {v['quote']}" for k,v in anchors.items())
    opts = meta.get("_index",{})
    fill = opts.get("fill",True)
    plan = inventory(meta,text,figures,vision,opts.get("mode","all"),limit,usage["ignored"])
    refs = plan["selected"]
    outline = sections(anchors)
    total = plan["pdf_total"]
    usage.update(supplements=0, visual_batches=0)
    if refs and not getattr(client, "sees_images", True):
        raise ServiceError("当前模型无法看图。请换用视觉模型或明确关闭看图。")
    if vision and not refs and usage["ignored"]:
        raise ServiceError("没有找到可读图像。请检查原文附件或明确关闭看图。")
    forecast = estimate(body,plan,SYSTEM+s.header+INSTRUCTIONS+str(refs))
    usage["estimate"] = forecast
    flash = getattr(client,"provider","")=="deepseek" and getattr(client,"model","")=="deepseek-flash"
    if flash:
        log(estimate_text(forecast))
        if opts.get("fen") and forecast["high"]["peak"]*100>opts["fen"]:
            raise ServiceError("单轮高峰参考费用超过本篇预警线，未调用模型。请核对费用预估与设置。")
    elif refs:
        log(f"预计核对 {len(refs)} 个图页或切图。")
    if hasattr(client,"require_images"):
        client.require_images = bool(refs)
    ceiling = budget or (880000 if flash else 0)
    if ceiling and estimate_tokens(body) > ceiling:
        parts = split_parts(body, min(ceiling, part_tokens))
        s.plan = len(parts)+1
        notes = []
        for i, part in enumerate(parts, 1):
            notes.append(s.checked(f"检索摘录 {i}/{len(parts)}",
                         '按原文顺序详记本段对象、研究思路、方法、模型、假设、核心公式和参数、每个实质步骤、对照、全部主要发现、数值和单位、例外及条件。保持过程与结果的联系，逐条保留已有 L 编号和章节名。仅返回 {"notes":"..."}\n'+part,
                         lambda obj: _field(obj, "notes")))
        body = "\n".join(notes)
        segments = len(parts)
    else:
        s.plan = segments = 1
    titles = [[v["ref"],v["title"]] for v in outline]
    data = INSTRUCTIONS + "\n章节 "+canonical(titles)+"\n论文材料\n"+body
    # Hold at most one upload batch and the hashes of earlier batches. Never trim a tail.
    room = MAX_PICTURES if not ceiling else max(0,(ceiling-estimate_tokens(data))//1024)
    capacity = min(MAX_PICTURES,max(1,ceiling//1024)) if ceiling else MAX_PICTURES
    direct, images, reports = {}, {}, {}
    for batch in groups(get_images(plan,meta,figures,cancelled),capacity):
        usage["visual_batches"] += 1
        images.update(identifiers(batch))
        if (len(batch)==len(refs) and len(batch)<=room and
                len(data.encode())+sum(len(im["data"])+256 for im in batch.values())<=MAX_BYTES):
            direct = batch
        else:
            s.plan += 1
            obs = observe(s,batch)
            reports.update(complete_checks(s,batch,dict(checks=list(obs.values())),fill,meta))
    if reports:
        data += "\n已分批读取图片，仅据以下观察关联原图编号，不要重复生成其 checks。\n"+canonical(list(reports.values()))
    data += "\n本轮附图及 checks 顺序 "+canonical(list(direct))
    def validate(draft):
        return unpack(draft,anchors,refs,list(images.values()))

    def checked_draft(raw):
        # Save the original reply only after its references resolve. Never cache the
        # merged draft in place of the original image receipts.
        draft = deepcopy(raw)
        reports.update(complete_checks(s,direct,draft,fill,meta))
        draft["checks"] = [reports[r] for r in refs]
        return draft, validate(draft)

    obj,records = s.checked("详细连贯总结 · 撰写研究正文并标记方法、模型与发现",data,checked_draft,
                            list(direct.values()),repair_invalid=False)
    before_fill = usage["supplements"]
    links,positions = fill_sections(s,obj,outline,anchors,fill,min(ceiling or part_tokens,part_tokens),validate)
    if usage["supplements"]!=before_fill:
        records = validate(obj)
    gaps = [v["ref"] for v in links if not v["units"]]
    unread = [r for r in refs if not reports[r]["readable"]]
    missing = [r for r in refs if reports[r].get("concern")=="missing"]
    count = len(refs)-len(unread)
    plan["status"] = ("off" if not vision else "sampled" if plan["mode"]=="sample"
                      else "incomplete" if unread or plan["unavailable"] else "receipts_matched")
    plan.update(sections=links, unlinked=gaps, missing=missing, unreadable=unread, readable=count,
                received=len(refs)-len(missing), magnified={k:v["magnified"] for k,v in reports.items() if "magnified" in v})
    usage.update(readable=count, visual_selected=len(refs), missing=len(missing), unlinked=len(gaps))
    pages = sum(ref.startswith("P") for ref in refs)
    from .visual_links import align
    warnings = align(records,plan,anchors)
    sync_narrative(records,positions,lang)
    usage.update(visual_alerts=warnings, suggested_visuals=len(plan.get("suggested",[])))
    if warnings:
        log(f"图文有 {warnings} 处需核对，差异与定位已列在候选中。")
    issues = sum(r["kind"]=="issue" for r in records)
    incomplete = bool(unread or gaps or (vision and plan["unavailable"]))
    usage.update(segments=segments, issues=issues+int(incomplete)+warnings, blocking=issues, pdf_total=total, pdf_pages=pages,
                 images=len(images)-pages, ignored=usage["ignored"]+len(plan["entries"])-len(refs),
                 requests=getattr(client,"requests_sent",initial+usage["calls"])-initial)
    if not getattr(client,"usage_reported",True):
        usage.update(input="未知",output="未知")
    coverage = "index_"+dict(all="visual",sample="sample",off="text",pages="pages")[plan["mode"]]
    card = project(records,lang,meta,passes=1,coverage=coverage,segments=segments,inventory=plan)
    card["records"][0].update(review="pending" if usage["issues"] else "index_only", pdf_total=total,
                             pdf_pages=pages, corrected=0, blocking=issues)
    if flash and isinstance(usage["input"],int):
        from .index_plan import tariff
        hit = getattr(client,"cached_tokens",0)
        usage.update(cache_hit=hit,cache_unknown=getattr(client,"cache_unknown",False),
                     cost=tariff(usage["input"],usage["output"],hit))
    return card, usage
