"""Page selection, hyphenation, formula placeholders and quality reporting."""
import json
import unittest
from unittest.mock import Mock

from translate_worker.segments import BATCH, SegmentReview, divisions
from zotero_mineru.clients import ServiceError
from zotero_mineru.translation import selected_pages, outcome


def page(text):
    result = Mock()
    result.get_text.return_value = {"blocks": [{"lines": [{"dir": (1, 0), "spans": [{"text": text}]}]}]}
    return result


class PaperTests(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(selected_pages(" 4，2–3,2, 6-7 ",7), [2,3,4,6,7])
        for bad in ("", "1,", "1.5", "0", "-2", "2-1", "8","1 2","1-99999999"):
            with self.subTest(value=bad), self.assertRaises(ServiceError):
                selected_pages(bad, 7)

    def test_physical_context_required(self):
        pages = [page("the crack front. The propaga-"),page("tion of elastic waves")]
        self.assertFalse(divisions(pages,[2,4]))
        review = SegmentReview(divisions(pages,[2,3]))
        rows = [{"input": "front. The propaga-", "id":9}, {"input":"tion of elastic waves", "id":3}]
        review.prepare(rows)
        self.assertEqual(rows, [{"input":"front.","id":9},{"input":"The propagation of elastic waves","id":3}])
        self.assertEqual(review.fix("phase- field observa- tion"), "phase- field observa- tion")
        self.assertEqual(review.fix("propaga- tion"), "propagation")
        self.assertFalse(divisions([page("phase-field phase-"),page("field equation")]))

    def test_cross_request_pair(self):
        review = SegmentReview(divisions([page("near the crack front. The propaga-"),page("tion of elastic waves")]))
        rows = [{"input":s, "layout_label":"plain text"} for s in ("near the crack front. The propaga-",
                                                                 "tion of elastic waves")]
        for row in reversed(rows):
            review.prepare([row])
        review.finish()
        self.assertEqual(rows[0]["input"], "near the crack front.")
        self.assertEqual(rows[1]["input"], "The propagation of elastic waves")
        self.assertEqual(dict(review.audit), {"joined":1})

    def test_article_inside_sentence_and_ambiguous_head(self):
        self.assertEqual(SegmentReview.split_prefix("examine the propaga-", "propaga"),
                         ("examine the", "propaga"))
        review = SegmentReview([("propaga","tion","front ends. The propaga-","tion of elastic waves",0),
                                ("reflec","tion","another example of reflec-","tion of elastic waves",0)])
        rows = [{"input":"front ends. The propaga-","layout_label":"plain text"}]
        review.prepare(rows)
        self.assertEqual(rows[0]["input"], "front ends. The propaga-")

    def test_superlative_stays_with_split_adjective(self):
        review = SegmentReview([("ad","vanced","keeping the most ad-","vanced point of the",11)])
        rows = [{"input":"move along <b1> keeping the most ad-"},{"input":"vanced point of the front"}]
        review.prepare(rows)
        self.assertEqual(rows[0]["input"],"move along <b1>")
        self.assertEqual(rows[1]["input"],"keeping the most advanced point of the front")

    def test_rate_limited_acp(self):
        from zotero_mineru.agent_client import failure
        with self.assertRaisesRegex(ServiceError, "限流"):
            failure(-32603, "Too many requests. Please try again later. (error code 710022004)")

    def test_missing_or_extra_markers_and_ids_rejected(self):
        review = SegmentReview([])
        prompt = BATCH + json.dumps([{"id":2,"input":"stress <b1> and {v4}"}])
        for bad in ([], [{"id":2,"output":""}], [{"id":3,"output":"应力 <b1> 和 {v4}"}],
                    [{"id":2,"output":"应力 {v4}"}], [{"id":2,"output":"应力 <b1> 和 {v4} {v4}"}],
                    [{"id":2,"output":"<b1> 和 {v4}"}]*2):
            with self.assertRaises(ValueError):
                review.review(prompt, lambda _:json.dumps(bad))
        answer = json.dumps([{"id":2,"output":"应力 <b1> 和 {v4}"}])
        self.assertEqual(review.review(prompt,lambda _:answer),answer)

    def test_glossary_only_applies_to_the_entire_cell_and_keeps_ids(self):
        review = SegmentReview([])
        review.table_terms = {"Impact":"冲击","Mass":"质量"}
        rows = [{"id":4,"input":"Impact","layout_label":"table_text"},
                {"id":5,"input":"Impact","layout_label":"plain text"},
                {"id":6,"input":"Impact speed","layout_label":"table_text"},
                {"id":7,"input":"Mass","layout_label":"table_text"}]
        def translate(request):
            pending = json.loads(request.rpartition(BATCH)[2])
            self.assertEqual([r["id"] for r in pending],[5,6])
            return json.dumps([dict(id=6,output="冲击速度"),dict(id=5,output="影响")])
        replies = json.loads(review.review(BATCH+json.dumps(rows),translate))
        self.assertEqual([r["output"] for r in replies],["冲击","影响","冲击速度","质量"])
        self.assertEqual(review.term_hits,2)
        result = review.review(BATCH+json.dumps(rows[:1]),lambda _:self.fail("no call required"))
        self.assertEqual(json.loads(result)[0]["output"],"冲击")

    def test_risks_exposed(self):
        review = SegmentReview([])
        review.check("90% at 150 Hz", "在150赫兹时为90%")
        self.assertFalse(review.audit)
        review.check("stress 150 MPa", "应力15MPa")
        self.assertEqual(review.audit["数值或单位有变化"],1)
        self.assertIn("150MPa", review.notes[0])
        self.assertIn("表格", outcome({"quality":{"warnings":["表格"]}})[1])

    def test_single_retranslation_also_checks_captions(self):
        review = SegmentReview([])
        text = "Now translate the following text:\n\nFIG. 3. <b1>contour plots at <b2>"
        with self.assertRaisesRegex(ValueError, "标记"):
            review.review(text, lambda _: "图3. <b1>等值线图")
        review.review(text, lambda _: "图3. 在<b2>处的<b1>等值线图")
        self.assertIn("FIG. 3.", review.notes[0])

    def test_protected_words_have_unambiguous_context(self):
        review = SegmentReview([])
        review.protected = {("and","coefficients"):{"Lamé"}}
        row = {"id":2,"input":"and <b4>coefficients <b5>"}
        prompt = BATCH+json.dumps([row])
        seen = []
        def translate(text):
            seen.append(text)
            return json.dumps([dict(id=2,output="和<b4>系数<b5>")])
        review.review(prompt,translate)
        self.assertIn("Lamé coefficients", seen[0])
        self.assertEqual(json.loads(seen[0].rpartition(BATCH)[2]),[row])
        review.protected[("and","coefficients")].add("Other")
        review.review(prompt,translate)
        self.assertNotIn("Lamé",seen[1])

    def test_formula_placeholders_still_get_protected_word_hints(self):
        review = SegmentReview([])
        review.protected = {("and","coefficients"):{"Lamé"}}
        prompt = BATCH + json.dumps([{"id":1,"input":"and {v4}coefficients {v5}"}])
        def send(text):
            self.assertIn("Lamé coefficients",text)
            return json.dumps([dict(id=1, output="和{v4}系数{v5}")])
        review.review(prompt,send)

    def test_author_year_references_on_mixed_page_and_continuation(self):
        from translate_worker.quality import author_year_regions
        import pymupdf as pdf
        def reference_regions(p):
            return author_year_regions([(pdf.Rect(line["bbox"]),line["spans"][0]["text"])
                                        for block in p.get_text("dict")["blocks"] for line in block["lines"]])
        with pdf.open() as doc:
            p = doc.new_page()
            p.insert_text((30,50), "As shown by Allen et al. (2017), these results apply to the material.")
            p.insert_text((30,80), "References")
            p.insert_text((30,105), "Allen, D. , 2017. A model for fracture.")
            p.insert_text((45,117), "Journal of Mechanics 10, 1-2.")
            p.insert_text((30,129), "Brown, K., Smith, C., 2018. Another example.")
            self.assertFalse(list(reference_regions(p)))
            p.insert_text((30,141), "Cruz, R . , 2020a. A third example.")
            p.insert_text((30,153), "Dunn, I., 2020b. A fourth example.")
            p.insert_text((30,165), "Appendix A. New results")
            regions = list(reference_regions(p))
            self.assertEqual(len(regions),1)
            self.assertLess(regions[0].y0,100)
            self.assertGreater(regions[0].y0,80)
            self.assertLess(regions[0].y1,160)
            p = doc.new_page()
            for i, author in enumerate(("Ali","Baker","Chen","Davis")):
                p.insert_text((30,55+13*i), f"{author}, F., 2018. A published paper.")
            self.assertEqual(len(list(reference_regions(p))),1)

    def test_original_english_prose_cannot_be_cached_as_success(self):
        row = {"id":1, "layout_label":"plain text",
               "input":"This section explains how to construct an external driving force for the material."}
        review = SegmentReview([])
        with self.assertRaisesRegex(ValueError, "英文"):
            review.validate([row], json.dumps([{"id":1,"output":row["input"]}]),record=False)
        review.check("A. Author, B. Researcher, 2020. Introduction to the study of the structure of the material.",
                     "A. Author, B. Researcher, 2020. Introduction to the study of the structure of the material.")

    def test_partial_page_prose_check_ignores_references_names_and_formulae(self):
        from translate_worker.segments import copied_prose
        source = "An external driving force is added to the phase-ﬁeld equation for this material."
        self.assertTrue(copied_prose(source, "上一段译文。\n"+source.replace("ﬁ", "fi")+"\n下一段译文。"))
        self.assertFalse(copied_prose(source, "在相场方程中引入外部驱动力。"))
        for text in ("A. Author, B. Researcher, 2020. Introduction to the study of the structure of the material.",
                     "A. Baker, B. Dalton and C. Dickens et al.", "x = u + v, F = 3 kN, P = 20 MPa"):
            self.assertFalse(copied_prose(text,text))

    def test_recheck_does_not_lose_a_matched_table_term(self):
        from types import SimpleNamespace
        review = SegmentReview([])
        review.set_table_terms([SimpleNamespace(source="Low-speed test",target="低速试验")])
        single = "Now translate the following text:\n\nLow speed test"
        self.assertEqual(review.review(single,lambda _: "常规翻译"),"常规翻译")
        row = {"id":0,"input":"Low speed test","layout_label":"table_text"}
        reply = review.review(BATCH+json.dumps([row]), lambda _:self.fail())
        self.assertEqual(json.loads(reply)[0]["output"], "低速试验")
        self.assertEqual(review.review(single,lambda _:self.fail()),"低速试验")
