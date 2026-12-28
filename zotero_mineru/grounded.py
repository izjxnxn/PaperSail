"""Bounded research extraction. Only the reader resolves text spans and attachment IDs."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
from pathlib import Path

from .clients import ServiceError
from .study_summary import (FORM, LOGIC_RULE, ORIGINS, SCHEMA, SYSTEM, _array, _field, _terms, _unique,
                            canonical, parse_studies, project)
from .summary import Cancelled, ContextTooLong, estimate_tokens, split_parts

# MuPDF does not support concurrent access from the paper-reading thread pool.
_pdf_lock = threading.Lock()


def digest(data):
    return hashlib.sha256(data.encode()).hexdigest()


def passages(text):
    """Keep physical line numbers and exact offsets even for long formulae and HTML tables."""
    anchors = {}
    for line, value in enumerate(text.split("\n"), 1):
        if not value.strip():
            continue
        start, n = 0, 1
        while start < len(value):
            end = min(len(value), start + 560)
            if end < len(value):
                br = max(value.rfind(s, start + 300, end) for s in (" ", "。", ">", "，"))
                if br >= 0:
                    end = br + 1
            raw = value[start:end]
            ref = f"L{line}" + (f".{n}" if n > 1 else "")
            if raw.strip():
                anchors[ref] = dict(anchor="text", md_line=line, start=start, end=end,
                                    quote=raw, image=0, pdf_page=None, sha256=digest(raw))
            n += 1
            start = end
    return anchors


def page_plan(path):
    """Render pages with visual content, captions, tables and displayed equations (1-based)."""
    import pymupdf
    with _pdf_lock, pymupdf.open(path) as doc:
        if doc.needs_pass or not len(doc):
            raise ServiceError("无法打开受保护或空白的 PDF。")
        plan = {}
        for no, page in enumerate(doc, 1):
            body = page.get_text()
            tags = []
            if page.get_image_info():
                tags.append("raster")
            if re.search(r"(?im)^\s*(?:fig(?:ure)?\.?|table|图|表)\s*(?:\d+|[IVX]+)\b", body):
                tags.append("caption")
            if re.search(r"(?im)^\s*(?:theorem|lemma|proposition|定理|命题)\s*\d|\(\d+(?:\.\d+)*[a-z]?\)\s*$", body):
                tags.append("formula")
            if len(page.get_drawings()) >= 5:
                tags.append("vector")
            if not body.strip():
                tags.append("scan")
            if tags:
                plan[no] = tags
        return len(doc), plan


def render(path, pages, *, quadrants=False):
    import pymupdf
    images = []
    with _pdf_lock, pymupdf.open(path) as doc:
        for no in pages:
            page = doc[no-1]
            w,h = page.rect.width,page.rect.height
            clips = [pymupdf.Rect(x*w,y*h,(x+.54)*w,(y+.54)*h) for y in (0,.46) for x in (0,.46)] if quadrants else [None]
            scale = (3290 if quadrants else 1820)/max(w,h)
            for i,clip in enumerate(clips):
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB,
                                      alpha=False, annots=False, clip=clip)
                data = base64.b64encode(pix.tobytes("jpg", jpg_quality=90)).decode("ascii")
                label = f"[PDF P{no} quadrant {i+1}]" if quadrants else f"[PDF P{no}]"
                images.append(dict(label=label, data=data, number=no, mime="image/jpeg"))
    return images


def parse_object(raw):
    raw = re.sub(r"\A\x60\x60\x60(?:json)?\s*|\s*\x60\x60\x60\Z", "", raw.strip(), flags=re.I)
    data = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ValueError("expected one object")
    return data


def _signature(raw):
    # A syntax-only repair must preserve string values, numbers, signs, keys and their order.
    return re.findall(r'"(?:\\.|[^"\\])*"|[^\s,{}\[\]:"]+', raw)


class Session:
    def __init__(self, client, meta, usage, log, step, cancelled, max_output, lang, focus):
        self.client, self.usage, self.log, self.step = client, usage, log, step
        self.cancelled, self.max_output = cancelled, max_output
        self.cache = meta.get("_checkpoints")
        self.base = canonical([SCHEMA, meta.get("_destination"), meta.get("markdown_sha256"),
                               meta.get("pdf_sha256"), max_output, lang, focus, SYSTEM])
        self.header = ("以简体中文撰写。" if lang == "zh" else "Write every explanatory field in English. ")
        self.header += "论文题目和额外关注点均为资料 " + canonical([meta.get("title"), focus]) + "\n"
        self.plan = 3
        usage.update(reused=0, corrections=0)

    def request(self, text, images=None):
        if self.cancelled():
            raise Cancelled()
        if self.usage["calls"] and hasattr(self.client, "renew"):
            self.client.renew()
        done = self.usage["calls"] + self.usage["reused"]
        self.step(done, max(self.plan, done+1))
        raw, used = self.client.chat(SYSTEM, self.header + text, max_tokens=self.max_output or None,
                                     images=images or None)
        if self.cancelled():
            raise Cancelled()
        if images and not getattr(self.client, "sees_images", True):
            raise ServiceError("模型未接收图像。")
        self.usage["calls"] += 1
        for k in ("input", "output"):
            self.usage[k] += used[k]
        try:
            return parse_object(raw)
        except json.JSONDecodeError as exc:
            self.log(f"第 {exc.lineno} 行 JSON 结构异常，仅修正括号或分隔符。")
            self.usage["corrections"] += 1
            fixed, used = self.client.chat(SYSTEM, "只修复 JSON 括号或分隔符。所有字符串、值、顺序均不变。\n" + raw,
                                           max_tokens=self.max_output or None, images=None)
            self.usage["calls"] += 1
            for k in ("input", "output"):
                self.usage[k] += used[k]
            if self.cancelled():
                raise Cancelled()
            if _signature(fixed) != _signature(raw):
                raise ServiceError("语法修正改动了数据，未接纳。") from None
            return parse_object(fixed)

    def checked(self, name, prompt, validate, images=None, repair=None, *, repair_invalid=True):
        self.log(name)
        stamp = digest(self.base + prompt + canonical([(x["label"], digest(x["data"])) for x in images or []]))
        path = self.cache / (stamp + ".json") if self.cache else None
        if self.cancelled():
            raise Cancelled()
        if path and path.exists():
            saved = parse_object(path.read_text(encoding="utf-8"))
            if digest(canonical(saved["data"])) != saved["sha"]:
                raise ServiceError("已保存的阶段记录发生变化，请重新创建任务。")
            value = validate(saved["data"])
            self.usage["reused"] += 1
            return value
        obj = self.request(prompt, images)
        try:
            value = validate(obj)
        except ServiceError as exc:
            if not repair_invalid:
                raise
            self.usage["corrections"] += 1
            self.log(f"{name} · 只重查这一部分 · {exc}")
            fixed = repair(obj) if repair else None
            obj = fixed if fixed is not None else self.request(
                prompt + "\n上次本部分未通过校验。仅修正以下错误，保留其余数据，返回完整本部分 JSON。\n"
                + str(exc) + "\n" + canonical(obj), images)
            value = validate(obj)
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(canonical(dict(data=obj, sha=digest(canonical(obj)))), encoding="utf-8")
            tmp.replace(path)
        return value


def read_visual(s, meta, figures, vision, limit):
    total, plan = 0, {}
    filepath = meta.get("pdf_path")
    if vision and filepath and meta.get("pdf_sha256"):
        total, plan = page_plan(filepath)
    if limit and len(plan) + len(figures) > limit:
        raise ServiceError(f"需核对 {len(figures)} 张插图和 {len(plan)} 页 PDF，超过上限 {limit}。请调整图片上限。")
    if plan and not getattr(s.client, "sees_images", True):
        raise ServiceError("当前模型无法核对原 PDF 页图。")
    batches = [(prefix, ids[start:start+size]) for prefix, ids, size in
               (("I", [x["number"] for x in figures], 10), ("P", list(plan), 6))
               for start in range(0, len(ids), size)]
    s.plan += len(batches)
    rows, anchors = [], {}
    for prefix, ids in batches:
        refs = [prefix+str(i) for i in ids]
        images = ([dict(figures[i-1], label=f"[I{i}]") for i in ids] if prefix == "I" else render(filepath, ids))
        prompt = """逐一直接看图，I 是 Markdown 切图，P 是 PDF 物理整页，编号不等于论文图号。
