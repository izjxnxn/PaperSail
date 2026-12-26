"""Semantic and layout regressions with independent notation and synthetic page geometry."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import pymupdf as pdf

from zotero_mineru.studio_export import append_word, export, inline, mathml, word_math
from zotero_mineru.studio_glyphs import Glyph, repair_math, square, text_span
from zotero_mineru.studio_model import Cells, finalize, make, parse_parts, project
from zotero_mineru.studio_translate import (
    check_target,
    term_matches,
    translate_row,
    translate_text,
)


def char(c, x, y=24, size=10, bold=False):
    return Glyph(c, x, x + 5, y, size, bold)


class NativeProofTests(unittest.TestCase):
    def setUp(self):
        self.pdf = pdf.open()
        self.addCleanup(self.pdf.close)
        self.page = self.pdf.new_page(width=420, height=320)

    def test_sub_and_sup_from_native_order(self):
        group = [char("a", 20), char("3", 25, 20, 7), char("z", 25, 26, 7)]
        for ocr in ("a", "a_{x}^3", "a_z", "a3z", "a^{z}_{3}"):
            self.assertEqual(repair_math(ocr, group, self.page), "a_{z}^{3}")
        self.assertEqual(repair_math("b_1", group, self.page), "b_1")
        self.assertEqual(repair_math("a^3_z", group, self.page), "a^3_z")

    def test_attach_to_correct_base(self):
        group = [char("p", 5), char("i", 10, 26, 7), char("+", 16), char("q", 22), char("j", 27, 26, 7)]
        self.assertEqual(repair_math("p_j+q_i", group, self.page), "p_{i} + q_{j}")
        # An expression with two different base variables must not be overwritten.
        self.assertEqual(repair_math("p_j+r_i", group, self.page), "p_j+r_i")

    def test_real_bar_and_false_bar(self):
        group = [char("X", 15), char("=", 21), char("1", 28)]
        self.page.insert_text((15, 24), "X", fontsize=10)
        original = r"\bar{X} = 1"
        self.assertEqual(repair_math(original, group, self.page), "X = 1")
        self.page.draw_line((15, 15), (21, 15), width=0.8)
        self.assertEqual(repair_math(original, group, self.page), original)

    def test_accent_overlap(self):
        g = [char("−", 10), char("β", 15), char("˙", 20), char("v", 20, bold=True)]
        self.assertEqual(text_span("−βv˙", g, self.page), r"$-\beta\dot{\mathbf{v}}$")
        self.assertEqual(text_span("−βv", g, self.page), r"$-\beta\dot{\mathbf{v}}$")
        self.assertEqual(text_span("v¨", [char("¨", 7), char("v", 7)], self.page), r"$\ddot{v}$")
        self.assertEqual(text_span("v˙", [char("v", 3), char("˙", 12)], self.page), "v˙")
        self.assertEqual(repair_math("q", [char("˙", 20), char("q", 20)], self.page), r"\dot{q}")

    def test_plain_and_markup_scripts(self):
        self.assertEqual(text_span("m2", [char("m", 10), char("2", 15, 20, 7)], self.page), "$m^{2}$")
        self.assertEqual(text_span("m2", [char("m", 10), char("2", 15)], self.page), "m2")
        data = Cells("<table><tr><td>H<sub>2</sub>O</td><td>x<sup>2</sup></td></tr></table>")
        text = " ".join(c["text"] for c in data.rows[0])
        self.assertEqual(inline(text), "H<sub>2</sub>O x<sup>2</sup>")
        from docx import Document

        para = Document().add_paragraph()
        append_word(para, text)
        self.assertTrue(any(r.font.superscript for r in para.runs))
        self.assertTrue(any(r.font.subscript for r in para.runs))

    def test_unknown_glyph_requires_ink(self):
        group = [char("(", 5), char("�", 10), char(")", 15)]
        self.assertEqual(text_span("( )", group, self.page), "( )")
        self.page.draw_rect(pdf.Rect(10.3, 18.5, 14.7, 22.9), width=0.5)
        self.assertTrue(square(self.page, group[1]))
        self.assertEqual(text_span("( )", group, self.page), "(□)")

    def test_word_native_derivative(self):
        from docx.oxml.ns import qn

        for tex, mark in [(r"\dot{q}_m", "\u0307"), (r"\ddot{v}_m", "\u0308")]:
            root = word_math(mathml(tex))
            self.assertEqual(next(root.iter(qn("m:chr"))).get(qn("m:val")), mark)
            self.assertEqual(len(list(root.iter(qn("m:sSub")))), 1)
            self.assertFalse(list(root.iter(qn("m:limUpp"))))

    def test_symbol_and_superscript_protection(self):
        client = Mock()
        client.chat.return_value = ("图例 (⟦M1⟧) 和 a⟦M2⟧", {})
        src = "Key (□) and a^{2}"
        self.assertEqual(translate_text(client, src, {}, {}), "图例 (□) 和 a^{2}")
        row = dict(source=src, kind="caption", id="a")
        self.assertRaises(ValueError, check_target, row, "图例 (●) 和 a^{2}")
        self.assertRaises(ValueError, check_target, row, "图例 (□) 和 a")

    def test_keep_direction_with_motion_verb(self):
        for first, second in [
            ("The wave propagates", "across the domain."),
            ("Fluid flows", "through the hole."),
        ]:
            rows = finalize([dict(kind="text", source=first, page=1), dict(kind="text", source=second, page=2)])
            self.assertEqual(rows[0]["input"] + " " + rows[1]["input"], first + " " + second)
            self.assertEqual(rows[1]["input"], first.split()[-1] + " " + second)
            self.assertEqual([r["source"] for r in rows], [first, second])
        rows = finalize(
            [
                dict(kind="text", source="The wave moves.", page=1),
                dict(kind="text", source="Across the domain.", page=2),
            ]
        )
        self.assertFalse(any("input" in r for r in rows))

    def test_continuation_uses_only_same_api_text(self):
        prev = dict(kind="text", source="The region expands", target="区域扩大", by="api", page=1)
        row = dict(kind="text", source="along the axis.", page=2, id="p2-1")
        doc = dict(blocks=[prev, dict(kind="figure"), row])
        client = Mock(display="api")
        client.chat.return_value = ("，方向沿轴线。", {})

        def context():
            translate_row(doc, row, client, {})
            return json.loads(client.chat.call_args.args[1])["context"]

        self.assertEqual(context()["translated_prefix"], prev["target"])
        for by in ["手动", "other_api"]:
            prev["by"] = by
            self.assertNotIn("translated_prefix", context())
        prev.update(by="api", source="The region expands.")
        self.assertNotIn("translated_prefix", context())
        prev.update(source="The region expands")
        row["page"] = 3
        self.assertNotIn("translated_prefix", context())

    def test_glossary_variants(self):
        terms = {
            "echelon cracks": "雁列裂纹",
            "microbranching instability": "微分叉失稳",
            "traction-free": "无表面力",
            "cat": "猫",
        }
        result = term_matches("Échelons cracks, micro-branching instabilities, tractionfree. Catalyst.", terms)
        self.assertEqual(set(result), set(terms) - {"cat"})

    def test_matching_positions_only(self):
        with tempfile.TemporaryDirectory() as temp:
            src = Path(temp) / "test.pdf"
            payload = Path(temp) / "layout.json"
            self.page.insert_text((30, 40), "k", fontsize=10)
            self.page.insert_text((35, 42), "p", fontsize=7)
            self.page.insert_text((300, 42), "x", fontsize=7)
            self.pdf.save(src)
            span = dict(type="inline_equation", bbox=[29, 30, 42, 45], content="k_q")
            payload.write_text(
                json.dumps(
                    dict(
                        pdf_info=[
                            dict(
                                page_size=[420, 320],
                                preproc_blocks=[
                                    dict(type="text", bbox=[29, 30, 42, 45], lines=[dict(spans=[span])])
                                ],
                            )
                        ]
                    )
                )
            )
            parts = [dict(first=1, last=1, zip=payload)]
            self.assertEqual(parse_parts(parts)[0]["source"], "$k_q$")
            row = parse_parts(parts, src)[0]
            self.assertEqual(row["source"], "$k_{p}$")
            self.assertEqual(row["recognized"], "$k_q$")

    def test_display_formula_keeps_vector_glyphs(self):
        with tempfile.TemporaryDirectory() as temp:
            src = Path(temp) / "origin.pdf"
            dest = Path(temp) / "result.pdf"
            self.page.insert_text((45, 45), "Source paragraph")
            self.page.insert_text((80, 159), "Q = 9")
            self.pdf.save(src)
            row = make(1, "text", "Source paragraph", [0.08, 0.06, 0.8, 0.22])
            row["target"] = "正文"
            equation = make(1, "equation", "Q = 9", [0.1, 0.4, 0.6, 0.6])
            export(project(src, finalize([row, equation]), "test"), src, dest, "pdf")
            with pdf.open(dest) as result:
                self.assertIn("Q = 9", result[0].get_text())
                self.assertNotIn("Source paragraph", result[0].get_text())

    def test_dense_table_uses_available_width(self):
        with tempfile.TemporaryDirectory() as temp:
            src = Path(temp) / "test.pdf"
            result = Path(temp) / "table.pdf"
            self.page.insert_text((10, 15), "Outside")
            self.pdf.save(src)
            html = "<table>" + ("<tr><td>Data</td><td>12.3</td><td>18.1</td></tr>" * 11) + "</table>"
            row = make(1, "table", "", [0.1, 0.1, 0.9, 0.5], cells=Cells(html).rows)
            row["target"] = "\n".join(["数据\t12.3\t18.1"] * 11)
            doc = project(src, finalize([row]), "test")
            self.assertEqual(export(doc, src, result, "pdf"), [])
            with pdf.open(result) as output:
                spans = output[0].get_texttrace()
                self.assertTrue(all(s["size"] >= 8 for s in spans))
                self.assertEqual(output[0].get_text().count("12.3"), 11)
                self.assertEqual(output[0].get_text().count("18.1"), 11)
