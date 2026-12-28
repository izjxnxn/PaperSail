"""Read one locally generated PaperSail card without an application profile or network."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .attribution import cleared
from .study_summary import SCHEMA, _unique


def load_records(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    if not text.startswith("---\n"):
        raise ValueError("缺少 PaperSail 文件头。")
    header, end, _ = text[4:].partition("\n---\n")
    fields, marker, raw = header.partition("\nps_records: |-\n")
    if not marker or not end or not all(line.startswith("  ") for line in raw.split("\n")):
        raise ValueError("没有可读取的结构化记录。")
    meta = {}
    for line in fields.split("\n"):
        key, sep, value = line.partition(": ")
        if not sep or key in meta:
            raise ValueError("文件头不完整或含重复字段。")
        meta[key] = json.loads(value)
    payload = "\n".join(line[2:] for line in raw.split("\n"))
    if hashlib.sha256(payload.encode()).hexdigest() != meta.get("records_sha256"):
        raise ValueError("研究记录校验失败。")
    records = [json.loads(line, object_pairs_hook=_unique) for line in payload.split("\n")]
    source = records[0]
    if (source["kind"] != "source" or source["schema"] != SCHEMA or meta["papersail_schema"] != SCHEMA
            or source["revision_id"] != meta["revision_id"] or source["item_key"] != meta["zotero_key"]
            or len({r["id"] for r in records}) != len(records)):
        raise ValueError("版本、条目或记录编号不匹配。")
    return records


def usable(row):
    return (row.get("review") not in ("pending","source_conflict")
            and row.get("origin") != "secondary"
            and ("attribution" not in row or cleared(row["attribution"])))


def visual_view(records,ref="list",revision=None):
    source = records[0]
    if revision is not None and revision!=source["revision_id"]:
        raise ValueError("版本已变化，请重新读取目录。")
    reply = {k:source.get(k) for k in ("item_key","revision_id","pdf_key","markdown_key","coverage","review")}
    reply["verify_before_citation"] = True
    pictures = {r["id"]:r for r in records if r["kind"]=="image"}
    plan=source.get("visual_inventory",{})
    if ref=="list":
        reply["inventory"]=plan
        reply["visuals"]=[dict(id=k,readable=r.get("readable"),concern=r.get("concern",""),
                               labels=r.get("labels",[]),algorithm_title=r.get("algorithm_title",""))
                          for k,r in pictures.items()]
        reply["unreferenced"]=[k for k,r in pictures.items() if r.get("referenced") is False]
    else:
        if ref not in pictures:
            raise ValueError("本修订版没有对应图页记录。")
        reply["visual"]=pictures[ref]
        reply["evidence_ids"]=[r["id"] for r in records if r["kind"]=="evidence" and r.get("ref")==ref]
        reply["linked_results"]=[r["id"] for r in records if r["kind"]=="result" and usable(r)
                                 and set(r["evidence_ids"]).intersection(reply["evidence_ids"])]
        reply["local_links"]=[dict(unit_id=s["id"],**v) for s in records if s["kind"]=="study"
                              for v in s.get("visual_links",[]) if v["ref"]==ref]
        reply["withheld"]=list(dict.fromkeys(k for s in records if s["kind"]=="study"
                                             for a in s.get("visual_alerts",[]) if a["ref"]==ref for k in a["results"]))
    return reply


FACETS = dict(content="research_content", object="research_object", method="research_method",
              logic="research_logic", theoretical_model="theoretical_model", numerical_model="numerical_model",
              innovation="innovation", highlight="highlight", limits="limitations")


def view(records, unit=None, result=None, evidence=False, revision=None, facet=None):
    source = records[0]
    if revision is not None and revision != source["revision_id"]:
        raise ValueError("版本已变化，请重新读取目录。")
    idx = {r["id"]:r for r in records}
    reply = {k:source.get(k) for k in ("item_key","revision_id","pdf_key","markdown_key","coverage","review")}
    reply["verify_before_citation"] = True
    studies = [r for r in records if r["kind"]=="study"]
    if facet and (facet not in FACETS or not unit or result or evidence):
        raise ValueError("分类阅读需指定研究项，不能同时指定成果或证据。")
    if not unit:
        if result or evidence:
            raise ValueError("需要指定研究项。")
        if plan:=source.get("visual_inventory"):
            reply["visual_status"]=dict(mode=plan["mode"],planned=len(plan["selected"]),received=plan["received"],
                                        readable=plan["readable"],unlinked=plan["unlinked"])
        reply["units"] = [dict(id=r["id"], title=r["title"], terms=r.get("original_terms",r["terms"]),
                               search_aliases=r.get("search_aliases",[]),
                               facets=[k for k,v in FACETS.items() if r.get(v)],
                               check_visuals=list(dict.fromkeys(a["ref"] for a in r.get("visual_alerts",[]))))
                          for r in studies]
        return reply
    study = idx.get(unit)
    if not study or study["kind"]!="study" or (result and result not in study["results"]):
        raise ValueError("研究项或成果编号不匹配。")
    def owned(key, kind):
        r = idx[key]
        if r.get("unit_id")!=unit or r["kind"]!=kind:
            raise ValueError("记录不属于本研究项。")
        return r

    if study.get("visual_alerts"):
        reply["visual_alerts"] = study["visual_alerts"]
    if facet:
        field = FACETS[facet]
        if not study.get(field):
            raise ValueError("本研究项没有该分类的记录。")
        reply["study"] = {k:study[k] for k in ("id","title",field)}
        if facet=="logic":
            reply["study"]["logic_origin"] = study["logic_origin"]
        if facet=="method":
            reply["method_actions"]=[{k:step[k] for k in ("id","action","evidence_ids")} for step in
                                     (owned(i,"step") for i in study["workflow"])]
        return reply

    candidates = [owned(k,"result") for k in ([result] if result else study["results"])]
    visible = [r for r in candidates if usable(r)]
    reply["withheld"] = [r["id"] for r in candidates if not usable(r)]
    reply["study"] = {k:study[k] for k in ("id","title","research_content","research_object","research_logic",
                      "logic_origin","research_method","innovation","highlight","limitations",
                      "theoretical_model","numerical_model") if k in study}
    reply["related"] = [v["unit"] for v in study.get("related",[])]
    if result and not visible:
        reply["study"] = {k:study[k] for k in ("id","title")}
    if source.get("visual_inventory"):
        reply["visual_refs"] = list(dict.fromkeys(e["ref"] for i in study["evidence_ids"]
                                    if (e:=owned(i,"evidence")).get("ref","").startswith(("P","I"))))
    reply["results"] = [{k:r[k] for k in ("id","claim","condition","origin","scope","review","high_risk",
                                         "from_steps","cases","evidence_ids") if k in r} for r in visible]
    steps = dict.fromkeys(k for r in visible for k in r["from_steps"]) if result else study["workflow"]
    reply["steps"] = [owned(k,"step") for k in steps]
    reply["cases"] = [owned(k,"case") for k in dict.fromkeys(k for r in visible for k in r["cases"])]
    ids = dict.fromkeys(k for r in visible+reply["steps"]+reply["cases"] for k in r["evidence_ids"])
    if source.get("visual_inventory"):
        selected={r["id"] for r in visible+reply["steps"]}
        reply["local_links"]=[v for v in study.get("visual_links",[])
                              if not result or selected.intersection(v["targets"])]
        if result:
            reply["visual_refs"]=list(dict.fromkeys(e["ref"] for i in ids
                if (e:=owned(i,"evidence")).get("ref","").startswith(("P","I"))))
    reply["locations"] = [{k:e[k] for k in ("id","ref","md_line","pdf_page","image","locator","start","end",
                                            "sha256","quote") if k in e and (k!="quote" or evidence)}
                          for e in (owned(key,"evidence") for key in ids)]
    return reply