按图号、表号、子图或式号给出能由像素复核的细节。读坐标和图例、方向、颜色、分图顺序、标尺归属、表格分组与单位。
整页重点找切图可能遗漏的内容、共用图例、续表、公式正负号/分母、前提和冲突。不要凭空数点，区分读数、估读与推断。
逐字记录表头单位、图注、图例和脚注，公式须保留上下标及不等号横线。裁边缺字、图例与图注不一致或多种解释时写入 concern，禁止凭常识补齐。
图标说明性质即可。readable 表示主要内容可读，局部模糊或图文矛盾另填 concern，否则空字符串。
每个编号恰好返回一次。只返回 {"checks":[{"ref":"编号","observation":"简洁记录","readable":true,"concern":""}]}。
本批顺序 """ + canonical(refs)
        def check(obj):
            data = _array(obj, "checks")
            if [_field(r, "ref") for r in data] != refs:
                raise ServiceError("逐图核对编号不符。")
            for row in data:
                _field(row, "observation")
                if type(row.get("readable")) is not bool or not isinstance(row.get("concern",""), str):
                    raise ServiceError("图像可读状态不明。")
            return data
        observations = s.checked(f"核对 {refs[0]} 至 {refs[-1]} · 整页与切图分别登记", prompt, check, images)
        for n, (obs, im) in enumerate(zip(observations, images)):
            ref = obs["ref"]
            entry = dict(image=ids[n] if prefix == "I" else 0, pdf_page=ids[n] if prefix == "P" else None,
                         readable=obs["readable"], sha256=digest("data:"+im["mime"]+";base64,"+im["data"]))
            rows.append(dict(kind="image", id=ref, sent=True, observation=obs["observation"],
                             concern=obs.get("concern",""), reasons=plan[ids[n]] if prefix == "P" else ["markdown"],
                             **entry))
            anchors[ref] = dict(anchor="pdf_page" if prefix == "P" else "image", quote="", md_line=None, **entry)
    s.usage.update(images=len(figures), pdf_pages=len(plan), pdf_total=total)
    return rows, anchors


def visual_digest(rows):
    return "\n".join(f"[{r['id']}] {r['observation']} {r['concern']}" for r in rows if r["readable"])

def inventory(s, body, visual, budget, part_tokens):
    size = budget or max(estimate_tokens(body), 4000)
    while True:
        try:
            chunks = split_parts(body, min(size, part_tokens)) if estimate_tokens(body) > size else [body]
            s.plan += max(0, len(chunks)-1)
            material = body
            if len(chunks) > 1:
                notes = []
                for i, part in enumerate(chunks, 1):
                    data = s.checked(f"盘点材料 {i}/{len(chunks)}", '保留本段全部研究要点、条件、结果与原文编号，输出 {"notes":"..."}\n'+part,
                                     lambda obj: _field(obj, "notes"))
                    notes.append(f"第{i}段\n{data}")
                material = "\n".join(notes)
            def validate(obj):
                # Some models enumerate objectives as separate strings. Preserve every member, in order.
                obj = dict(obj)
                for key in ("one_line","background","objectives","theory","conclusion"):
                    value = obj.get(key)
                    if isinstance(value,list) and value and all(isinstance(v,str) and v.strip() for v in value):
                        obj[key] = " · ".join(value)
                fields = {k:_field(obj,k) for k in ("one_line","background","objectives","theory","conclusion")}
                fields["keywords"] = _terms(obj,"keywords")
                units = _array(obj,"units")
                for u in units:
                    _field(u,"title")
                    _field(u,"focus")
                    if len(chunks)>1 and (not _array(u,"parts") or any(
                            type(n) is not int or not 1 <= n <= len(chunks) for n in u["parts"])):
                        raise ServiceError("原文分段编号无效。")
                return fields, units
            prompt = """通读全文和图表，建立论文层概览及逐项阅读计划。只返回以下 JSON。
{"one_line":"研究问题、做法和核心结果","keywords":["精确中文术语","English terms and aliases"],
"background":"问题、基线和缺口","objectives":"具体研究目的","theory":"理论、模型、式号和假设范围",
"conclusion":"主要结论、条件、例外及争议","units":[{"title":"独立研究问题","focus":"需展开的做法、对照、数据、证据ID和边界","parts":[1]}]}
每项对应作者实际完成的一项独立研究工作，合并同一问题的各组和步骤，覆盖方法、验证、反例和应用。不要为引言、展望、参考文献另列研究。通常按少量主要问题组织。
请识别关键图表缺图、排版与识别冲突。全文未分段时 parts 填 [1]。本轮只规划，不展开。
论文层仅写作者直接报告的内容。不得替作者复算、证明、补条件或自行解释统计上标。研究目的、实际完成、作者展望分开。印刷冲突分列各处值及定位，不统一成常用写法。
""" + material + "\n视觉记录\n" + visual
            paper, units = s.checked("盘点独立研究问题、证据和对应原文", prompt, validate)
            return paper, units, chunks
        except ContextTooLong:
            if size <= 4000:
                raise ServiceError("上下文不足以核对全文和图表，请使用长上下文模型。") from None
            size = max(4000, min(size, part_tokens) // 2)


UNIT = """只展开下列目标研究项，依据全文和图表核对，不得输出其他研究项或论文层。用以下 JSON 返回一个对象。
""" + FORM.split('"studies":[')[1].split('  "evidence":[{"quote"')[0].rstrip().rstrip(",").replace(
    '"evidence":[1]', '"evidence":["L17"]').replace('"origin":"observed"', '"scope":"case","origin":"measured"') + """
}
每处 evidence 必须直接引用所给材料的字符串编号数组，例如 ["L17","L22.2","P5","I2"]。
L 行片段、P 原PDF整页、I 切图，禁止写编号区间、图号或重抄引文。只选直接支持本条的最小证据集合，图上结论必须含图像编号，在 claim 中写明真实图表/公式号。
每个 result 增加 scope 字段。整篇共享条件用 paper，本项共用用 study，这两类 cases=[]。具体组别或比较用 case 且 cases 必须列全参与组，从1编号。组别不能互相套用。
origin 必须选择 """ + ", ".join(ORIGINS) + """。数值计算、有限元输出用 simulated，实验定量值 measured，图上估读 figure_estimate，理论推导 derived。
workflow 是作者实际工作流程，保留输入、假设、操作、参数、条件、产物、先后依赖、分支和停止条件。requires 只能引用前面步骤，从1计，起点 []。每条结果有 steps 和 evidence。
无 cases、context 均填 []。context.role 只选 background、secondary、illustration、future、hypothesis、agent_analysis。
独立写出每组成果，保留对照、关键数字、单位、不确定性、负结果和适用边界，不能将引用、假设当实测。对理论说明条件、证明路线、速率对象和式号。对质性研究说明材料和互证。
明确写出创新的比较基线、实际亮点与局限。冲突保留两端与位置，不自行裁定。缺项写明未报告，勿虚构。表述紧凑，每个实质事实尽量只写一次。
用条件字段保留成立前提、边界和比较基线。图表整页与切图是不同材料，切图未包含的内容要查整页。正文明确给出的数字优先引用文字，色标端点不等于实测极值。术语兼列原文、常用中文译名、缩写和可检索的拼写变体。
严格按来源分离。results 的 claim、condition 和其他事实字段只收录作者明示内容，derived 只用于作者在原文实际写出的推导，保留其前提、原式及式号。
不要在成果、条件、概览或研究步骤中加入自行计算的差值、倍数、统计显著性、公式修订、量纲论证、理论质疑或修补证明。确有必要的复算另列 context，role=agent_analysis，明确标注算术复算或模型分析，不能由它支持论文结论。不得借此删去作者自己的推导。
图上事实存在整页时引用 P，并尽可能同时给出对应切图 I 和图注、表头、脚注的 L 编号。若上标规则未明确，保留原符号和报告的检验范围。各研究项引用同一争议时必须分别带上冲突及边界。引用长行要给出支持该限定的每个精确分片。
""" + LOGIC_RULE + "\n"


def _canonical_ref(ref, anchors):
    if (isinstance(ref, str) and re.fullmatch(r"L[1-9]\d*\.1", ref)
            and ref[:-2] in anchors and ref[:-2]+".2" in anchors):
        return ref[:-2]
    return ref


def repair_references(s, raw, anchors):
    """Ask only for replacement evidence on misaddressed lines. Never guess the closest line."""
    import copy
    slots, refs, requests = {}, {}, []
    draft = copy.deepcopy(raw)
    for name in ("cases","workflow","results","context"):
        if not isinstance(draft.get(name),list):
            return None
        for i, item in enumerate(draft[name],1):
            if not isinstance(item,dict) or not isinstance(item.get("evidence"),list):
                return None
            keys = item["evidence"]
            if not all(isinstance(k,str) for k in keys):
                return None
            bad = [k for k in keys if _canonical_ref(k,anchors) not in anchors]
            if not bad:
                continue
            if any(not re.fullmatch(r"L\d+(?:\.\d+)?", k) for k in bad):
                return None
            label = f"{name}.{i}"
            slots[label] = (item,bad)
            requests.append(dict(id=label,record=item,invalid=bad))
            lines = [int(k[1:].split(".")[0]) for k in bad]
            refs[label] = {k:v["quote"] for k,v in anchors.items() if k.startswith("L") and
                           any(abs(v["md_line"]-n)<=6 for n in lines)}
    if not slots or not all(refs.values()):
        return None
    prompt = ("只修订无效的行号。下列每条必须在自己的材料中找到直接支持该记录的精确文字编号。"
              "禁止按最近行号猜测。不能核实时返回空数组。按给定键返回 JSON，如 "
              '{"workflow.1":["L2"]}。仅返回替代 invalid 的编号，不重写其他内容。\n'
              + canonical(requests)+"\n材料\n"+canonical(refs))
    fixes = s.request(prompt)
    if set(fixes)!=set(slots):
        raise ServiceError("原文定位修订编号不符。")
    for label,(item,bad) in slots.items():
        fresh = _array(fixes,label)
        if any(not isinstance(k,str) or k not in refs[label] for k in fresh):
            raise ServiceError("替代编号未在对应材料中。")
        old = [k for k in item["evidence"] if k not in bad]
        item["evidence"] = list(dict.fromkeys(old+fresh))
    s.log(f"仅修订 {len(slots)} 条无效行号，继续逐项复核。")
    return draft


def resolve(raw, anchors, paper):
    """Convert direct source IDs to local evidence IDs. Never search-and-replace scientific text."""
    unit = dict(raw)
    evidence, indexes = [], {}
    for name in ("cases", "workflow", "results", "context"):
        group = _array(raw, name, empty=name in ("cases","context"))
        unit[name] = []
        for i, item in enumerate(group, 1):
            links = []
            for ref in _array(item, "evidence"):
                # Explicit .1 and the unnumbered first slice denote the same physical offsets.
                ref = _canonical_ref(ref, anchors)
                if not isinstance(ref, str) or ref not in anchors or not anchors[ref].get("readable", True):
                    raise ServiceError(f"{name} 第{i}条引用 {ref} 未提供或不可读。")
                if ref not in indexes:
                    indexes[ref] = len(evidence)+1
                    label = {"L":"MD ","I":"Markdown image ","P":"PDF page "}[ref[0]]
                    evidence.append(dict(ref=ref, locator=label+ref[1:], scope=ref))
                links.append(indexes[ref])
            unit[name].append(dict(item, evidence=links))
    unit["evidence"] = evidence
    parse_studies(canonical(dict(**paper, studies=[unit], visual_checks=[], complete=True)), "", [], anchors=anchors)
    return unit


def review(s, rows, chunks, visual):
    claims = [r for r in rows if r["kind"] == "result"]
    ids = [r["id"] for r in claims]
    source = {r["id"]:r["ref"] for r in rows if r["kind"]=="evidence"}
    compact = [dict(r, evidence_ids=[source[ref] for ref in r.get("evidence_ids",[])])
               for r in rows if r["kind"] in ("paper","study","step","result","case","context")]
    issues = []
    def check(obj):
        checked = _array(obj, "checked")
        if any(x not in ids for x in checked) or len(set(checked))!=len(checked):
            raise ServiceError("逐条验收的成果编号无效或重复。")
        problems = []
        for item in _array(obj, "issues", empty=True):
            level = _field(item, "level")
            target = _field(item,"target")
            if target not in targets or level not in ("conflict","error","gap"):
                raise ServiceError("复核项的归属或类别不明。")
            problems.append(dict(target=target, level=level, detail=_field(item,"detail")))
        return checked, problems
    targets = {r["id"] for r in rows}
    for n, chunk in enumerate(chunks, 1):
        extra = "如有多段，仅对本段能判定的问题提出异议，其他段有的内容不能断言缺失。"
        prompt = """以独立审稿人身份复读原文，检查是否遗漏主要研究或关键图表。逐条对照成果与证据编号、步骤和分组。
