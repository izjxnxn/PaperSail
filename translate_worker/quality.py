"""Validate the final PDF, never the unpublished intermediate document."""
from collections import Counter
import re
from urllib.parse import urlsplit

import pymupdf as pdf


def author_year_regions(lines):
    """Require a run of aligned surnames with initials, publication years and hanging indents."""
    author = re.compile(r"^[^\W\d_][^\d,]{0,44},\s*[A-Z]\s*\.")
    year = re.compile(r",\s*(?:19|20)\d{2}[a-z]?\.")
    i = 0
    while i < len(lines):
        start, text = lines[i]
        i += 1
        if not author.match(text):
            continue
        area = pdf.Rect(start)
        entries, dates = 1, int(bool(year.search(text)))
        last = start
        while i < len(lines):
            rect, text = lines[i]
            if not (0 < rect.y0 - last.y0 < 2 * start.height and .8 < rect.height/start.height < 1.2):
                break
            if abs(rect.x0-start.x0) < 2 and author.match(text):
                entries += 1
            elif not (2 <= rect.x0-start.x0 < 4*start.height and rect.x1 <= area.x1+5):
                break
            dates += int(bool(year.search(text)))
            area |= rect
            last = rect
            i += 1
        if entries >= 4 and dates >= entries/2:
            yield area + (-1,-1,1,1)


def restore_links(original, output):
    """Map clickable areas AND their destinations onto the actual original half.
    The document has already been limited to the requested physical pages.
    """
    from pypdf import PdfReader
    from pypdf.generic import ArrayObject
    from numbers import Real

    skipped = Counter()
    planned = []
    with open(original, "rb") as stream, pdf.open(original) as src, pdf.open(output) as dual:
        if len(src) != len(dual):
            raise ValueError("原文和双语页数不一致，未发布。")
        reader = PdfReader(stream, strict=False)
        named = reader.named_destinations
        by_ref = {p.indirect_reference.idnum: i for i, p in enumerate(reader.pages)}
        matrices = []
        for a, b in zip(src, dual):
            if b.rotation or abs(b.rect.width - 2 * a.rect.width) > 1 or abs(b.rect.height-a.rect.height) > 1:
                matrices.append(None)
                continue
            # Raw PDF coordinates start at bottom left, CropBox is unrotated.
            crop = reader.pages[a.number].cropbox
            scale = a.rect.width / float(crop.height if a.rotation in (90, 270) else crop.width)
            matrix = pdf.Matrix(scale, 0, 0, -scale, -float(crop.left)*scale, float(crop.top)*scale)
            matrices.append(matrix * a.rotation_matrix * pdf.Matrix(1, 0, 0, 1, b.rect.width/2, 0))

        def target(raw):
            raw = raw.get_object()
            if isinstance(raw, str):
                dest = named.get(raw) or named.get(raw.lstrip("/"))
                if dest is None:
                    return None
                raw = dest.dest_array
            if not isinstance(raw, ArrayObject) or len(raw) < 2:
                return None
            n = by_ref.get(getattr(raw[0], "idnum", None))
            if n is None or matrices[n] is None:
                return None
            kind = raw[1]
            crop = reader.pages[n].cropbox
            x, y = float(crop.left), float(crop.top)
            if kind in ("/XYZ", "/FitR", "/FitV", "/FitBV") and len(raw) > 2 and isinstance(raw[2], Real):
                x = float(raw[2])
            yi = {"/XYZ":3, "/FitH":2, "/FitBH":2, "/FitR":5}.get(kind)
            if yi and len(raw) > yi and isinstance(raw[yi], Real):
                y = float(raw[yi])
            pos = pdf.Point(x, y) * matrices[n]
            bounds = dual[n].rect
            pos.x = min(bounds.width-0.01, max(bounds.width/2, pos.x))
            pos.y = min(bounds.height-0.01, max(0, pos.y))
            return dict(kind=pdf.LINK_GOTO, page=n, to=pos)

        for i, page in enumerate(reader.pages):
            annots = page.get("/Annots")
            if not annots or not isinstance(annots.get_object(), ArrayObject):
                continue
            for ref in annots.get_object():
                obj = ref.get_object()
                if not hasattr(obj, "get") or obj.get("/Subtype") != "/Link":
                    continue
                coords = obj.get("/Rect")
                coords = coords.get_object() if coords else None
                if (matrices[i] is None or not isinstance(coords, ArrayObject) or len(coords) != 4
                        or not all(isinstance(c, Real) for c in coords)):
                    skipped["页面或坐标不匹配"] += 1
                    continue
                bounds = dual[i].rect
                bounds.x0 = bounds.width/2
                source_rect = pdf.Rect(*map(float, coords)).normalize()
                if source_rect.is_empty:
                    skipped["原文链接点击区域为零"] += 1
                    continue
                rect = (source_rect * matrices[i]) & bounds
                if rect.is_empty:
                    skipped["链接在裁剪区外"] += 1
                    continue
                action = obj["/A"] if "/A" in obj else {}
                if not hasattr(action, "get"):
                    skipped["无效链接动作"] += 1
                    continue
                link = None
                if action.get("/S") == "/URI":
                    uri = str(action.get("/URI", ""))
                    try:
                        parsed = urlsplit(uri)
                    except ValueError:
                        skipped["无效网址"] += 1
                        continue
                    if ((parsed.scheme in ("https","http") and parsed.hostname)
                            or (parsed.scheme == "mailto" and parsed.path)):
                        link = dict(kind=pdf.LINK_URI, uri=uri)
                elif action.get("/S") == "/GoTo" and "/D" in action:
                    link = target(action["/D"])
                elif "/Dest" in obj:
                    link = target(obj["/Dest"])
                if not link:
                    skipped["非网页或目标不在选页内"] += 1
                    continue
                planned.append((i, dict(link, **{"from":rect})))
        for i, link in planned:
            dual[i].insert_link(link)
        if planned:
            dual.saveIncr()

    restored = Counter()
    with pdf.open(output) as final:
        actual = {p.number:p.get_links() for p in final}
        for i, expected in planned:
            for j, link in enumerate(actual[i]):
                if expected["kind"] != link["kind"] or expected.get("uri") != link.get("uri"):
                    continue
                if max(abs(a-b) for a,b in zip(expected["from"], link["from"])) > .1:
                    continue
                if "page" in expected and (expected["page"] != link.get("page") or
                                           abs(expected["to"] - link["to"]) > .1):
                    continue
                restored["internal" if "page" in expected else "external"] += 1
                actual[i].pop(j)
                break
            else:
                skipped["写入后未能验证"] += 1
    return dict(internal=restored["internal"], external=restored["external"], skipped=dict(skipped))


