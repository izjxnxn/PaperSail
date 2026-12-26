"""Reconcile MinerU line spans with native PDF glyphs at the same coordinates.

Only the restricted one-line notation below is reconstructed. Radicals,
integrals, display equations and ambiguous matches stay in MinerU notation.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from statistics import median

import pymupdf as fitz

GREEK = dict(
    zip(
        "αβγδεζηθικλμνξπρστυφχψω",
        "alpha beta gamma delta varepsilon zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau upsilon phi chi psi omega".split(),
        strict=True,
    )
)
GREEK.update(
    {
        "∆": "Delta",
        "Δ": "Delta",
        "Γ": "Gamma",
        "ϕ": "varphi",
        "µ": "mu",
        "ε": "varepsilon",
        "±": "pm",
        "×": "times",
        "≈": "approx",
        "∂": "partial",
        "∇": "nabla",
        "Ω": "Omega",
        "≪": "ll",
        "≫": "gg",
    }
)
DOT = {"˙": "dot", "¨": "ddot", "\u0307": "dot", "\u0308": "ddot"}
PLAIN = r"[A-Za-z0-9=+(),./\-]"
CMD = r"\\[A-Za-z]+|[A-Za-z0-9=+(),./\-]"
SCRIPT = re.compile(r"([_^])\s*(?:\{([^{}]+)\}|(" + CMD + r"))")


@dataclass(frozen=True)
class Glyph:
    char: str
    x: float
    end: float
    y: float
    size: float
    bold: bool
    font: str = ""

    @property
    def center(self):
        return (self.x + self.end) / 2


def glyph_index(page):
    grid = defaultdict(list)
    for b in page.get_text("rawdict", flags=0)["blocks"]:
        for line in b["lines"]:
            if line["dir"] != (1.0, 0.0):
                continue
            for s in line["spans"]:
                if s.get("alpha") == 0:
                    # A scan's invisible search layer is another OCR guess, not printed evidence.
                    continue
                for c in s["chars"]:
                    if c["c"].isspace():
                        continue
                    x, _, end, _ = c["bbox"]
                    y = c["origin"][1]
                    g = Glyph(
                        c["c"],
                        x,
                        end,
                        y,
                        s["size"],
                        bool(s["flags"] & 16) or s["font"].startswith("CMBX"),
                        s["font"],
                    )
                    grid[int(y // 12)].append(g)
    return grid


def nearby(grid, r):
    return [
        g
        for i in range(int(r.y0 // 12), int((r.y1 + 2) // 12) + 1)
        for g in grid.get(i, ())
        if r.x0 - 0.55 <= g.center < r.x1 + 0.55 and r.y0 <= g.y - 0.23 * g.size <= r.y1 + 0.3
    ]


def ink(page, rect, zoom=6):
    pix = page.get_pixmap(clip=rect, matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, annots=False)
    data = pix.samples
    return [data[i : i + pix.width] for i in range(0, len(data), pix.stride)] if pix.width else []


def square(page, g):
    # Some symbol fonts have no Unicode map. Require a rendered, closed hollow square.
    if not 0 < g.size < 100 or not 0 < g.end - g.x < 2 * g.size:
        return False
    rows = ink(page, fitz.Rect(g.x, g.y - g.size * 0.9, g.end, g.y + 0.08 * g.size))
    pts = [(i, j) for j, row in enumerate(rows) for i, v in enumerate(row) if v < 150]
    if not pts:
        return False
    x, y = zip(*pts)
    w, h = max(x) - min(x) + 1, max(y) - min(y) + 1
    if min(w, h) < 9 or abs(w - h) > 0.16 * max(w, h):
        return False
    edges = [sum(v < 150 for v in rows[j][min(x) : max(x) + 1]) for j in (min(y) + 1, max(y) - 1)]
    edges.extend(sum(rows[j][i] < 150 for j in range(min(y), max(y) + 1)) for i in (min(x) + 1, max(x) - 1))
    return min(edges) > 0.76 * min(w, h) and not any(
        min(x) + 0.25 * w < i < min(x) + 0.75 * w and min(y) + 0.25 * h < j < min(y) + 0.75 * h for i, j in pts
    )


def no_bar(page, g):
    # Check the actual space above a capital, including rules drawn as vector paths.
    if not (2 < g.size < 100 and 0 < g.end - g.x < 2 * g.size):
        return False
    top = 0.95 if g.char.isdecimal() else 1.04
    rows = ink(page, fitz.Rect(g.x, g.y - top * g.size, g.end, g.y - 0.71 * g.size), zoom=10)
    return len(rows) >= 3 and all(sum(x < 170 for x in row) < len(row) * 0.38 for row in rows)


def atom(g):
    if g.char in GREEK:
        return "\\" + GREEK[g.char]
    if g.char == "−":
        return "-"
    if re.fullmatch(PLAIN, g.char):
        return g.char
    return ""


def layout_tokens(chars):
    """Return a linear formula with scripts attached by position, independent of drawing order."""
    if not chars or len(chars) > 100 or any(not atom(g) and g.char not in DOT for g in chars):
        return None
    normal = max(g.size for g in chars)
    if normal <= 0:
        return None
    base = median(g.y for g in chars if g.size > 0.9 * normal)
    main = []
    scripts = defaultdict(lambda: defaultdict(list))
    accents = {}
    for g in sorted(chars, key=lambda c: c.x):
        if g.char in DOT:
            continue
        diff = (g.y - base) / normal
        if g.size < 0.86 * normal and 0.075 < abs(diff) < 0.64:
            if not main or g.x - main[-1].end > normal:
                return None
            scripts[len(main) - 1]["_" if diff > 0 else "^"].append(atom(g))
        elif abs(diff) < 0.07:
            main.append(g)
        else:
            return None
    for d in (g for g in chars if g.char in DOT):
        matches = [i for i, g in enumerate(main) if g.x <= d.center <= g.end and g.char.isalpha()]
        if len(matches) != 1:
            return None
        accents[matches[0]] = DOT[d.char]
    return main, scripts, accents


def repair_math(tex, chars, page):
    tex = tex.strip()
    if not chars:
        return tex
    native = "".join(g.char for g in chars)
    if native.startswith("∕") and not any(ch in native for ch in "·⋅"):
        tex = re.sub(r"^\\boldsymbol\s*\{\s*\\cdot\s*\}\s*/", "/", tex)
    if native.isalpha() and re.fullmatch(r"[A-Za-z]{1,4}", native):
        tex = re.sub(r"^\\rvert\s+", "", tex)
    if native.startswith("i.e.,"):
        tex = re.sub(r"^\\displaystyle\s*\.\s*\.\s*,", r"\\mathrm{i.e.},", tex)
    if native.endswith("}") and re.fullmatch(r"[\d/,]+}", native) and "\\overline" in tex:
        # A wrapped numerical list may have a spurious bar in a fractional exponent.
        head = chars[0]
        if all(no_bar(page, g) for g in chars if g.size < 0.86 * head.size):
            items = []
            for g in chars[:-1]:
                if abs(g.y - head.y) < 0.07 * head.size and g.char != "/":
                    items.append([g.char, ""])
                elif items and items[-1][0].isdigit() and g.size < head.size * 0.86 and g.y < head.y:
                    items[-1][1] += g.char
                else:
                    break
            else:
                if any(power for _, power in items):
                    return "".join(x + ("^{" + power + "}" if power else "") for x, power in items) + r"\}"
    if any(g.font.startswith("STIXMathCalligraphy") for g in chars):
        # Only linear set expressions with a complete native alphabet can be reconstructed here.
        parts = []
        base = max(g.size for g in chars)
        baseline = median(g.y for g in chars if g.size > base * 0.9)
        for g in sorted(chars, key=lambda x: x.x):
            value = math_letter(g) or {"⊆": r"\subseteq", "∖": r"\setminus", "∀": r"\forall", "∈": r"\in"}.get(
                g.char
            )
            if g.char == "ℎ":
                value = "h"
            if not value and g.char not in ".,":
                break
            if g.size < 0.86 * base and parts:
                parts[-1] += ("_{" if g.y > baseline else "^{") + (value or g.char) + "}"
            else:
                parts.append(value or g.char)
        else:
            if parts:
                return " ".join(parts)
    if not re.search(r"\\(?:begin|text|array|matrix)", tex):
        tex = re.sub(r"(?<=\d)\s*\.\s*(?=\d)", ".", tex)
        tex = re.sub(r"(?<=\d)\s+(?=\d)", "", tex)
    if not any(g.char == ":" for g in chars):
        tex = re.sub(r"\\\s+:\s*(=)\s*\\\s+:", r"\1", tex)
    info = layout_tokens(chars)
    if not info:
        return tex
    main, scripts, accents = info
    if not main:
        return tex
    bar = re.fullmatch(r"\s*\{?\s*\\(?:bar|overline)\s*\{\s*([A-Z])\s*}\s*}?\s*(.*)", tex)
    if bar and main[0].char == bar[1] and bar[2].startswith(("(", "=")) and no_bar(page, main[0]):
        tex = bar[1] + " " + bar[2]
    if not scripts and not accents:
        return tex
    if re.search(r"\\(?![a-zA-Z])|[^\s{}\\_A-Za-z0-9^=+(),./~\-]", tex):
        return tex
    plain = SCRIPT.sub("", tex)
    backbone = [atom(g) for g in main]
    tokens = re.findall(CMD, plain)
    # A different base expression cannot be fixed by changing an index.
    if tokens != backbone and not (not SCRIPT.search(tex) and tokens == [atom(g) for g in chars if atom(g)]):
        return tex
    found = [
        (len(re.findall(CMD, SCRIPT.sub("", tex[: m.start()]))) - 1, m[1], tuple(re.findall(CMD, m[2] or m[3])))
        for m in SCRIPT.finditer(tex)
    ]
    expected = [(i, sign, tuple(group)) for i in sorted(scripts) for sign, group in scripts[i].items()]
    if sorted(found) == sorted(expected) and not accents:
        return tex
    if len(found) > len(expected):
        return tex
    parts = []
    for i, g in enumerate(main):
        value = atom(g)
        if i in accents:
            if g.bold:
                value = r"\mathbf{" + value + "}"
            value = "\\" + accents[i] + "{" + value + "}"
        for mark in ("_", "^"):
            if group := scripts.get(i, {}).get(mark):
                value += mark + "{" + " ".join(group) + "}"
        parts.append(value)
    return re.sub(r"(?<=\d) (?=\d)", "", " ".join(parts))


def dot_text(text, chars):
    for i, g in enumerate(chars):
        if g.char not in DOT:
            continue
        base = next((v for v in chars if v.x <= g.center <= v.end and v.char.isalpha()), None)
        if base is None:
            continue
        j = chars.index(base)
        start = min(i, j)
        if abs(i - j) != 1:
            continue
        while (
            start > 0
            and chars[start - 1].char in "−+-αβγδεζηθικλμνξπρστυφχψω"
            and chars[start].x - chars[start - 1].end < base.size * 0.28
        ):
            start -= 1
        prefix = "".join(v.char for v in chars[start : min(i, j)])
        alternatives = [base.char + g.char, g.char + base.char]
        if prefix or (len(base.char) == 1 and not re.search(r"[A-Za-z]" + re.escape(base.char), text)):
            alternatives.append(base.char)
        pat = (
            r"(?<![A-Za-z$])"
            + re.escape(prefix)
            + "(?:"
            + "|".join(map(re.escape, alternatives))
            + r")(?![A-Za-z˙¨$])"
        )
        if len(list(re.finditer(pat, text))) != 1:
            continue
        sym = atom(base)
        if not sym:
            continue
        if base.bold:
            sym = r"\mathbf{" + sym + "}"
        math = "".join(atom(v) for v in chars[start : min(i, j)]) + "\\" + DOT[g.char] + "{" + sym + "}"
        text = re.sub(pat, lambda m: "$" + math + "$", text, count=1)
    return text


def text_scripts(text, chars):
    """Promote a flattened isolated variable/index pair only with a native size and baseline change."""
    for i in range(1, len(chars)):
        g, small = chars[i - 1 : i + 1]
        if not g.char.isalpha() or not atom(g) or not small.char.isalnum() or not atom(small):
            continue
        if g.size <= 0 or not 0.4 < small.size / g.size < 0.86 or not 0.08 < abs(small.y - g.y) / g.size < 0.64:
            continue
        if not -0.25 * g.size < small.x - g.end < 0.3 * g.size:
            continue
        pat = r"(?<![\w$])" + re.escape(g.char + small.char) + r"(?![\w$])"
        if len(re.findall(pat, text)) == 1:
            mark = "_" if small.y > g.y else "^"
            math = atom(g) + mark + "{" + atom(small) + "}"
            text = re.sub(pat, lambda m: "$" + math + "$", text)
    return text


def math_letter(g):
    """Keep mathematical alphabets distinct, including variant Greek symbols and vector weight."""
    c = g.char
    # The STIX Math Calligraphy Type 1 CMap assigns the 26 Latin capitals from U+E22D.
    if g.font.startswith("STIXMathCalligraphy") and 0xE22D <= ord(c) < 0xE22D + 26:
        return r"\mathcal{" + chr(ord("A") + ord(c) - 0xE22D) + "}"
    if not 0x1D400 <= ord(c) <= 0x1D7FF:
        return ""
    parts = unicodedata.decomposition(c).split()
    if len(parts) != 2:
        return ""
    base = chr(int(parts[1], 16))
    special = {"ϖ": "varpi", "ϵ": "epsilon", "ϕ": "phi", "φ": "varphi", "Ξ": "Xi", "ϱ": "varrho"}
    cmd = special.get(base, GREEK.get(base))
    value = "\\" + cmd if cmd else base
    name = unicodedata.name(c, "")
    for style, macro in (("BOLD", "mathbf"), ("DOUBLE-STRUCK", "mathbb"), ("SCRIPT", "mathcal")):
        if style in name:
            return "\\" + macro + "{" + value + "}"
    return value


def native_line(chars):
    """Recover one horizontal line only, from visible PDF letters and their measured baselines."""
    if not chars or any(g.char == "�" for g in chars):
        return ""
    size = median(g.size for g in chars)
    if size <= 0:
        return ""
    base = median(g.y for g in chars)
    out = []
    last = None
    for g in sorted(chars, key=lambda a: a.x):
        if abs(g.y - base) > size * 0.65:
            return ""
        if last and g.x - last.end > size * 0.13:
            out.append(" ")
        value = g.char
        if g.size < size * 0.87 and abs(g.y - base) > size * 0.075 and value.isalnum():
            value = ("^{" if g.y < base else "_{") + value + "}"
        out.append(value)
        last = g
    return "".join(out)


def restore_letters(text, chars):
    # Use native type only for missing code points, broken word runs or split prose tags.
    broken = re.search(r"(?:\b[a-z] ){4,}", text)
    if text.count("<sub>") >= 3 and re.match(r"^\s*•", text):
        text = re.sub(r"</?sub>", "", text)
    if broken and len(chars) > 1.35 * len(text.replace(" ", "")):
        native = native_line(chars)
        if len(re.findall(r"[a-zA-Z]{3,}", native)) >= 2:
            text = native
    text = re.sub(r"<(sub|sup)>([^<>]*\b[A-Za-z]{2,}\s+[A-Za-z]{2,}[^<>]*)</\1>", r"\2", text)
    if not re.search(r"[�\ue000-\uf8ff\U0001d400-\U0001d7ff]", text):
        return text
    alphabet = [g for g in sorted(chars, key=lambda a: a.x) if 0x1D400 <= ord(g.char) <= 0x1D7FF]
    if "�" in text and len(alphabet) == text.count("�"):
        it = iter(alphabet)
        text = re.sub("�", lambda _: next(it).char, text)
    # A small asterisk can be completely absent in the extracted text.
    for g in chars:
        if g.char == "∗" and "∗" not in text:
            base = [v for v in alphabet if abs(v.end - g.x) < v.size * 0.2 and g.size < v.size * 0.86]
            if len(base) == 1 and text.count(base[0].char) == 1:
                tag = "sub" if g.y > base[0].y else "sup"
                text = text.replace(base[0].char, base[0].char + f"<{tag}>∗</{tag}>")
    symbols = {g.char: math_letter(g) for g in chars if ord(g.char) >= 0xE000}
    text = text.replace("<sup>̄</sup>", "̄")

    def render(m):
        tex = symbols.get(m[1])
        if not tex:
            return m[0]
        if m[2]:
            tex = r"\bar{" + tex + "}"
        if m[3]:
            tex += "_{*}" if m[3].startswith("<sub>") else "^{*}"
        return "$" + tex + "$"

    text = re.sub(r"([\ue000-\uf8ff\U0001d400-\U0001d7ff])(̄)?(<su[bp]>∗</su[bp]>)?", render, text)
    text = re.sub(r"\$([^$]+)\$([_^]\{[a-zA-Z0-9]+\})", r"$\1\2$", text)
    # Merge adjacent math letters and simple function arguments into one protected expression.
    text = text.replace("$$", " ")
    text = re.sub(r"\$([^$]+)\$\(\$([^$]+)\$\s*\)", r"$\1(\2)$", text)
    return text


def text_span(text, chars, page):
    if not chars:
        return text
    text = restore_letters(text, chars)
    # Only restore a missing f if native, co-located text contains that spelling.
    native = "".join(c.char for c in chars)

    def restore(m):
        s = m[0]
        if s in native:
            return s
        options = {s[:i] + "f" + s[i:] for i, ch in enumerate(s) if ch == "f" and s[:i] + "f" + s[i:] in native}
        return options.pop() if len(options) == 1 else s

    text = re.sub(r"\b[A-Za-z]{3,}\b", restore, text)
    if re.search(r"\(\s*\)", text):
        unknown = [
            g
            for i, g in enumerate(chars[1:-1], 1)
            if chars[i - 1].char == "(" and chars[i + 1].char == ")" and g.char in "�□"
        ]
        if len(unknown) == 1 and len(re.findall(r"\(\s*\)", text)) == 1 and square(page, unknown[0]):
            text = re.sub(r"\(\s*\)", "(□)", text)
    if "$" not in text:
        text = dot_text(text, chars)
        text = text_scripts(text, chars)
    if re.search("[A-Za-z]{2}$", text) and native.endswith(text[-2:] + "-"):
        text += "-"
    return text


def repair_spans(page, items, size, tr):
    from .studio_model import box

    grid = glyph_index(page)
    if not grid:
        return

    def walk(block):
        for child in block.get("blocks", []):
            walk(child)
        if page.rotation:
            return
        lines = block.get("lines", [])
        for line_no, line in enumerate(lines):
            spans = line.get("spans", [])
            if block.get("type") == "footnote" and spans and all(s["type"] == "text" for s in spans):
                # Several parsers detach small indices into extra spans, then append them at line end.
                bounds = box(line.get("bbox"), size, tr)
                if bounds:
                    region = fitz.Rect(bounds) * fitz.Rect(0, 0, 1, 1).torect(page.rect)
                    chars = nearby(grid, region)
                    native = native_line(chars)
                    if native and len(re.findall(r"[A-Za-z]{2,}", native)) >= 2:
                        spans = line["spans"] = [dict(spans[0], content=native, bbox=line["bbox"])]
            for i, s in enumerate(spans):
                t = s.get("content")
                if not t or not isinstance(t, str):
                    continue
                b = box(s.get("bbox"), size, tr)
                if not b:
                    continue
                rect = fitz.Rect(b) * fitz.Rect(0, 0, 1, 1).torect(page.rect)
                rect = rect * page.derotation_matrix
                chars = nearby(grid, rect)
                kind = s.get("type")
                if kind == "text":
                    s["content"] = text_span(t, chars, page)
                elif kind in ("inline_equation", "inline_formula", "equation_inline"):
                    native = "".join(g.char for g in chars)
                    after = spans[i + 1].get("content", "") if i + 1 < len(spans) else ""
                    # Check the complete printed word before inserting spaces around a roman fragment.
                    m = re.fullmatch(r"\\mathrm\s*\{\s*([a-z ]+)\s*\}", t)
                    if m and re.match("[a-z]{3}", after):
                        word = m[1].replace(" ", "") + re.match("[a-z]+", after)[0]
                        if page.search_for(word, clip=rect + (-3, -3, len(word) * rect.height, 3)):
                            s.update(type="text", content=" " + m[1].replace(" ", ""))
                            continue
                    if (
                        re.fullmatch("[a-z]{2,}[,.]?", native)
                        and r"\mathrm" in t
                        and not re.search(r"[_^]", t)
                        and max(c.y for c in chars) - min(c.y for c in chars) < 0.5
                    ):
                        if "".join(re.findall("[a-z]", t.replace(r"\mathrm", ""))) == native.rstrip(",."):
                            s.update(type="text", content=" " + native + " ")
                            continue
                    if len(native) == 3 and native[1:] in ("’s", "'s") and atom(chars[0]).startswith("\\"):
                        s.update(type="text", content="$" + atom(chars[0]) + "$’s")
                        continue
                    t = repair_math(t, chars, page)
                    if (
                        native.startswith("{")
                        and "}" not in native
                        and t.endswith(r"\}")
                        and i == len(spans) - 1
                        and line_no + 1 < len(lines)
                    ):
                        nxt = lines[line_no + 1].get("spans", [])
                        if nxt and nxt[0].get("content", "").rstrip().endswith(r"\}"):
                            edge = nearby(grid, rect + (0, 0, 3, 0))
                            if len(edge) > len(chars) and edge[len(chars)].char == ",":
                                t = t[:-2].rstrip() + ","
                    if t.endswith((".", ",")) and after.lstrip().startswith(t[-1]):
                        t = t[:-1].rstrip()
                    elif (
                        t.endswith(",")
                        and after
                        and re.match(r"\s*[A-Za-z]", after)
                        and chars
                        and chars[-1].char == ","
                    ):
                        t = t[:-1].rstrip()
                        spans[i + 1]["content"] = ", " + after.lstrip()
                    s["content"] = t

    for block in items:
        walk(block)