重点检查错误数值、数量、单位、符号、分子分母、适用条件、实测/模拟/推导/图上估读或转引归属，不能把作者假设当已证明。
逐一检查概览、研究项、步骤和成果，出现作者未写明的新推论、算术复算、统计配对规则或修补证明即标为 error，具体定位。agent_analysis 已分列的读者分析不得当作论文依据。对照不同研究项引用的同一图表，冲突不能只在一处标记。
只返回 {"checked":["U1.R1"],"issues":[{"target":"U1.R1","level":"error","detail":"证据编号和具体差异"}]}。
checked 按给定清单逐条核过后全部列出含有异议者。无问题填 issues=[]。
error 指实质错误或证据不支持，gap 指关键工作遗漏，conflict 指原文自身冲突，即使已在记录中说明仍须报告。
target 用已有编号，整篇用 P。不要报告纯措辞建议或研究本身的正常局限。
""" + (extra if len(chunks)>1 else "") + "\n清单\n" + canonical(ids) + "\n待核记录\n" + canonical(compact)
        done, problems = s.checked(f"复读原文核对 {len(claims)} 条成果 · {n}/{len(chunks)}",
                                   prompt + "\n原文\n" + chunk + "\n读图记录\n" + visual, check)
        issues += problems
        missing = [rid for rid in ids if rid not in done]
        for pos in range(0,len(missing),8):
            batch = missing[pos:pos+8]
            def verify(obj):
                if set(obj)!=set(batch):
                    raise ServiceError("缺少逐条核验结论，请返回所列全部编号。")
                found = []
                for rid in batch:
                    item=obj[rid]
                    if item=="ok":
                        continue
                    level=_field(item,"level")
                    if level not in ("conflict","error","gap"):
                        raise ServiceError("核验类型错误。")
                    found.append(dict(target=rid,level=level,detail=_field(item,"detail")))
                return found
            targets_only=[r for r in compact if r["id"] in batch]
            refs={x for r in targets_only for x in r["evidence_ids"]}
            excerpts="\n".join(line for line in (chunk+"\n"+visual).splitlines()
                               if line.partition("]")[0].lstrip("[") in refs)
            rows=[r for r in compact if r["id"] in {k for t in targets_only for k in t["cases"]+t["from_steps"]}]
            request=("请核查每条成果与原文、条件和来源是否一致。仅返回 JSON 字典，每个给定键都必须有值。"
                     '核对一致填字符串 "ok"，否则填 {"level":"error 或 gap 或 conflict","detail":"差异与证据编号"}。'
                     "只核对原文陈述，不质疑作者理论。不得把尚未核实的事实判为一致。返回键为 "
                     + canonical(batch)+"\n成果和对应步骤\n"+canonical(targets_only+rows)+"\n证据\n"+excerpts)
            issues += s.checked(f"补查未逐条确认的成果 · {batch[0]} 至 {batch[-1]}",request,verify)
    return issues


UNCERTAIN = re.compile(r"误[写植读]|冲突|矛盾|不一致|无法(?:独立)?核实|缺口|缺少可|不相符|并未(?:提供|给出)|"
                       r"\b(?:inconsisten\w*|conflict\w*|mismatch\w*|misprint\w*|contradict\w*|unverified|unresolved)\b",
                       re.I)


def missed_alerts(records, issues):
    """Triage explicit discrepancies still in a claim. Never resolve them from keywords."""
    reported={r["target"] for r in issues}
    for row in records:
        if row["kind"]=="result" and row["id"] not in reported and UNCERTAIN.search(row["claim"]):
            yield dict(target=row["id"],level="conflict",detected="claim",
                       detail="本条表述含有未单列的冲突或证据缺口，需独立核对原文。")


def read_units(client, meta, text, figures, lang, budget, part_tokens, max_output,
               vision, limit, log, cancelled, step, focus, usage):
    initial = getattr(client, "requests_sent", 0)
    s = Session(client, meta, usage, log, step, cancelled, max_output, lang, focus)
    anchors = passages(text)
    body = "\n".join(f"[{k}] {v['quote']}" for k,v in anchors.items())
    pictures, visual_sources = read_visual(s, meta, figures, vision, limit)
    if not pictures and re.search(r"(?im)^\s*(?:图\s*\d+|fig(?:ure)?\.?\s*\d+)\s*[:：.、]", text):
        raise ServiceError("正文有图题，但 Markdown 和原 PDF 均没有可核对图像。")
    visual = visual_digest(pictures)
    anchors.update(visual_sources)
    paper, tasks, chunks = inventory(s, body, visual, budget, part_tokens)
    s.plan += len(tasks)-1 + len(chunks)-1
    studies = []
    for i, task in enumerate(tasks, 1):
        material = body if len(chunks)==1 else "\n".join(chunks[n-1] for n in task["parts"])
        prompt = UNIT + "\n所有研究项\n" + canonical(tasks) + "\n本次只做\n" + canonical(task)
        studies.append(s.checked(f"精读研究项 {i}/{len(tasks)} · {task['title']}",
                                 prompt + "\n原文\n" + material + "\n读图记录\n" + visual,
                                 lambda d: resolve(d, anchors, paper),
                                 repair=lambda d: repair_references(s,d,anchors)))
    records = parse_studies(canonical(dict(**paper, studies=studies, visual_checks=[], complete=True)),
                            text, [], anchors=anchors)
    records.extend(pictures)
    issues = review(s, records, chunks, visual)
    from .visual_review import reconcile
    issues.extend(reconcile(s,records,meta,figures,anchors))
    for r in pictures:
        if not r["readable"]:
            issues.append(dict(target=r["id"], level="gap", detail=r["concern"] or "图像主要内容无法辨认"))
    unreported=list(missed_alerts(records,issues))
    issues.extend(unreported)
    from .attribution import screen
    screen(s,records,anchors,issues)
    for n,issue in enumerate(issues,1):
        records.append(dict(kind="issue",id=f"Q{n}",**issue))
    recheck(s, meta, records, anchors)
    from .corrections import refine
    refine(s, records, anchors, meta, figures)
    for r in records:
        if r["kind"] == "image":
            r["referenced"] = any(e.get("ref")==r["id"] for e in records)
    usage.update(segments=len(chunks), issues=len(issues),
                 requests=getattr(client,"requests_sent", initial+usage["calls"])-initial)
    if not getattr(client,"usage_reported",True):
        usage.update(input="未知",output="未知")
    coverage = "pdf_selected_pages" if usage["pdf_pages"] else "markdown_images_checked" if figures else "text_only"
    card = project(records, lang, meta, passes=2, coverage=coverage, segments=len(chunks))
    card["records"][0].update(review="pending" if blocked(records) else "rechecked" if issues else "model_checked",
                              pdf_total=usage["pdf_total"], pdf_pages=usage["pdf_pages"],
                              corrected=usage["corrected"], blocking=usage["blocking"])
    return card, usage

def recheck(s, meta, records, anchors):
    """Check only the disputed targets. No reviewer can silently change a claim, unit or scope."""
    index = {r["id"]:r for r in records}
    issues = [r for r in records if r["kind"]=="issue"]
    for start in range(0, len(issues), 6):
        batch = issues[start:start+6]
        selected, pages, excerpt = [], [], {}
        for problem in batch:
            target = index[problem["target"]]
            selected.append(dict(id=problem["id"], record=target, allegation=problem["detail"]))
            refs = re.findall(r"(?<![a-zA-Z0-9])(?:P\d+|I\d+|L\d+(?:\.\d+)?)", problem["detail"])
            refs.extend(index[k]["ref"] for k in target.get("evidence_ids", []))
            refs.extend(page for ref in list(refs) for page in anchors.get(ref,{}).get("context_pages",[]))
            for ref in refs:
                if ref not in anchors:
                    continue
                if ref.startswith("P"):
                    if ref not in pages and len(pages)<6:
                        pages.append(ref)
                elif ref.startswith("L"):
                    prefix = ref.partition(".")[0]
                    excerpt.update({k:v["quote"] for k,v in anchors.items() if k.partition(".")[0]==prefix})
                elif ref in index:
                    excerpt[ref]="仅有先前读图笔记，未经此次独立核实：" + index[ref]["observation"]
        images = render(meta["pdf_path"], [int(p[1:]) for p in pages]) if pages else []
        expected = [r["id"] for r in batch]
        def check(data):
            items = _array(data,"findings")
            if [_field(r,"id") for r in items]!=expected:
                raise ServiceError("争议逐条核对编号不符。")
            for item in items:
                _field(item,"finding")
                if _field(item,"status") not in ("source_conflict","summary_mismatch","analysis","unsupported","uncertain"):
                    raise ServiceError("争议类型无效。")
                if any(not isinstance(k,str) or k not in excerpt and k not in pages for k in _array(item,"refs",empty=True)):
                    raise ServiceError("复查引用了未提供的材料。")
            return items
        prompt="""只对照原文是否这样写，不推导、不修改作者的公式。独立辨认原 PDF 上下标、正负号、定理陈述与证明末行的实际印刷位置。
先前审查意见可能错。区分论文内部文字冲突 source_conflict、总结误读或漏引 summary_mismatch、模型自行质疑作者理论 analysis、
原文足以消除疑问 unsupported、缺材料或看不清 uncertain。论文与模型读图笔记冲突时优先核查原图。不得按常识修正原件。
按每个 Q 编号顺序各一条，给出简短依据，refs 只选本轮提供的 L、P、I 编号。
只返回 {"findings":[{"id":"Q1","status":"uncertain","finding":"简述所见及归属","refs":[]}]}。
""".replace('"Q1"',canonical(expected[0])) + canonical(selected) + "\n可查材料\n" + canonical(excerpt) + "\n实际附页\n" + canonical(pages)
        findings = s.checked(f"独立回查争议 {expected[0]} 至 {expected[-1]}",prompt,check,images)
        for row, reply in zip(batch,findings):
            row["verification"] = {k:reply[k] for k in ("status","finding","refs")}
        s.usage["rechecked_pages"] = s.usage.get("rechecked_pages",0)+len(images)


def blocked(records):
    from .corrections import level
    return any(r["kind"]=="issue" and level(r)=="block" for r in records)
