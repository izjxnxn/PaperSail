"""Offline publishing from a saved studio project. All media comes from the original PDF."""

from __future__ import annotations

import json
import os
import re
import uuid
import xml.etree.ElementTree as ET
from base64 import b64encode
from functools import lru_cache
from html import escape
from io import BytesIO
from pathlib import Path

import pymupdf as pdf

from .markdown import fingerprint
from .studio_model import KINDS, MATH, SCRIPT_TEXT


def rectangle(page, row):
    a, b, c, d = row["box"]
    w, h = page.rect.width, page.rect.height
    return pdf.Rect(a * w, b * h, c * w, d * h)


def picture(page, row):
    if not row.get("box"):
        return None
    clip = rectangle(page, row) + (-2, -2, 2, 2)
    zoom = min(3, 2000 / max(clip.width, clip.height))
    return page.get_pixmap(clip=clip, matrix=pdf.Matrix(zoom, zoom), annots=False).tobytes("png")


def encoded(data):
    return "data:image/png;base64," + b64encode(data).decode("ascii")


def unmath(text):
    text = text.strip()
    if text.startswith(("\\(", "\\[")):
        return text[2:-2]
    return text.strip("$ ")


@lru_cache(maxsize=512)
def mathml(tex):
    from latex2mathml.converter import convert

    if (
        not tex
        or len(tex) > 4096
        or re.search(r"\\(?:href|url|include|html|class|style|def|newcommand|require)", tex)
    ):
        return ""
    try:
        value = convert(tex)
        # Only include plain MathML. Do not pass links, events or raw markup to a reader.
        for node in ET.fromstring(value).iter():
            if not node.tag.startswith("{http://www.w3.org/1998/Math/MathML}m") or any(
                re.search(r"(?i)href|src|style|^on", k) for k in node.attrib
            ):
                return ""
        return value
    except Exception:
        return ""


def pieces(value):
    pos = 0
    for m in MATH.finditer(value):
        if pos < m.start():
            lead = value[pos : m.start()]
            yield False, lead + (" " if re.search(r"[A-Za-z]$", lead) else "")
        yield True, unmath(m[0])
        pos = m.end()
        if re.match(r"[A-Za-z]", value[pos:]):
            yield False, " "
    if pos < len(value):
        yield False, value[pos:]


@lru_cache(maxsize=256)
def formula_image(tex):
    import ziamath

    ml = mathml(tex)
    if not ml:
        return None
    try:
        ziamath.config.svg2 = False
        svg = ziamath.Math(ml, size=32).svg()
        with pdf.open(stream=svg.encode(), filetype="svg") as d:
            p = d[0]
            if p.rect.width > 3000 or p.rect.height > 600:
                return None
            # Render from the vector paths at print resolution, keeping the same size in points.
            zoom = min(3, 4096 / max(1, p.rect.width, p.rect.height))
            pix = p.get_pixmap(matrix=pdf.Matrix(zoom, zoom))
            if pix.color_count() > 1:
                return encoded(pix.tobytes("png")), pix.width / (32 * zoom), pix.height / (32 * zoom)
    except Exception:
        return None


def inline(text, point=None):
    out = []
    for formula, value in pieces(text):
        if not formula:

            def script(m):
                tag = "sup" if m[0][0] == "^" else "sub"
                return f"<{tag}>{m[0][2:-1]}</{tag}>"

            out.append(re.sub(SCRIPT_TEXT, script, escape(value).replace("\n", "<br>")))
        elif point:
            image = formula_image(value)
            if image:
                uri, w, h = image
                unit = point * min(0.92, 1.7 / h)
                out.append(f'<img style="width:{w * unit:.2f}pt;height:{h * unit:.2f}pt" src="{uri}">')
            else:
                out.append(escape(value))
        else:
            out.append(mathml(value) or escape(value))
    return "".join(out)


