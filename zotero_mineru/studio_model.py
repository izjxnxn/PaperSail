"""Page-local MinerU data. Never derive page positions by searching merged Markdown."""

from __future__ import annotations

import json
import math
import os
import re
import uuid
import zipfile
from collections import Counter
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

from .markdown import fingerprint

KINDS = {
    "title": "标题",
    "text": "正文",
    "caption": "图表说明",
    "figure": "图",
    "equation": "公式",
    "table": "表",
    "reference": "参考文献",
    "note": "附注",
}
MATH = re.compile(r"\$\$.*?\$\$|(?<!\\)\$[^\n$]+?(?<!\\)\$|\\\(.*?\\\)|\\\[.*?\\\]", re.S)
SCRIPT_TEXT = r"[\^_]\{[A-Za-z0-9α-ωΑ-Ω+−*∗′″-]+\}"
LIMIT = 96 * 1024**2


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, allow_nan=False)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def cache(work, sha, suffix):
    if not re.fullmatch(r"[a-fA-F0-9]{64}", sha):
        raise ValueError("原文指纹无效")
    return Path(work) / "studio" / f"{sha}.{suffix}.json"


class Cells(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.rows, self.cell = [], None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        if tag in ("th", "td") and self.rows:
            a = dict(attrs)
            self.cell = {
                "text": "",
                "header": tag == "th",
                **{k: max(1, min(100, int(a.get(k) or 1))) for k in ("colspan", "rowspan")},
            }
            self.rows[-1].append(self.cell)
        if tag == "br" and self.cell is not None:
            self.cell["text"] += " "
        if tag == "eq" and self.cell is not None:
            self.cell["text"] += "$"
        if tag in ("sup", "sub") and self.cell is not None:
            self.cell["text"] += "^{" if tag == "sup" else "_{"

    def handle_endtag(self, tag):
        if tag in ("sup", "sub") and self.cell is not None:
            self.cell["text"] += "}"
        if tag == "eq" and self.cell is not None:
            self.cell["text"] += "$"
        if tag in ("td", "th") and self.cell is not None:
            self.cell["text"] = " ".join(self.cell["text"].split())
        if tag in ("td", "th", "tr"):
            self.cell = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["text"] += data


def clean(value):
    import unicodedata

    value = re.sub(
        r"([´\x60])([aeiouAEIOU])",
        lambda m: unicodedata.normalize("NFC", m[2] + ("\u0301" if m[1] == "´" else "\u0300")),
        value,
    )
    value = re.sub(
        r"<(sup|sub)>(.*?)</\1>", lambda m: ("^" if m[1] == "sup" else "_") + "{" + m[2] + "}", value
    )
    return unescape(re.sub(r"</?(?:b|i|em|strong)>", "", value)).strip()


def render_text(obj):
    if isinstance(obj, str):
        return obj
    if isinstance(obj, list):
        return "".join(render_text(x) for x in obj)
    if not isinstance(obj, dict):
        return ""
    kind = obj.get("type")
    if kind in ("table", "table_body") and obj.get("html"):
        return obj["html"]
    if "lines" in obj:
        text = ""
        for line in obj["lines"]:
            value = render_text(line.get("spans", [])).strip()
            if not value:
                continue
            split = re.search(r"([A-Za-z]{2,})-$", text)
            head = re.match(r"[a-z]+", value)
            if split and head:
                compound = split[1] + "-" + head[0]
                text = (text if compound in text[:-1] else text[:-1]) + value
            else:
                text += (" " if text else "") + value
        return text
    if obj.get("list_items"):
        return "\n".join(render_text(item) for item in obj["list_items"])
    for key in (
        "content",
        "text",
        "latex",
        "html",
        "math_content",
        "paragraph_content",
        "title_content",
        "equation_content",
        "table_body",
        "list_items",
        "item_content",
        "image_caption",
        "table_caption",
        "chart_caption",
    ):
        if obj.get(key):
            value = render_text(obj[key])
            if kind in ("inline_equation", "inline_formula", "equation_inline"):
                return "$" + value.strip("$ ") + "$"
            return value
    return ""


def read_payload(path):
    if not zipfile.is_zipfile(path):
        if path.stat().st_size > LIMIT:
            raise ValueError("结构文件过大")
        return json.loads(path.read_bytes())
    with zipfile.ZipFile(path) as archive:
        for suffix in ("layout.json", "middle.json", "content_list_v2.json", "content_list.json"):
            candidates = [i for i in archive.infolist() if i.filename.lower().endswith(suffix)]
            if not candidates:
                continue
            if len(candidates) != 1 or candidates[0].file_size > LIMIT:
                raise ValueError("请提供单篇论文的结构文件，大小不超过 96 MiB")
            return json.loads(archive.read(candidates[0]))
    raise ValueError("压缩包中没有 MinerU 结构文件")


def box(values, size, transform=None):
    if not values or len(values) != 4:
        return None
    x, y, r, b = [float(n) / size[i % 2] for i, n in enumerate(values)]
    if transform:
        a, c, d = transform

        def project(x, y):
            w = d[0] * x + d[1] * y + d[2]
            return (a[0] * x + a[1] * y + a[2]) / w, (c[0] * x + c[1] * y + c[2]) / w

        xs, ys = zip(*(project(u, v) for u in (x, r) for v in (y, b)))
        x, y, r, b = min(xs), min(ys), max(xs), max(ys)
    if not all(map(math.isfinite, (x, y, r, b))):
        raise ValueError("解析坐标不是有效数字")
    x, y, r, b = [max(0, min(1, v)) for v in (x, y, r, b)]
    return [x, y, r, b] if r > x and b > y else None


NOTE_MARKER = re.compile(r"^(?:\$\s*)?\^\s*\{\s*\d+\s*\}\s*\$?\s*(?=[A-Za-z])")


def page_blocks(p):
    """Retain numbered prose footnotes, excluding stray labels inside figures."""
    rows = list(p.get("preproc_blocks") or p.get("para_blocks", []))
    for note in p.get("discarded_blocks", []):
        if note.get("type") != "page_footnote" or not note.get("bbox"):
            continue
        text = clean(render_text(note))
        if not NOTE_MARKER.match(text) or len(re.findall(r"[A-Za-z]{2,}", text)) < 3:
            continue
        x, y, right, bottom = note["bbox"]
        if any(
            a <= (x + right) / 2 <= c and b <= (y + bottom) / 2 <= d
            for row in rows
            if row.get("bbox")
            for a, b, c, d in [row["bbox"]]
        ):
            continue
        rows.append(dict(note, type="footnote"))
    return rows


def pages(data):
    if isinstance(data, dict) and "pdf_info" in data:
        for i, p in enumerate(data["pdf_info"]):
            yield (
                p.get("page_idx", i),
                page_blocks(p),
                p["page_size"],
                None,
            )
    elif isinstance(data, dict) and "pages" in data:
        transforms = data.get("extensions", {}).get("mineru_source_transforms", {})
        for i, p in enumerate(data["pages"]):
            n = p.get("page_idx", i)
            tr = transforms.get(str(n))
            if isinstance(tr, dict):
                tr = tr.get("inverse_matrix") or tr.get("inverse")
                if not tr:
                    raise ValueError("无法识别校正页的坐标映射，请提供 content_list 文件")
            yield n, p["blocks"], (1, 1), tr
    elif isinstance(data, list):
        groups = {}
        for i, item in enumerate(data):
            if isinstance(item, list):
                groups[i] = item
            else:
                groups.setdefault(item["page_idx"], []).append(item)
        for n in sorted(groups):
            yield n, groups[n], (1000, 1000), None
    else:
        raise ValueError("无法识别 MinerU 结构格式")


def make(page, kind, text, rect, **extra):
    return dict(page=page, kind=kind, source=clean(text), box=rect, target="", **extra)


def parse_page(page, rows, size, tr):
    result = []
    for row in rows:
        k = row["type"]
        rect = box(row.get("bbox"), size, tr)
        if k in ("page_number", "header", "footer", "page_header", "page_footer"):
            continue
        if k in ("image", "figure", "table", "chart"):
            kind = "table" if k == "table" else "figure"
            body = next((b for b in row.get("blocks", []) if b["type"].endswith("_body")), row)
            rect = box(body.get("bbox"), size, tr) or rect
            content = row.get("content")
            meta = content if isinstance(content, dict) else row
            table = render_text(body) if body is not row else render_text(meta.get("table_body", meta))
            cells = Cells(table).rows if kind == "table" else []
            text = "\n".join("\t".join(c["text"] for c in line) for line in cells)
            block = make(page, kind, "", rect, cells=cells)
            block["source"] = text
            result.append(block)
            notes = [b for b in row.get("blocks", []) if b["type"].endswith(("_caption", "_footnote"))]
            if not notes:
                notes = [
                    {
                        "type": key,
                        "text": " ".join(render_text(t) for t in meta[key])
                        if isinstance(meta[key], list)
                        else render_text(meta[key]),
                    }
                    for key in meta
                    if key.endswith(("_caption", "_footnote")) and meta[key]
                ]
            for note in notes:
                caption = clean(render_text(note))
                area = box(note.get("bbox"), size, tr)
                if not caption:
                    continue
                if (
                    kind == "figure"
                    and re.fullmatch(r"[\d.,−+-]+", caption)
                    and area
                    and rect
                    and area[1] < rect[3]
                ):
                    result[-1]["box"] = [
                        min(rect[0], area[0]),
                        min(rect[1], area[1]),
                        max(rect[2], area[2]),
                        max(rect[3], area[3]),
                    ]
                    continue
                # One wide caption can describe multiple adjacent images/charts.
                if kind == "figure" and area and re.match(r"(?i)^(fig(?:ure)?\.?\s*\d|图\s*\d)", caption):
                    while len(result) > 1 and result[-2]["kind"] == result[-1]["kind"] == "figure":
                        a, b = result[-2]["box"], result[-1]["box"]
                        if (
                            not a
                            or not b
                            or not all(
                                area[0] <= (v[0] + v[2]) / 2 <= area[2] and v[3] <= area[1] + 0.015
                                for v in (a, b)
                            )
                            or a[3] < b[1] - 0.025
                            or b[3] < a[1] - 0.025
                        ):
                            break
                        result.pop()
                        result[-1]["box"] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                note_row = make(page, "caption", caption, area)
                # A caption above the current chart can belong to the preceding panel group.
                if area and rect and area[3] <= rect[1] and result[-1] is block:
                    result.insert(len(result) - 1, note_row)
                else:
                    result.append(note_row)
            continue
        if k in ("list", "index") and row.get("blocks"):
            result.extend(parse_page(page, row["blocks"], size, tr))
            continue
        ref_list = (
            k == "list"
            and isinstance(row.get("content"), dict)
            and row["content"].get("list_type") == "reference_list"
        )
        kind = (
            "title"
            if k in ("title", "heading", "doc_title") or row.get("text_level")
            else "reference"
            if ref_list or k in ("ref_text", "reference", "reference_content")
            else "equation"
            if k
            in (
                "interline_equation",
                "equation_interline",
                "equation",
                "formula",
                "display_equation",
                "equation_block",
            )
            else "note"
            if "footnote" in k or "aside" in k
            else "text"
        )
        text = render_text(row).strip()
        if kind == "reference" and NOTE_MARKER.match(clean(text)):
            # A numbered note can follow the bibliography in the same column.
            if re.search(r"(?i)\b(?:one|we|is|are|was|were|can|may)\b", text) and not re.search(
                r"\b(?:19|20)\d\d\b", text
            ):
                kind = "note"
        if kind == "equation":
            text = text.strip("$ \n")
        if text or kind == "equation":
            result.append(make(page, kind, text, rect))
    return result


def finalize(blocks):
    if not blocks:
        raise ValueError("没有可识别的内容，请检查文件或使用扫描识别。")
    seq = Counter()
    prev = None
    for b in blocks:
        seq[b["page"]] += 1
        b["id"] = f"p{b['page']}-{seq[b['page']]}"
        if b["kind"] == "text":
            # Keep original strings intact for verification. Repair a divided word only in the translation input.
            if prev and b["page"] <= prev["page"] + 1:
                a = re.search(r"([A-Za-z]{2,})-$", prev["source"])
                head = re.match(r"([a-z]{2,})\b", b["source"])
                if a and head:
                    left = prev["source"][: a.start()].rstrip()
                    prefix = a[1]
                    m = re.search(
                        r"(?:(?<=\.)\s+(The|An|A)|\s+(?:the|an|a)|\s+((?:[a-z]{3,}ing )?the (?:most|least)))$",
                        left,
                    )
                    if m:
                        prefix = m[0].strip() + " " + prefix
                        left = left[: m.start()]
                    if left:
                        prev["input"] = prev.get("input", prev["source"])[: -(len(prev["source"]) - len(left))]
                        b["input"] = prefix + b["source"]
                elif head and re.search(r"\s+(?:near|at|from|in|on|under|above) the$", prev["source"]):
                    line = prev.get("input", prev["source"])
                    left, prep, article = line.rsplit(maxsplit=2)
                    prev["input"] = left
                    b["input"] = prep + " " + article + " " + b["source"]
                elif re.match(r"(?:along|across|towards?|through|into|away from)\s", b["source"]):
                    # Chinese puts a direction before the verb. Let one request translate both.
                    line = prev.get("input", prev["source"])
                    verb = re.search(
                        r"\s+((?:grow|expand|spread|extend|move|travel|advance|propagate|flow|run)s?)$", line
                    )
                    if verb:
                        prev["input"] = line[: verb.start()]
                        b["input"] = verb[1] + " " + b["source"]
            prev = b
    return blocks


def parse_parts(parts, source=None):
    from contextlib import nullcontext

    import pymupdf as fitz

    with fitz.open(source) if source is not None else nullcontext() as original:
        return _parse_parts(parts, original)


def join_integral_tags(rows):
    """OCR may put the differential in the tag field and split off the printed number."""
    result = []
    for row in rows:
        prev = result[-1] if result else None
        if (
            prev
            and prev["kind"] == "equation"
            and row["kind"] == "text"
            and prev["page"] == row["page"]
            and prev["box"]
            and row["box"]
            and re.search(r"\\i{1,3}nt\b|\\i{1,3}nt_", prev["source"])
        ):
            tag = re.search(r"\\tag\s*\{\s*d\s*([a-zA-Zα-ωΑ-Ω])\s*\}\s*$", prev["source"])
            marker = re.fullmatch(r"\((\d+[a-z]?)\)|\[(\d+[a-z]?)\]", row["source"])
            x, y, right, bottom = prev["box"]
            a, b, c, e = row["box"]
            h = e - b
            if tag and marker and -h <= b - bottom <= h and a >= (x + right) / 2 and abs(c - right) <= 2 * h:
                head = prev["source"][: tag.start()].rstrip()
                tail = re.search(r"\\end\{(?:array|aligned|gathered)\}$", head)
                pos = tail.start() if tail else len(head)
                var = tag[1]
                if "α" <= var <= "ω" or "Α" <= var <= "Ω":
                    from .studio_glyphs import GREEK

                    if var in GREEK:
                        var = "\\" + GREEK[var]
                number = marker[1] or marker[0]
                prev["recognized"] = prev.get("recognized", prev["source"]) + " " + row["source"]
                prev["source"] = head[:pos] + r"\,\mathrm{d}" + var + head[pos:] + r"\tag{" + number + "}"
                prev["box"] = [x, y, max(right, c), max(bottom, e)]
                continue
        result.append(row)
    return result


def _parse_parts(parts, original):
    from .studio_glyphs import repair_spans

    blocks = []
    for part in parts:
        start, last = part["first"], part["last"]
        rows = list(pages(read_payload(Path(part["zip"]))))
        indexes = [n for n, *_ in rows]
        if sorted(set(indexes)) != indexes:
            raise ValueError("页码重复或顺序有误")
        for n, items, size, tr in rows:
            if not 0 <= n <= last - start or min(size) <= 0:
                raise ValueError("解析结果超出原文范围")
            raw = parse_page(n + start, items, size, tr)
            if original is not None:
                if not 1 <= n + start <= len(original):
                    raise ValueError("PDF 页码与解析结果不匹配")
                repair_spans(original[n + start - 1], items, size, tr)
                revised = parse_page(n + start, items, size, tr)
                for old, new in zip(raw, revised, strict=True):
                    if old["source"] != new["source"]:
                        new["recognized"] = old["source"]
                raw = revised
            blocks.extend(join_integral_tags(raw))
    return finalize(blocks)


def project(pdf, blocks, method, sha=None):
    import pymupdf as fitz

    with fitz.open(pdf) as doc:
        total = len(doc)
    if any(not 1 <= b["page"] <= total for b in blocks):
        raise ValueError("解析结果与 PDF 页码不符")
    return dict(version=1, sha=sha or fingerprint(pdf), pages=total, method=method, blocks=blocks)


def local_pdf(pdf):
    import pymupdf as fitz

    blocks, scans = [], []
    with fitz.open(pdf) as doc:
        for p in doc:
            seen = False
            for x0, y0, x1, y1, text, _, kind in p.get_text("blocks"):
                if kind != 0 or not text.strip():
                    continue
                seen = True
                rect = fitz.Rect(x0, y0, x1, y1) * p.rotation_matrix
                blocks.append(
                    make(p.number + 1, "text", text.strip(), box(rect, (p.rect.width, p.rect.height)))
                )
            if not seen:
                scans.append(p.number + 1)
    if scans:
        raise ValueError("以下页没有可提取的文字，请使用 MinerU 扫描识别：" + "、".join(map(str, scans[:15])))
    return project(pdf, finalize(blocks), "本地文字提取")


def save_project(work, doc):
    atomic(cache(work, doc["sha"], "edits"), doc)


def load_project(work, pdf):
    sha = fingerprint(pdf)
    for suffix in ("edits", "structure"):
        path = cache(work, sha, suffix)
        if path.is_file():
            data = json.loads(path.read_bytes())
            if data.get("sha") != sha or data.get("version") != 1:
                raise ValueError("项目指纹或版本不匹配")
            return data
    return None