def citation_commas(path, dual):
    """Remove a duplicate comma embedded in a numbered citation in the translated text.

    Accept only BabelDOC's individually positioned ASCII comma after a bracket.
    Require a matching text trace, same line and an explicit text matrix reset.
    Never change the source form or the positioning of the following text.
    """
    fixed = 0
    glyph = re.compile(rb"<5D> Tj\s+1 0 0 1 ([\d.]+) ([\d.]+) Tm (<2C> Tj)(?=\s+(?:/[^ ]+ [\d.]+ Tf\s+)?1 0 0 1 )")
    with pdf.open(path) as doc:
        for page in doc:
            if page.rotation or page.cropbox != page.mediabox:
                continue
            width = page.rect.width / (2 if dual else 1)
            positions = set()
            for block in page.get_text("rawdict", flags=0)["blocks"]:
                for line in block.get("lines", []):
                    if line["bbox"][2] > width or line["dir"][0] < .99:
                        continue
                    chars = [ch for s in line["spans"] for ch in s["chars"]]
                    text = "".join(ch["c"] for ch in chars)
                    for match in re.finditer(r"\[\d{1,4}\],(?=\s*(?:[，。；：]|的[一-鿿]|以来|时，))", text):
                        x,y = chars[match.end()-1]["origin"]
                        positions.add((round(x,2),round(page.rect.height-y,2)))
            if not positions:
                continue
            streams = page.get_contents()
            if dual:
                forms = page.get_xobjects()
                left = {ref for ref,_,parent,box in forms if not parent and tuple(box)==(0,0,width,page.rect.height)}
                streams = [ref for ref,name,parent,_ in forms if name=="fullpage" and parent in left]
            if len(streams) != 1:
                continue
            raw = doc.xref_stream(streams[0])
            def clean(m):
                nonlocal fixed
                if (round(float(m[1]),2),round(float(m[2]),2)) in positions:
                    fixed += 1
                    return m[0][:-len(m[3])] + b"<> Tj"
                return m[0]
            updated = glyph.sub(clean,raw)
            if updated != raw:
                doc.update_stream(streams[0],updated)
        if fixed:
            doc.saveIncr()
    return fixed