def cells(row, translated):
    lines = row["target"].split("\n") if translated and row["target"] else []
    for i, line in enumerate(row["cells"]):
        values = lines[i].split("\t") if lines else [c["text"] for c in line]
        yield [dict(c, text=s) for c, s in zip(line, values, strict=True)]


def table_html(row, translated, point=None):
    data = ["<table>"]
    for line in cells(row, translated):
        data.append("<tr>")
        for c in line:
            tag = "th" if c["header"] else "td"
            data.append(
                f'<{tag} rowspan="{c["rowspan"]}" colspan="{c["colspan"]}">{inline(c["text"], point)}</{tag}>'
            )
        data.append("</tr>")
    return "".join(data) + "</table>"


def original_panel(row):
    return (
        row["kind"] == "caption"
        and row.get("box")
        and row["source"] == row.get("target")
        and re.match(r"^\([a-zA-Z]\)", row["source"])
        and "=" in row["source"]
    )


def title(doc):
    row = next((b for b in doc["blocks"] if b["kind"] == "title"), None)
    return (row["target"] or row["source"]) if row else "论文双语译稿"


def index_label(rows, i):
    row = rows[i]
    if row["kind"] in ("figure", "table") and i + 1 < len(rows) and rows[i + 1]["kind"] == "caption":
        return rows[i + 1]["source"][:45]
    return KINDS[row["kind"]] + " " + (row["source"][:38] or row["id"])


def web(doc, src, path, point):
    rows = doc["blocks"]
    name = escape(title(doc))
    css = """*{box-sizing:border-box}body{margin:0;background:#f4f6fa;color:#15263e;font:16px/1.8 system-ui,'Microsoft YaHei',sans-serif}
main{max-width:1230px;margin:auto;padding:3vw}header{border-bottom:2px solid #244775;margin-bottom:20px}
nav{position:sticky;top:0;background:#f4f6fa;padding:10px 0;z-index:2}a{color:#175dab;margin-right:14px;text-decoration:none}
h1{font:700 1.95em/1.35 system-ui;margin:.55em 0}h2{font-size:1.2em}small,summary{color:#46607b}
summary{cursor:pointer}section{scroll-margin-top:90px}article{scroll-margin-top:86px;background:white;padding:18px 24px;margin:0 0 2px;overflow-wrap:anywhere}
article:target{outline:2px solid #608fbe}.pair{display:grid;grid-template-columns:1fr 1fr;gap:26px}.pair>div{min-width:0;overflow:auto}.en{font-family:Georgia,serif;color:#37475b}.zh{color:#11294c}
img{display:block;margin:10px auto;max-width:100%;max-height:65vh}table{border-collapse:collapse}th,td{border:1px solid #bfcbda;padding:4px}
figure{position:relative;margin:auto;width:fit-content}figure img{max-height:none;margin:0}figure span{position:absolute;background:#ffcf453d;outline:2px solid orange}
math{font-size:1.05em}pre{white-space:pre-wrap}button{padding:.45em 1em;border:1px solid #b8c6d5;background:white;border-radius:6px;cursor:pointer}
body.zh .en,body.en .zh{display:none}body.zh .pair,body.en .pair{display:block}
@media(max-width:700px){.pair{display:block}.zh{margin-top:12px}article{padding:12px}nav{position:static}}
@media print{nav,button,summary{display:none}body{background:white}article{break-inside:avoid}img{max-height:400px}}"""
    with path.open("x", encoding="utf-8") as out:
        put = out.write
        put(
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        )
        put(
            "<title>"
            + name
            + "</title><style>"
            + css
            + f"main{{font-size:{point + 5}pt}}</style><main><header><small>PaperSail　·　双语译稿</small><h1>"
            + name
            + "</h1></header>"
        )
        put(
            "<nav><button onclick=\"document.body.className=''\">双语</button> <button onclick=\"document.body.className='zh'\">中文</button> <button onclick=\"document.body.className='en'\">原文</button>　"
        )
        for n in range(1, len(src) + 1):
            put(f'<a href="#p{n}">{n}</a>')
        put("</nav><details><summary>图表与公式索引</summary>")
        for i, b in enumerate(rows):
            if b["kind"] in ("figure", "table", "equation"):
                put(f'<a href="#{b["id"]}">第 {b["page"]} 页　{escape(index_label(rows, i))}</a><br>')
        put("</details>")
        for page in src:
            n = page.number + 1
            put(f'<section id="p{n}"><h2>原文第 {n} 页</h2>')
            preview = page.get_pixmap(
                matrix=pdf.Matrix(1150 / page.rect.width, 1150 / page.rect.width), annots=False
            )
            put(
                f'<details id="view{n}"><summary>查看原页与选中区域</summary><figure><img alt="第 {n} 页" src="{encoded(preview.tobytes("jpg"))}"><span hidden></span></figure></details>'
            )
            for b in (r for r in rows if r["page"] == n):
                k = b["kind"]
                put(f'<article id="{b["id"]}"><small>{KINDS[k]}　{b["id"]}</small>　')
                if b["box"]:
                    put(f'<button onclick="locate({n},{json.dumps(b["box"])})">定位原文</button>')
                if k in ("figure", "equation", "table") or original_panel(b):
                    media = picture(page, b)
                    if media:
                        put(f'<img alt="{KINDS[k]}" src="{encoded(media)}">')
                    if k == "equation":
                        put("<details><summary>LaTeX</summary><pre>" + escape(b["source"]) + "</pre></details>")
                    elif not media and not b.get("cells"):
                        put("未提供区域坐标，请查看原页")
                if k == "table" and b["cells"]:
                    put(
                        '<div class="pair"><div class="en">'
                        + table_html(b, False)
                        + '</div><div class="zh">'
                        + table_html(b, True)
                        + "</div></div>"
                    )
                elif k not in ("figure", "table", "equation") and not original_panel(b):
                    if b["target"]:
                        put(
                            '<div class="pair"><div class="en">'
                            + inline(b.get("input", b["source"]))
                            + '</div><div class="zh">'
                            + inline(b["target"])
                            + "</div></div>"
                        )
                    else:
                        put("<div>" + inline(b["source"]) + "</div>")
                put("</article>")
            put("</section>")
        put(
            """</main><script>function locate(n,b){let v=document.getElementById("view"+n),s=v.querySelector("span");v.open=true;s.hidden=false;Object.assign(s.style,{left:b[0]*100+"%",top:b[1]*100+"%",width:(b[2]-b[0])*100+"%",height:(b[3]-b[1])*100+"%"});s.scrollIntoView({block:"center"})}</script></html>"""
        )


