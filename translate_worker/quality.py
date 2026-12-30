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