def inspect_layout(source, dual, layout, audit, numbers, links, labels):
    from translate_worker.layout import radical_bars, inline_groups
    from translate_worker.segments import copied_prose
    details, problems = [], Counter()
    suspect_pages = []
    bibliography = False

    def flag(page, kind, detail=""):
        details.append(f"第 {numbers[page]} 页  {kind}  {detail}".strip())
        problems[kind] += 1

    with pdf.open(source) as src, pdf.open(dual) as out:
        for i, (before, after) in enumerate(zip(src, out, strict=True)):
            half = after.rect.width/2
            source_text = before.get_text()
            left = pdf.Rect(0, 0, half, after.rect.height)
            excluded = [pdf.Rect(region) for page, kind, region in layout.regions
                        if page == i and kind in ("table", "figure", "references")]
            for x, y, x1, y1, text, *_ in after.get_text("blocks", clip=left, flags=0, sort=True):
                if layout.keep_references:
                    if re.match(r"^\s*(?:[\d.IVX]+\s+)?(?:references|bibliography|参考文献)\s*(?:\n|$)", text, re.I):
                        bibliography = True
                    if re.match(r"^\s*(?:appendix|supplementary|附录|补充材料)", text, re.I):
                        bibliography = False
                if bibliography or y1 < left.height*.065 or y > left.height*.96:
                    continue
                center = pdf.Point((x+x1)/2, (y+y1)/2)
                if any(center in rect for rect in excluded):
                    continue
                passage = copied_prose(source_text, text)
                if passage:
                    flag(i, "疑似英文正文漏译", f"距页顶 {y:.0f} pt  {passage}")
                    if not suspect_pages or suspect_pages[-1] != numbers[i]:
                        suspect_pages.append(numbers[i])
            if i in layout.inline:
                actual = Counter(symbols for rect,symbols in inline_groups(after) if rect.x1<=half)
                for symbols in layout.inline[i] - actual:
                    flag(i, "行内公式位置需检查", "原文字形顺序 " + symbols)
            roots = list(radical_bars(before))
            paired = [rule for _,rule in radical_bars(after) if rule.x1 <= half] if roots else []
            if len(paired) < len(roots):
                flag(i, "根号横线需检查", f"原文 {len(roots)}，译文匹配 {len(paired)}")
            body = [w for w in after.get_text("words") if w[0] < half]
            def equation_numbers(page, width):
                # A mention such as "see (45)" can also sit near a column margin.
                # Only count isolated equation tags, on a line of their own.
                numbers = Counter()
                for block in page.get_text("dict",flags=0)["blocks"]:
                    for line in block.get("lines", []):
                        right = line["bbox"][2] / width
                        if .43 < right < .51 or .86 < right <= 1:
                            tag = "".join(span["text"] for span in line["spans"]).strip()
                            if re.fullmatch(r"\(\d{1,3}[a-z]?\)",tag):
                                numbers[tag] += 1
                return numbers
            missing = equation_numbers(before, before.rect.width) - equation_numbers(after, half)
            if missing and not before.rotation:
                flag(i, "疑似缺失公式编号", "、".join(sorted(missing)))
            # Empty regions with substantial prose. Captions/references and short fragments
            # are not evidence of a missing paragraph.
            for block in before.get_text("blocks", flags=0):
                if len(re.findall(r"\b[A-Za-z]{3,}\b", block[4])) < 22 or before.rotation:
                    continue
                rect = pdf.Rect(block[:4])
                if not any(rect.contains(pdf.Point((w[0]+w[2])/2,(w[1]+w[3])/2)) for w in body):
                    flag(i,"正文区域为空",f"距页顶 {rect.y0:.0f} pt")
            if any(w[0] < half-1 and w[2] > half+1 for w in body):
                flag(i, "文字越过中缝")
            for b in after.get_text("blocks",flags=0):
                if b[0] < half and re.search(r"\{v\d+\}|</?b\d+>", b[4]):
                    flag(i,"残留公式标记")
                    break
        translated = 0
        for i, coords, text in layout.cells:
            value = out[i].get_text(clip=pdf.Rect(coords))
            if re.search("[一-鿿]",value):
                translated += 1
            else:
                flag(i, "表格文字需核对", text[:48])
        for i, kind, coords in layout.regions:
            rect = pdf.Rect(coords)
            if kind == "figure":
                def vertical(page):
                    return sum(1 for s in page.get_texttrace() if abs(s["dir"][1]) > .98
                               for code, _, pos, _ in s["chars"] if code > 32 and pdf.Point(pos) in rect)
                if vertical(src[i]) > vertical(out[i]):
                    flag(i,"图中旋转标签减少",f"距页顶 {rect.y0:.0f} pt")
            elif kind == "references":
                def reference_text(page):
                    return re.sub(r"\s+", "", page.get_text(clip=rect, sort=True))
                if reference_text(src[i]) != reference_text(out[i]):
                    flag(i,"保留的参考文献有变化")
            elif kind == "table":
                def digits(page):
                    return Counter(re.findall(r"\d+(?:\.\d+)?",page.get_text(clip=rect)))
                if digits(src[i]) != digits(out[i]):
                    flag(i,"表中数值差异")
    if links["skipped"]:
        problems["未恢复的链接"] = sum(links["skipped"].values())
        details.extend(f"{k}  {v}" for k,v in links["skipped"].items())
    for label, count in audit.items():
        if label != "joined" and count:
            problems[label] += count
    summary = [f"原文侧链接  内部 {links['internal']}，外部 {links['external']}",
               f"识别根号 {layout.counts['radicals']}  ·  修复旋转图签 {labels}  ·  断词衔接 {audit.get('joined',0)}",
               f"表格文字含中文 {translated}/{len(layout.cells)} 格（仅统计符合条件的单元格）",
               "自动筛查仅提示风险，未核定译意或全部公式。"]
    warnings = []
    if suspect_pages:
        pages = "、".join(map(str, suspect_pages))
        summary.insert(0, f"疑似漏译在原文第 {pages} 页，详见下方英文片段。")
        warnings.append(f"疑似英文正文漏译 {problems.pop('疑似英文正文漏译')} 处（第 {pages} 页）")
    warnings.extend(f"{k} {v} 处" for k,v in problems.items())
    return dict(summary=summary, details=details, links=links, audit=dict(audit), warnings=warnings,
                untranslated_text_pages=suspect_pages)