def word_math(ml):
    import mathml2omml
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import qn

    ns = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
    omml = mathml2omml.convert(ml).replace("<m:oMath>", f"<m:oMath {ns}>", 1)
    # Some mathml2omml builds close the property node with the parent tag for stretchy accents.
    omml = omml.replace("</m:groupChr><m:e>", "</m:groupChrPr><m:e>")
    root = parse_xml(omml)
    for group in list(root.iter(qn("m:groupChr"))):
        char = group.find(qn("m:groupChrPr") + "/" + qn("m:chr"))
        element = group.find(qn("m:e"))
        if char is not None and element is not None and char.get(qn("m:val")) == "¯":
            bar = OxmlElement("m:bar")
            props = OxmlElement("m:barPr")
            pos = OxmlElement("m:pos")
            pos.set(qn("m:val"), "top")
            props.append(pos)
            bar.extend([props, element])
            group.getparent().replace(group, bar)
    # A time derivative is an accent on the base, not a limit above the entire expression.
    for limit in list(root.iter(qn("m:limUpp"))):
        upper = limit.find(qn("m:lim"))
        base = limit.find(qn("m:e"))
        if upper is None or base is None:
            continue
        mark = {"˙": "\u0307", "¨": "\u0308", "―": "\u0305"}.get("".join(upper.itertext()))
        if not mark:
            continue
        accent = OxmlElement("m:acc")
        props = OxmlElement("m:accPr")
        char = OxmlElement("m:chr")
        char.set(qn("m:val"), mark)
        props.append(char)
        accent.extend([props, base])
        limit.getparent().replace(limit, accent)
    return root


