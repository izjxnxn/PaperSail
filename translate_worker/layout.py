"""Add geometric evidence to the BabelDOC 0.8.2 layout model on its own PDF pages."""
import re
from collections import Counter

import pymupdf as pdf
import numpy as np
from babeldoc.docvision.base_doclayout import YoloBox
from translate_worker.paddle_layout import ordered_result


def radical_bars(page):
    """A rule starts at the upper right of a radical glyph, not merely near a formula."""
    roots = []
    for span in page.get_texttrace():
        for code, _, (x, y), box in span["chars"]:
            # Some TeX extension fonts encode large radicals without ToUnicode.
            if code == 0x221a or (code == 0xfffd and re.search(r"CMEX|MTEX|STIXSize", span["font"])):
                roots.append((x, y, box[2], span["size"]))
    if not roots:
        return
    for path in page.get_drawings():
        r = path["rect"]
        if len(path["items"]) != 1 or r.height > 1 or r.width < 3 or (path.get("width") or 0) > 1.5:
            continue
        for x, y, edge, size in roots:
            # TeX uses the upper baseline for the extendible glyph.
            if abs(edge-r.x0) < 1.25 and abs(y-r.y0) < 1.3 and r.width > size * .4:
                yield pdf.Rect(x, r.y0, r.x1, r.y0 + size * 1.13), r
                break


def inline_groups(page):
    """Keep overprinted time derivatives and compact parenthesized products together.

    Use the drawing order: TeX draws the dot first, then backs up to print the
    variable. Plain text extraction can turn them into two separate words.
    """
    chars = [(chr(code),pdf.Rect(box),span["font"]) for span in page.get_texttrace()
             if span["dir"][0] > .99
             for code,_,_,box in span["chars"] if 32 < code <= 0x10ffff]
    text = "".join(c for c,_,_ in chars)
    dot_var = r"[−+]?[α-ωΑ-Ω]?[˙¨][A-Za-zα-ω]"
    product = (r"[A-Za-zα-ωΑ-Ω]=\([0-9α-ωΑ-Ωµ∆∇+−×/]{3,24}\)"
               r"[α-ωΑ-Ωµ∆∇][0-9a-z]{0,4}(?:/[A-Za-zα-ωΑ-Ω])?")
    # A superscript attached to a closing parenthesis can otherwise wrap onto the next line.
    polynomial = r"[A-Za-z]\([α-ωϕϑ]\)=[0-9α-ωϕϑ()+−×]{3,32}"
    for m in re.finditer("|".join((dot_var,product,polynomial)), text):
        group = chars[m.start():m.end()]
        if re.fullmatch(polynomial, m[0]):
            if (m[0].count("(") != m[0].count(")") or not m[0][-1].isdigit()
                    or group[-1][1].y1 >= group[0][1].y1 - .15*group[0][1].height):
                continue
        if not any(re.search(r"CMMI|Math|CMSY",font,re.I) for _,_,font in group):
            continue
        if "˙" in m[0] or "¨" in m[0]:
            dot, letter = group[-2][1], group[-1][1]
            if not letter.x0 <= (dot.x0+dot.x1)/2 <= letter.x1:
                continue
        area = pdf.Rect(group[0][1])
        for _, box, _ in group[1:]:
            if box.x0-area.x1 > .55*area.height or box.x1 < area.x0 or box.y0>=area.y1 or box.y1<=area.y0:
                break
            area |= box
        else:
            if area.height < 1.65*group[0][1].height:
                yield area, m[0]


