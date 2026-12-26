"""Independent small documents for failures seen in mixed native and scanned articles."""

import json
import unittest
from unittest.mock import Mock

import pymupdf as pdf
from docx.oxml.ns import qn

from zotero_mineru.studio_export import inline, mathml, word_math
from zotero_mineru.studio_glyphs import (
    Glyph,
    glyph_index,
    math_letter,
    native_line,
    repair_math,
    repair_spans,
    restore_letters,
)
from zotero_mineru.studio_model import (
    finalize,
    join_integral_tags,
    page_blocks,
    parse_page,
)
from zotero_mineru.studio_translate import check_target, panel_parameter, translate_row


def glyph(c, x, y=21, size=10, font="Test"):
    return Glyph(c, x, x + 5, y, size, False, font)


def line(text):
    return dict(spans=[dict(type="text", content=text)])


class PaperRegressionTests(unittest.TestCase):
    def setUp(self):
        self.pdf = pdf.open()
        self.addCleanup(self.pdf.close)
        self.p = self.pdf.new_page(width=300, height=300)

    def test_old_search_layer_is_not_printed_evidence(self):
        self.p.insert_text((20, 45), "wrong", render_mode=3)
        self.p.insert_text((20, 90), "right")
        chars = [g.char for row in glyph_index(self.p).values() for g in row]
        self.assertEqual("".join(chars), "right")

    def test_native_math_alphabets_are_not_collapsed(self):
        letters = [glyph(c, 5 * i) for i, c in enumerate("𝜛𝜔𝝈")]
        self.assertEqual([math_letter(g) for g in letters], [r"\varpi", r"\omega", r"\mathbf{\sigma}"])
        self.assertEqual(restore_letters("�(�)", [glyph("𝛽", 1), glyph("𝑠", 10)]), r"$\beta(s)$")
        self.assertEqual(restore_letters("�(�)", letters), "�(�)")

    def test_recover_styled_subscript_star(self):
        chars = [glyph("𝑡", 3), glyph("∗", 8, 23, 7)]
        self.assertEqual(restore_letters("�", chars), "$t_{*}$")
        self.assertEqual(restore_letters("�", chars[:1]), "$t$")

    def test_calligraphy_is_font_specific(self):
        unknown = glyph("\ue22d", 10)
        self.assertFalse(math_letter(unknown))
        a = glyph("\ue22d", 10, font="STIXMathCalligraphy-Regular")
        self.assertEqual(math_letter(a), r"\mathcal{A}")
        expr = [a, glyph("⊆", 16), glyph("𝛺", 24)]
        self.assertEqual(repair_math("A", expr, self.p), r"\mathcal{A} \subseteq \Omega")

    def test_keep_subscript_in_roman_inline_expression(self):
        self.p.insert_text((20, 30), "z", fontsize=10)
        self.p.insert_text((25, 32), "i", fontsize=7)
        span = dict(type="inline_equation", bbox=[19, 20, 30, 34], content=r"z_{\mathrm{i}}")
        repair_spans(self.p, [dict(lines=[dict(spans=[span])])], [300, 300], None)
        self.assertEqual(span["type"], "inline_equation")
        self.assertIn("_", span["content"])

    def test_roman_prefix_and_free_word_follow_printed_spacing(self):
        for y, word, head, tail in [(30, "energy", "en", "ergy"), (80, "is stable", "is", "stable")]:
            self.p.insert_text((20, y), word, fontsize=10)
            box = list(self.p.search_for(head)[0])
            prefix = dict(type="inline_equation", bbox=box, content=r"\mathrm { " + " ".join(head) + " }")
            spans = [prefix, dict(type="text", content=tail)]
            repair_spans(self.p, [dict(lines=[dict(spans=spans)])], [300, 300], None)
            self.assertEqual(prefix["type"], "text")
            self.assertEqual(prefix["content"].lstrip() + tail, word)

    def test_note_lines_preserve_script_positions(self):
        chars = [glyph("9", 0, 18, 7), glyph("X", 6), glyph("3", 11, 22.5, 7), glyph("Z", 21)]
        self.assertEqual(native_line(chars), "^{9}X_{3} Z")
        self.assertEqual(native_line(chars + [glyph("z", 5, 38)]), "")

    def test_keep_only_numbered_notes_outside_content(self):
        block = dict(type="image", bbox=[0, 0, 150, 120])
        note = dict(
            type="page_footnote", bbox=[10, 180, 100, 200], lines=[line("<sup>3</sup>See the appendix.")]
        )
        page = dict(
            preproc_blocks=[block],
            discarded_blocks=[note, dict(note, bbox=[10, 35, 95, 45]), dict(note, lines=[line("p < 0")])],
        )
        rows = page_blocks(page)
        self.assertEqual([b["type"] for b in rows], ["image", "footnote"])
        self.assertEqual(page["discarded_blocks"][0]["type"], "page_footnote")

    def test_distinguish_endnote_from_reference(self):
        refs = [
            dict(type="ref_text", lines=[line(s)])
            for s in ("$^{4}$ We use a narrower beam.", "$^{5}$ Data from John Smith, 2005.")
        ]
        rows = parse_page(1, refs, (300, 300), None)
        self.assertEqual([r["kind"] for r in rows], ["note", "reference"])

    def test_subcaption_not_consumed_by_group_merge(self):
        children = [
            dict(type="chart_body", bbox=[20, 10, 140, 85]),
            dict(type="chart_caption", bbox=[25, 90, 100, 99], lines=[line("(a) Small load")]),
            dict(type="chart_caption", bbox=[10, 102, 150, 110], lines=[line("Figure 3. Loading.")]),
        ]
        rows = parse_page(1, [dict(type="chart", blocks=children)], (300, 300), None)
        self.assertEqual([b["kind"] for b in rows], ["figure", "caption", "caption"])
        self.assertEqual(rows[1]["source"], "(a) Small load")
        self.assertAlmostEqual(rows[0]["box"][3], 85 / 300)

    def test_above_chart_caption_precedes_chart(self):
        children = [
            dict(type="image_caption", bbox=[10, 12, 160, 20], lines=[line("Fig. 1. Sample.")]),
            dict(type="image_body", bbox=[20, 25, 135, 160]),
            dict(type="image_caption", bbox=[10, 165, 140, 180], lines=[line("Fig. 2. Result.")]),
        ]
        rows = parse_page(2, [dict(type="image", blocks=children)], (300, 300), None)
        self.assertEqual([r["kind"] for r in rows], ["caption", "figure", "caption"])

    def test_star_scripts_preserved_in_target_and_html(self):
        row = dict(id="x", source="A^{∗}, B_{α}", kind="text")
        check_target(row, row["source"])
        with self.assertRaises(ValueError):
            check_target(row, "A, B_{α}")
        self.assertEqual(inline(row["source"]), "A<sup>∗</sup>, B<sub>α</sub>")

    def test_native_nested_accent_and_radical(self):
        root = word_math(mathml(r"\sqrt{\frac{\bar{z}_i}{1+\dot{q}^2}}"))
        for tag in ["m:bar", "m:acc", "m:rad", "m:f"]:
            self.assertTrue(list(root.iter(qn(tag))), tag)

    def test_differential_extracted_as_equation_number(self):
        expr = r"\begin{array}{l}\int_0^1 g(t)\end{array}\tag{dt}"
        eq = dict(kind="equation", page=3, source=expr, box=[0.1, 0.2, 0.5, 0.3])
        num = dict(kind="text", page=3, source="(12b)", box=[0.47, 0.303, 0.51, 0.32])
        rows = join_integral_tags([eq.copy(), num])
        self.assertEqual(len(rows), 1)
        self.assertIn(r"\,\mathrm{d}t\end{array}\tag{12b}", rows[0]["source"])
        self.assertEqual(rows[0]["box"], [0.1, 0.2, 0.51, 0.32])
        self.assertEqual(len(join_integral_tags([eq, dict(num, page=4)])), 2)
        self.assertEqual(len(join_integral_tags([eq, dict(num, box=[0.1, 0.5, 0.2, 0.52])])), 2)
        self.assertEqual(len(join_integral_tags([dict(eq, source=r"x+y\tag{dt}"), num])), 2)
        self.assertEqual(len(join_integral_tags([dict(eq, source=r"\int f(x)dx\tag{A}"), num])), 2)

    def test_keep_parameter_panels_and_translate_captions(self):
        for text in ["(d) COD = 2.00 mm", "(a) $q=2$", "(c) α(d) = d2"]:
            self.assertTrue(panel_parameter(text))
        self.assertFalse(panel_parameter("(a) Deformation at $q=2$"))
        self.assertFalse(panel_parameter("(b) Stress = 1.0 MPa"))

    def test_preserve_contributor_name_but_translate_role(self):
        client = Mock()
        client.chat.return_value = ("数据分析。", {})
        row = dict(id="x", source="J. Smith: Formal analysis.", kind="text", page=1)
        self.assertEqual(translate_row(dict(blocks=[row]), row, client, {}), "J. Smith：数据分析。")
        self.assertEqual(json.loads(client.chat.call_args.args[1])["text"], "Formal analysis.")

    def test_directional_phrase_and_equation_context(self):
        rows = finalize(
            [
                dict(kind="text", source="Place the gauge near the", page=1),
                dict(kind="text", source="tip of the specimen.", page=2),
            ]
        )
        self.assertEqual(rows[1]["input"], "near the tip of the specimen.")
        self.assertEqual(rows[0]["input"], "Place the gauge")
        rows.insert(1, dict(kind="equation"))
        client = Mock()
        client.chat.return_value = ("在试件尖端附近。", {})
        translate_row(dict(blocks=rows), rows[2], client, {})
        self.assertTrue(
            json.loads(client.chat.call_args.args[1])["context"]["before"].endswith("[displayed equation]")
        )