def append_word(p, text):

    for formula, value in pieces(text):
        if formula:
            ml = mathml(value)
            if ml:
                try:
                    p._p.append(word_math(ml))
                    continue
                except Exception:
                    pass
            p.add_run("$" + value + "$")
        else:
            pattern = "(" + SCRIPT_TEXT + ")"
            for fragment in re.split(pattern, value):
                if re.fullmatch(pattern, fragment):
                    run = p.add_run(fragment[2:-1])
                    if fragment[0] == "^":
                        run.font.superscript = True
                    else:
                        run.font.subscript = True
                elif fragment:
                    p.add_run(fragment)


def native_table(doc, rows):
    from docx.oxml.ns import qn
    from docx.shared import Pt

    occupied = set()
    specs = []
    for i, line in enumerate(rows):
        col = 0
        for c in line:
            while (i, col) in occupied:
                col += 1
            end = min(len(rows), i + c["rowspan"])
            right = col + c["colspan"]
            if right > 120 or len(occupied) > 30000:
                raise ValueError("表格过大，请导出 HTML 检查")
            specs.append((i, col, end - 1, right - 1, c))
            occupied.update((y, x) for y in range(i, end) for x in range(col, right))
            col = right
    if not specs:
        return
    w = max(x for y, x in occupied) + 1
    if w * len(rows) > 30000:
        raise ValueError("表格过大，请导出 HTML 检查")
    # Word treats adjacent w:tbl elements as a single table if there is no intervening paragraph.
    body = doc._element.body
    if len(body) > 1 and body[-2].tag == qn("w:tbl"):
        spacer = doc.add_paragraph()
        spacer.paragraph_format.line_spacing = Pt(3)
        spacer.paragraph_format.space_after = Pt(0)
    table = doc.add_table(rows=len(rows), cols=w)
    table.style = "Table Grid"
    grid = table._cells
    for i, j, k, l, c in specs:
        cell = grid[i * w + j]
        if i != k or j != l:
            cell = cell.merge(grid[k * w + l])
        cell.paragraphs[0].paragraph_format.space_after = Pt(2)
        append_word(cell.paragraphs[0], c["text"])


def word(doc, src, path, point):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    d = Document()
    section = d.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.25)
    section.top_margin = section.bottom_margin = Cm(2)
    d.core_properties.title = title(doc)
    for name, size, color in (
        ("Normal", point, "16283D"),
        ("Title", 21, "000000"),
        ("Heading 1", 14, "1C517F"),
        ("Caption", point - 1, "38526A"),
    ):
        style = d.styles[name]
        style.font.name = "Cambria"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color)
        style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑" if name != "Normal" else "宋体")
        style.paragraph_format.line_spacing = 1.23
        style.paragraph_format.space_after = Pt(6)
        style.font.italic = False
    section.header.paragraphs[0].add_run(
        "PaperSail     /     论文双语译稿"
    ).font.color.rgb = RGBColor.from_string("536C86")
    append_word(d.add_paragraph(style="Title"), title(doc))
    last = None
    for row in doc["blocks"]:
        page, kind = row["page"], row["kind"]
        if page != last:
            d.add_heading(f"原文第 {page} 页", level=1)
            last = page
        if kind == "table" and row["cells"]:
            native_table(d, list(cells(row, False)))
            if row["target"]:
                d.add_paragraph("译表", "Caption")
                native_table(d, list(cells(row, True)))
        elif kind == "equation" and row["source"]:
            expr = row["source"]
            tag = re.search(r"\\tag\s*\{([^}]+)\}", expr)
            if tag:
                expr = expr[: tag.start()] + expr[tag.end() :]
            p = d.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            append_word(p, "$" + expr + "$")
            if tag:
                label = tag[1].strip()
                if not re.fullmatch(r"\[.+\]|\(.+\)", label):
                    label = "(" + label + ")"
                p.add_run("    " + label)
        elif kind in ("figure", "table", "equation") or original_panel(row):
            data = picture(src[page - 1], row)
            if data:
                p = d.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r = rectangle(src[page - 1], row)
                minimum = 2 if original_panel(row) else 7
                p.add_run().add_picture(
                    BytesIO(data), width=Cm(min(14, 16 * r.width / r.height, max(minimum, r.width * 0.041)))
                )
                p.paragraph_format.keep_with_next = True
            else:
                d.add_paragraph(f"请查看原文第 {page} 页的{KINDS[kind]}")
        else:
            style = "Caption" if kind in ("caption", "reference", "note") else "Normal"
            p = d.add_paragraph(style=style)
            append_word(p, row.get("input", row["source"]))
            for run in p.runs:
                run.font.color.rgb = RGBColor.from_string("465D72")
                run.font.size = Pt(max(8, point - 1))
            if (
                row["target"]
                and row["target"] != row["source"]
                and not (kind == "title" and row["target"] == title(doc))
            ):
                p.paragraph_format.keep_with_next = True
                append_word(d.add_paragraph(style=style), row["target"])
    d.save(path)