def tex_words(page, hints=None):
    """Keep names and italic terms intact if TeX draws an accent on top of a vowel."""
    accents = []
    for span in page.get_texttrace():
        if span["dir"][0] < .99 or not span["font"].startswith(("CMR", "CMTI")):
            continue
        for a, b in zip(span["chars"], span["chars"][1:]):
            if a[0] in (96, 180) and b[0] in b"aeiouAEIOU" and abs(pdf.Point(a[2])-b[2]) < .6:
                accents.append((pdf.Point(b[2]), span["font"].startswith("CMTI")))
    if accents:
        words = page.get_text("words")
        for i, (x0,y0,x1,y1,word,*_) in enumerate(words):
            if not re.fullmatch(r"[a-zA-Z]*[\x60´][aeiouAEIOU][a-zA-Z]*", word):
                continue
            rect = pdf.Rect(x0,y0,x1,y1)
            if any(point in rect and (italic or word[0].isupper()) for point,italic in accents):
                if hints is not None and 0 < i < len(words)-1:
                    import unicodedata
                    left = words[i-1][4]
                    right = unicodedata.normalize("NFKC", words[i+1][4]).rstrip(".,")
                    if re.fullmatch("[A-Za-z]+",left) and re.fullmatch("[A-Za-z]{3,}",right):
                        def accent(m):
                            return m[2] + ("\u0301" if m[1]=="´" else "\u0300")
                        term = unicodedata.normalize("NFC", re.sub(r"([\x60´])([aeiouAEIOU])",accent,word))
                        hints.setdefault((left,right),set()).add(term)
                yield rect


def byline(page):
    """Preserve centered author/affiliation lines with matching superscript numbers."""
    blocks = page.get_text("dict", flags=0)["blocks"]
    if len(blocks) < 3:
        return
    authors, institutes = blocks[1:3]
    lines = authors.get("lines", []) + institutes.get("lines", [])
    if not lines or not institutes.get("lines"):
        return
    area = pdf.Rect(authors["bbox"]) | pdf.Rect(institutes["bbox"])
    if area.y1 > page.rect.height*.32 or any(abs(l["bbox"][0]+l["bbox"][2]-page.rect.width)>18 for l in lines):
        return
    marks = {s["text"].strip() for l in authors["lines"] for s in l["spans"] if s["text"].strip().isdigit()}
    labels = {l["spans"][0]["text"].strip() for l in institutes["lines"] if l["spans"]}
    if len(marks & labels) >= 2:
        return area + (-1, -.5, 1, .5)


def plain_label(value):
    words = re.findall(r"[A-Za-z]+", value)
    return (words and all(w.islower() or w.istitle() for w in words)
            and re.search(r"[a-z]{3}", value) and re.fullmatch(r"[a-zA-Z ,.'’:/()\n\-]+", value))


def grid_cells(page, regions):
    """Translate only complete, unambiguous cells. Leave values, mathematics and merged grids alone."""
    for region in regions:
        for grid in page.find_tables(clip=region & page.rect, strategy="lines_strict").tables:
            if grid.row_count < 2 or grid.col_count < 2 or any(None in row.cells for row in grid.rows):
                continue
            for row, texts in zip(grid.rows, grid.extract()):
                for bbox, value in zip(row.cells, texts):
                    value = (value or "").strip()
                    if not plain_label(value):
                        continue
                    cell = pdf.Rect(bbox)
                    if cell.width >= 16 and cell.height >= 8 and region.contains(cell):
                        yield cell, value


def reference_regions(page):
    """Recognize a run of citations on a mixed text/bibliography page.

    Work on source lines. After formula parsing [1] can be a <b1> placeholder,
    so a regular expression at the translation boundary alone misses the list.
    """
    lines = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            if line["dir"][0] > .99:
                lines.append((pdf.Rect(line["bbox"]), "".join(s["text"] for s in line["spans"]).strip()))
    from translate_worker.quality import author_year_regions
    yield from author_year_regions(lines)
    groups = []
    for rect, text in lines:
        start = re.match(r"^\[(\d{1,3})\]\s+[A-Z]", text)
        if not start:
            continue
        n = int(start[1])
        if (not groups or groups[-1][-1][0]+1 != n or abs(groups[-1][-1][1].x0-rect.x0)>12
                or not 0 < rect.y0-groups[-1][-1][1].y0 < rect.height * 9):
            groups.append([])
        groups[-1].append((n,rect))
    for group in groups:
        if len(group)<4:
            continue
        area = pdf.Rect(group[0][1])
        for _, rect in group[1:]:
            area |= rect
        column = [(r,s) for r,s in lines if area.y0-.5<=r.y0 and area.x0-1<=r.x0<area.x1
                  and r.x1<=area.x1+10 and r.height<group[0][1].height*1.3]
        if sum(bool(re.search(r"\b(?:19|20)\d{2}\b",s)) for r,s in column if r.y0<=area.y1) < len(group)//2:
            continue
        for rect, text in column:
            if rect.y0 > area.y1 and (rect.y0-area.y1 > rect.height or rect.x0 <= area.x0+2
                                      or re.match("appendix|acknowledg|supplement", text, re.I)):
                break
            area |= rect
        yield area + (-1,-1,1,1)


