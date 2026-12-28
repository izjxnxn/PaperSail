"""Separate source statements from the reader's calculations, including after review."""
from __future__ import annotations

import re
from .clients import ServiceError
from .study_summary import canonical, _field, _array

# Strong self-attribution is disallowed in a result even if the arithmetic happens to be true.
OWN = re.compile(
    r"(?:本(?:次|条|项|总结|记录|模型)|模型|据表值|按表值|自行|另行|独立)(?:的|作|做|进行|据此)?"
    r"(?:复算|重算|量纲核对|量纲分析|补证|另推|自行推导|推演|推算|补充推导|推论如下)|"
    r"(?:量纲核对|模型分析|自行推导|自行复算|非作者(?:原话|结论)|非原文(?:给出|报告|推导))\s*[:：]|"
    r"\b(?:agent|model|reviewer|our own)[ -](?:recalculation|inference|extrapolation|recomputation)\b", re.I)
RISK = re.compile(
    r"复算|重算|换算|推算|推导|补证|量纲|反推|代入|自行|推断|可得|可推出|相减|相除|之比|"
    r"显著|共享字母|上标字母|统计检验|因果|证明缺口|应改为|换言之|暗示|意味着|"
    r"\b(?:calculated|computed|recalculat\w*|deriv\w*|implies|inferred|significan\w*|causal\w*|"
    r"dimensionless|substitut\w*|ratio|extrapolat\w*)\b", re.I)
CONSTANT = re.compile(r"(?<![A-Za-z0-9.])(?:\d+\.\d+|\d{3,})(?!\d)")


def suspect(v):
    return v["origin"] == "derived" or bool(OWN.search(v["claim"]+" "+v["condition"])
                                            or RISK.search(v["claim"]+" "+v["condition"]))


def decide(value, receipt, anchors):
    """Verbatim witness must belong to THIS candidate. No vote overrides a failed check."""
    verdict = receipt["basis"]
    if OWN.search(value["claim"]+" "+value["condition"]):
        return "inference"
    if verdict not in ("reported", "author_derivation"):
        return verdict
    if value["origin"]=="derived" and verdict!="author_derivation":
        return "unverified"
    if verdict=="author_derivation":
        # Model certainty and a real quotation about inputs cannot establish new coefficients.
        source=" ".join(anchors[k]["quote"] for k in value["refs"] if k.startswith("L"))
        claim=re.sub(r"(?<![A-Za-z])[PLI]\d+(?:\.\d+)?","",value["claim"])
        if set(CONSTANT.findall(claim))-set(CONSTANT.findall(source)):
            return "unverified"
    if not receipt["witnesses"]:
        return "unverified"
    for witness in receipt["witnesses"]:
        key = witness["ref"]
        quote = witness["quote"].strip()
        if (key not in value["refs"] or key not in anchors or not key.startswith("L")
                or len(quote)<4 or quote not in anchors[key]["quote"]):
            return "unverified"
    return verdict


def cleared(receipt):
    return receipt["basis"] in ("reported","author_derivation")


def examine(s, candidates, anchors):
    """Blind attribution pass: no previous verdicts or proposed justifications are supplied."""
    checks = {}
    ids = list(candidates)
    for pos in range(0,len(ids),5):
        batch = ids[pos:pos+5]
        fields = {rid:candidates[rid] for rid in batch}
        refs = {k for v in fields.values() for k in v["refs"] if k.startswith("L")}
        source = {key:anchors[key]["quote"] for key in sorted(refs)}
        prompt = """只判定每条文字的归属。不要计算、证明、评论或修订。逐条拆看 claim 与 condition 中的每一断言。
每条只能看它自己 refs 中的 L 原文，P 和 I 只是位置。reported 表示文字、数据或冲突两端均原文明示。
author_derivation 仅指作者在文中写出的公式或推导，给出结论式所在原文短引。原件只提供输入或公式而后续步骤是读者补出的，用 inference。
新增差值、百分比和换算用 calculation。原话与新增分析混在一条用 mixed。证据不足或只能借用别条材料用 unverified。
“结论成立、算得对”不能证明作者写过。逐一核对式子常数、数字、因果和显著性。表注未说明字母对应规则，不能仅凭共享字母推断具体配对显著性。
每条用自己的 ID 作键。reported 或 author_derivation 必须给出支持关键断言的连续逐字原文短引，保留标记和空格，禁止翻译、拼接、加省略号，其他类别可给空 witnesses。reason 简述缺口，不自行补写推导。
只返回如下 JSON，键必须完全相同，basis 只用上述英文枚举。
""" + canonical({rid:dict(basis="...",witnesses=[dict(ref="L编号",quote="原文短引")],reason="...") for rid in batch})
        prompt += "\n待归属\n"+canonical(fields)+"\n原文\n"+canonical(source)

        def parse(obj):
            if set(obj)!=set(batch):
                raise ServiceError("请完整返回且只返回 "+canonical(batch))
            for rid in batch:
                item = obj[rid]
                if _field(item,"basis") not in ("reported","author_derivation","calculation","inference","mixed","unverified"):
                    raise ServiceError("未知归属。")
                _field(item,"reason")
                for witness in _array(item,"witnesses",empty=True):
                    _field(witness,"ref")
                    _field(witness,"quote")
            return obj

        try:
            result = s.checked("独立核对作者归属 · "+", ".join(batch),prompt,parse)
        except (ValueError,ServiceError) as exc:
            if isinstance(exc,ServiceError) and (exc.auth or exc.retryable or exc.code=="billing"):
                raise
            result = {k:dict(basis="unverified",reason="归属回执不完整。",witnesses=[]) for k in batch}
        for rid,item in result.items():
            basis = decide(fields[rid],item,anchors)
            reason = item["reason"]
            if item["basis"]!=basis:
                reason = ("含模型自行分析的标记。" if basis=="inference" else
                          "作者归属或原文短引未通过逐字定位。") + reason
            checks[rid]=dict(basis=basis,reason=reason,witnesses=item["witnesses"])
    return checks


def screen(s, records, anchors, issues):
    """Already disputed statements are tested on the proposed text before acceptance."""
    from .corrections import _view
    index={r["id"]:r for r in records}
    disputed={q["target"] for q in issues}
    check={r["id"]:_view(r,index) for r in records if r["kind"]=="result"
           and r["id"] not in disputed and suspect(r)}
    for rid,receipt in examine(s,check,anchors).items():
        index[rid]["attribution"]=receipt
        if not cleared(receipt):
            issues.append(dict(target=rid,level="error",detected="attribution",
                               detail="作者归属未核实，须去除读者复算或新推论，保留原件明示内容。"+receipt["reason"]))