def fixed(doc, src, path, point, dual):
    """Recompose changed areas only. A flattened facsimile avoids duplicate selectable English under Chinese."""
    warnings = []
    with pdf.open() as out:
        for p in src:
            rows = [
                b
                for b in doc["blocks"]
                if b["page"] == p.number + 1 and b["target"] and b["target"] != b["source"]
            ]
            if any(not b["box"] for b in rows):
                raise ValueError("有译文缺少区域坐标，请改用双语 HTML、Word 或导入 layout.json。")
            w, h = p.rect.width, p.rect.height
            dest = out.new_page(width=w * (2 if dual else 1), height=h)
            if dual:
                dest.show_pdf_page(pdf.Rect(w, 0, 2 * w, h), src, p.number)
            if not rows:
                dest.show_pdf_page(pdf.Rect(0, 0, w, h), src, p.number)
                continue
            zoom = min(2.5, 4000 / max(w, h))
            matrix = pdf.Matrix(zoom, zoom)
            background = p.get_pixmap(matrix=matrix, annots=False)
            local = [b for b in doc["blocks"] if b["page"] == p.number + 1 and b["box"]]
            for row in rows:
                r = rectangle(p, row)
                if row["kind"] == "table":
                    # MinerU can place the ends of horizontal rules just outside its table box.
                    r = (r + (-1.5, 0, 1.5, 0)) & p.rect
                elif row["kind"] == "title":
                    # Large scanned headings can lose the descenders at the bottom of the OCR box.
                    pad = min(3, r.height * 0.08)
                    expanded = (r + (-pad, -pad, pad, pad)) & p.rect
                    if not any(
                        other is not row and expanded.intersects(rectangle(p, other)) for other in local
                    ):
                        r = expanded
                background.set_rect((r * matrix).irect, (255, 255, 255))
            dest.insert_image(pdf.Rect(0, 0, w, h), pixmap=background, keep_proportion=False)
            # Restore original vector strokes and font glyphs in protected regions at 1:1.
            # Avoid overlaying a caption or another translated region when boxes overlap.
            if not p.rotation:
                translated = [rectangle(p, row) for row in rows]
                for item in local:
                    if item["kind"] not in ("equation", "figure") and not original_panel(item):
                        continue
                    region = rectangle(p, item)
                    # Small OCR corner intersections need not rasterize the entire adjacent equation.
                    for other in translated:
                        overlap = region & other
                        if not overlap.is_empty and overlap.width < min(4, region.width * 0.04):
                            if other.x0 < region.x0:
                                region.x0 = other.x1
                            elif other.x1 > region.x1:
                                region.x1 = other.x0
                    if any(region.intersects(r) for r in translated):
                        continue
                    dest.draw_rect(region, color=None, fill=(1, 1, 1))
                    dest.show_pdf_page(region, src, p.number, clip=region)
            for row in rows:
                rect = rectangle(p, row)
                size = point * (1.28 if row["kind"] == "title" else 0.87 if row["kind"] == "caption" else 1)
                content = table_html(row, True, size) if row["kind"] == "table" else inline(row["target"], size)
                css = (
                    "body{margin:0;padding:0;font-family:sans-serif;line-height:1.38;color:#152134;font-size:"
                    + str(size)
                    + "pt}"
                    "table{border-collapse:collapse}td,th{border:.4pt solid #8092a6;padding:1pt}"
                )
                if row["kind"] != "table" and rect.height < 1.38 * size:
                    css += "body{line-height:1.08}"
                if row["kind"] == "title":
                    css += "body{text-align:center;font-weight:bold}"
                elif row["kind"] == "table":
                    # A caption-sized table should not inherit paragraph leading. Fill the real
                    # width before shrinking the whole grid, including the math in each header.
                    tight = rect.height / len(row["cells"]) < 1.6 * size
                    leading, pad = (1.1, 0.25) if tight else (1.22, 0.65)
                    gap = 1.8 if rect.width / max(map(len, row["cells"])) > 4 * size else 0.7
                    css += (
                        "table{width:100%}td,th{vertical-align:middle;"
                        f"line-height:{leading};padding:{pad}pt {gap}pt;border-width:.32pt;}}"
                    )
                spare, scale = dest.insert_htmlbox(rect, content, css=css)
                if spare < 0:
                    raise ValueError(f"{row['id']} 超出可用版面，未导出。请缩短译文。")
                if size * scale < (8 if row["kind"] == "table" else 6.8):
                    warnings.append(f"{row['id']} 字号缩至 {size * scale:.1f} pt")
        out.subset_fonts()
        out.save(path, garbage=4, deflate=True)
    return warnings