class PaperLayout:
    def __init__(self, model, tables, keep_references=False):
        self.model, self.tables = model, tables
        self.keep_references = keep_references
        self.counts = Counter()
        self.cells = []
        self.inline = {}
        self.regions = []
        self.offset = 0

    @property
    def stride(self):
        return self.model.stride

    def handle_document(self, pages, mupdf_doc, config, save_debug_image):
        offset = self.offset
        self.offset += len(mupdf_doc)
        for page, result in self.model.handle_document(pages, mupdf_doc, config, save_debug_image):
            p = mupdf_doc[page.page_number]
            n = offset + p.number
            if p.rotation or p.cropbox != p.mediabox:
                yield page, result
                continue
            names = dict(enumerate(result.names)) if isinstance(result.names, (tuple, list)) else dict(result.names)
            boxes = []

            def add(rect, label):
                # The Rust parser expands both edges by one point when it projects model boxes.
                idx = len(names)
                names[idx] = label
                xy = (rect.x0+1, rect.y0+1, rect.x1-1, rect.y1-1)
                boxes.append(YoloBox(xyxy=xy, conf=np.float32(1), cls=idx))

            tables, figures = [], []
            for box in result.boxes:
                kind = names[box.cls]
                if kind in ("figure", "table"):
                    region = pdf.Rect(*map(float, box.xyxy))
                    regions = tables if kind == "table" else figures
                    if not any((region & r).get_area() > .85 * min(region.get_area(), r.get_area()) for r in regions):
                        regions.append(region)
                        self.regions.append((n, kind, tuple(region)))
            header = byline(p) if n == 0 else None
            if header:
                add(header, "isolate_formula")
                self.counts["bylines"] += 1
            for rect in tex_words(p):
                if not header or not header.contains(rect):
                    add(rect, "formula")
                    self.counts["tex_words"] += 1
            if self.keep_references:
                for region in reference_regions(p):
                    add(region, "isolate_formula")
                    self.regions.append((n, "references", tuple(region)))
                    self.counts["reference_regions"] += 1
            for rect, _ in radical_bars(p):
                # 'formula' protects inline characters without removing them from their text paragraph.
                add(rect, "formula")
                self.counts["radicals"] += 1
            for rect, symbols in inline_groups(p):
                add(rect, "formula")
                self.counts["inline_groups"] += 1
                self.inline.setdefault(n, Counter())[symbols] += 1
            for region in tables:
                clip = (region + (-3, -3, 3, 3)) & p.rect
                cells = list(grid_cells(p, [clip])) if self.tables else []
                ruled = bool(cells)
                # BabelDOC may translate isolated table lines as fallback_line. Explicitly
                # protect model identifiers, units and values from that fallback.
                for block in p.get_text("dict", clip=clip, flags=0)["blocks"]:
                    for line in block.get("lines", []):
                        rect = pdf.Rect(line["bbox"])
                        center = (rect.tl + rect.br) / 2
                        if any(center in r for r, _ in cells):
                            continue
                        value = "".join(s["text"] for s in line["spans"]).strip()
                        if not value or rect.width <= 2 or rect.height <= 2:
                            continue
                        if (self.tables and not ruled and line["dir"][0] > .99 and plain_label(value)
                                and len(value) >= 6 and len(line["spans"]) == 1):
                            cells.append((rect, value))
                        else:
                            add(rect, "isolate_formula")
                            self.counts["protected_table_lines"] += 1
                for cell, value in cells:
                    add(cell, "table_text")
                    self.cells.append((n, tuple(cell), value))
                    self.counts["table_cells"] += 1
            # Geometric corrections have priority, followed by model reading order.
            yield page, ordered_result(names, boxes + result.boxes)
