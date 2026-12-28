"""Verify candidate figure links with the actual crop and PDF page in one request."""
from __future__ import annotations
from collections import defaultdict
from .clients import ServiceError
from .study_summary import _field, _array, canonical


def reconcile(s, records, meta, figures, anchors):
    from .grounded import render, digest
    images={r["id"]:r for r in records if r["kind"]=="image" and r["readable"]}
    cuts=[k for k in images if k.startswith("I")]
    pages=[k for k in images if k.startswith("P")]
    if not cuts or not pages:
        return []
    refs={r["id"]:r["ref"] for r in records if r["kind"]=="evidence"}
    users=defaultdict(list)
    for r in records:
        if r["kind"]!="result":
            continue
        keys=[refs[k] for k in r["evidence_ids"]]
        for ref in keys:
            if ref in cuts:
                users[ref].append(dict(id=r["id"],claim=r["claim"],condition=r["condition"],
                                       pages=[k for k in keys if k in pages]))
    def validate(data):
        if set(data)!=set(cuts) or any(v not in pages+[""] for v in data.values()):
            raise ServiceError("切图候选页必须逐个编号给出本次实读的页码或空字符串。")
        return data

    prompt=("根据两组初读观察为每幅切图定位最可能包含相同图形的物理页。按坐标、子图、表头、图例及内容匹配，"
            "不要按图号顺序猜页码。无法定位填空字符串。只返回 JSON，键为 I 编号，值为 P 编号或空字符串。\n"
            +canonical({k:r["observation"] for k,r in images.items()}))
    proposed=s.checked("定位切图所在原页",prompt,validate)
    pairs=defaultdict(list)
    for cut,page in proposed.items():
        if page:
            pairs[page].append(cut)
    tasks=[]
    for page,group in pairs.items():
        for start in range(0,len(group),5):
            tasks.append((page,group[start:start+5]))
    # Several pairs may share a request, but never let a crop use a different pair's page.
    batches=[]
    for page,group in tasks:
        if not batches or sum(len(v)+1 for _,v in batches[-1])+1+len(group)>6:
            batches.append([])
        batches[-1].append((page,group))
    issues=[]
    for batch in batches:
        expected={cut:page for page,group in batch for cut in group}
        named={}
        for page,group in batch:
            named[page]=render(meta["pdf_path"],[int(page[1:])])[0]
            for cut in group:
                named[cut]=dict(figures[int(cut[1:])-1],label="["+cut+"]")
        for label,im in named.items():
            if digest("data:"+im["mime"]+";base64,"+im["data"])!=images[label]["sha256"]:
                raise ServiceError("原页或切图发生变化，请重新精读。")
        def check(obj):
            if set(obj)!=set(expected):
                raise ServiceError("逐一返回切图编号："+canonical(list(expected)))
            for cut,item in obj.items():
                allowed={u["id"] for u in users[cut]}
                if type(item.get("same")) is not bool:
                    raise ServiceError("须明确整页是否包含此切图。")
                _field(item,"observed")
                for flag in _array(item,"issues",empty=True):
                    if not item["same"] or _field(flag,"target") not in allowed:
                        raise ServiceError("只核查该切图列出的对应成果。")
                    _field(flag,"detail")
            return obj
        request=("把每张切图与指定整页放在一起直接读像素。先判断图形是否同一处，不确定填 same=false，"
                 "不得假定切图编号就是图号。逐字核对图例、图注、单位、脚注及裁边符号。observed 简述可核验的依据。"
                 "只对所列成果中能从图上确认的误读、遗漏的归属冲突或边界报 issues。已经忠实并列的差异不用重报。"
                 "没有误读或图不匹配时 issues=[]。每个切图编号一项，值格式为"
                 '{"same":true,"observed":"...","issues":[{"target":"原成果编号","detail":"具体差别"}]}。'
                 "\n只返回 JSON，配对及成果\n"+canonical({c:dict(page=p,results=users[c]) for c,p in expected.items()}))
        data=s.checked("整页与切图联读 · "+", ".join(expected),request,check,list(named.values()))
        for cut,item in data.items():
            page=expected[cut]
            images[cut]["pair_check"]=dict(page=page,same=item["same"],observed=item["observed"])
            if item["same"]:
                images[cut]["context_pages"]=[page]
                anchors[cut]["context_pages"]=[page]
                for q in item["issues"]:
                    issues.append(dict(target=q["target"],level="conflict",detected="joint",
                                       detail=f"联读 {page} 和 {cut}。"+q["detail"]))
    for cut,rows in users.items():
        if not images[cut].get("context_pages"):
            for row in rows:
                if not row["pages"]:
                    issues.append(dict(target=row["id"],level="gap",detected="joint",
                                       detail=f"切图 {cut} 未确认对应整页，须提供直接的完整证据或保留疑点。"))
    s.usage.update(paired=sum(bool(images[k].get("context_pages")) for k in cuts),joint_calls=len(batches))
    return issues