def export(doc, source, destination, mode, point=10):
    if fingerprint(source) != doc["sha"]:
        raise ValueError("PDF 已变化，请重新打开原文")
    path = Path(destination)
    if path.resolve() == Path(source).resolve() or path.exists() and path.samefile(source):
        raise ValueError("不能覆盖原文")
    tmp = path.with_name("." + uuid.uuid4().hex + path.suffix)
    warnings = []
    try:
        with pdf.open(source) as src:
            if len(src) != doc["pages"]:
                raise ValueError("原文页数与项目不符")
            if mode == "html":
                web(doc, src, tmp, point)
            elif mode == "docx":
                word(doc, src, tmp, point)
            elif mode in ("pdf", "dual"):
                warnings = fixed(doc, src, tmp, point, mode == "dual")
            elif mode == "json":
                tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf8")
            elif mode in ("md", "txt"):
                with tmp.open("x", encoding="utf8") as out:
                    for b in doc["blocks"]:
                        prefix = "### " if mode == "md" else ""
                        out.write(f"{prefix}第 {b['page']} 页 · {KINDS[b['kind']]} · {b['id']}\n\n")
                        if mode == "md" and b["kind"] in ("figure", "table", "equation"):
                            data = picture(src[b["page"] - 1], b)
                            if data:
                                out.write(f"![{b['id']}]({encoded(data)})\n\n")
                        for text in (b.get("input", b["source"]), b["target"]):
                            if text:
                                out.write((text.replace("<", "&lt;") if mode == "md" else text) + "\n\n")
            else:
                raise ValueError("未知格式")
        if mode == "dual":
            from translate_worker.quality import restore_links

            links = restore_links(source, tmp)
            for reason, count in links["skipped"].items():
                warnings.append(f"{count} 个链接未恢复，{reason}")
        os.replace(tmp, path)
        return warnings
    finally:
        tmp.unlink(missing_ok=True)
