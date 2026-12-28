"""Build minimal in-memory structures for the public API regression suite."""
import copy
import re


def _record():
    unit = {key:key for key in ("title","research_content","research_object","research_logic","research_method",
                                "innovation","highlight","limitations")}
    unit.update(terms=["term"],logic_origin="unknown",cases=[],context=[],
                workflow=[dict(input="input",action="action",output="output",requires=[],evidence=[1])],
                results=[dict(claim="claim",condition="condition",origin="observed",steps=[1],evidence=[1],cases=[])],
                evidence=[dict(quote="",locator="section",image=0)])
    record = {key:key for key in ("one_line","background","objectives","theory","conclusion")}
    return dict(record,keywords=["term"],studies=[unit],visual_checks=[],complete=True)


ANSWER = _record()


def phased_answer(answer, prompt, images=(), omit=False):
    if "为每幅切图定位" in prompt:
        return {"I1":"P1"}
    if "把每张切图与指定整页" in prompt:
        return {"I1":dict(same=True, observed="Set-up", issues=[])}
    if "逐一直接看图" in prompt:
        checks = [dict(ref=i["label"].strip("[]").split()[-1], observation="Set-up", readable=True)
                  for i in images]
        return {"checks": checks[:-1] if omit else checks}
    if "建立论文层概览" in prompt:
        return {**answer, "units":[{"title":"研究","focus":"比较","parts":[1]}]}
    if "只展开下列目标研究项" in prompt:
        unit = copy.deepcopy(answer["studies"][0])
        quote = unit.pop("evidence")[0]["quote"]
        ref = next((r for r,line in re.findall(r"(?m)^\[(L[\d.]+)\] (.*)",prompt) if quote in line),"L999999")
        for name in ("workflow","cases","results","context"):
            for i in unit[name]:
                i["evidence"] = [ref]
        return unit
    if "以独立审稿人身份" in prompt:
        return {"checked":["U1.R1"],"issues":[]}
    return answer
