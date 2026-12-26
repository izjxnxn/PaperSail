"""Tests for the standalone and Zotero-backed structured editor."""

import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock

from zotero_mineru.studio_model import (
    atomic,
    box,
    cache,
    finalize,
    load_project,
    local_pdf,
    make,
    pages,
    parse_page,
    parse_parts,
    save_project,
)
from zotero_mineru.studio_translate import (
    check_target,
    correct,
    read_terms,
    revise,
    selected,
    terms_dict,
    translate,
    translate_text,
    undo,
    write_terms,
)


class StudioTests(unittest.TestCase):
    def setUp(self):
        from pymupdf import LINK_URI, Rect, open

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "original.pdf"
        with open() as pdf:
            for text in ["Example paper", "Second page"]:
                p = pdf.new_page(width=400, height=400)
                p.insert_text((40, 40), text)
                p.insert_link({"kind": LINK_URI, "uri": "https://example.org/", "from": Rect(40, 30, 110, 45)})
            pdf.save(self.src)
        self.doc = local_pdf(self.src)

    def test_conversion_retains_index_after_attachment_cleanup(self):
        from unittest.mock import patch

        from test_core import Harness

        harness = Harness(self.root)
        self.addCleanup(harness.close)
        harness.paper("PARENT01", "Paper")
        pdf = harness.pdf("PDFKEY01", "PARENT01", "Paper.pdf", content=self.src.read_bytes())
        bundle = self.root / "result.zip"
        with zipfile.ZipFile(bundle, "w") as z:
            z.writestr("full.md", "# Example paper")
            z.writestr(
                "paper_content_list.json",
                json.dumps(
                    [
                        {"page_idx": i, "type": "text", "text": str(i), "bbox": [10, 50, 260, 90]}
                        for i in range(2)
                    ]
                ),
            )
        harness.engine.handle("scan", None)
        harness.select("PARENT01")
        with patch("test_core.archive_bytes", return_value=bundle.read_bytes()):
            harness.engine.handle("start", None)
            harness.drain()
        self.assertEqual(len(harness.state["attach_requests"]), 1)
        work = self.root / "work"
        self.assertFalse((work / "PARENT01" / "part1.zip").exists())
        doc = load_project(work, pdf)
        self.assertEqual(doc["pages"], 2)
        self.assertEqual([r["page"] for r in doc["blocks"]], [1, 2])

    def test_layout_parts_keep_local_pages_and_empty_continuation(self):
        parts = []
        for n in (1, 2):
            z = self.root / f"{n}.zip"
            data = dict(
                pdf_info=[
                    dict(
                        page_idx=0,
                        page_size=[400, 400],
                        preproc_blocks=[
                            dict(
                                type="text",
                                bbox=[20, 40, 300, 80],
                                lines=[dict(spans=[dict(type="text", content=str(n))])],
                            )
                        ],
                    )
                ]
            )
            with zipfile.ZipFile(z, "w") as a:
                a.writestr("layout.json", json.dumps(data))
                a.writestr("part_content_list.json", "[]")
            parts.append(dict(first=n, last=n, zip=z))
        rows = parse_parts(parts)
        self.assertEqual([r["page"] for r in rows], [1, 2])
        self.assertEqual(rows[1]["box"], [0.05, 0.1, 0.75, 0.2])
        self.assertEqual(rows[1]["source"], "2")

    def test_v2_and_transform(self):
        item = dict(type="equation_interline", content=dict(math_content="x+1"), bbox=[0, 10, 900, 20])
        i, rows, size, tr = next(pages([[item]]))
        row = parse_page(i + 1, rows, size, tr)[0]
        self.assertEqual((row["kind"], row["source"]), ("equation", "x+1"))
        self.assertEqual(box([0, 0, 0.5, 0.5], (1, 1), [[0, 1, 0], [-1, 0, 1], [0, 0, 1]]), [0, 0.5, 0.5, 1])
        self.assertRaises(ValueError, box, [0, 0, float("nan"), 1], [1, 1])

    def test_page_ranges_reject_wrong_zip(self):
        path = self.root / "input.json"
        path.write_text('[{"page_idx":2,"type":"text","text":"a"}]')
        with self.assertRaises(ValueError):
            parse_parts([dict(first=1, last=2, zip=path)])

    def test_division_and_protected_math(self):
        a, b = finalize([make(1, "text", "Paper. The propaga-", None), make(2, "text", "tion of $x$.", None)])
        self.assertEqual((a["input"], b["input"]), ("Paper.", "The propagation of $x$."))
        with self.assertRaises(ValueError):
            revise(b, "变量 $y$", "编辑")
        correct(b, "The propagation of $y$.", "$y$ 的传播。")
        undo(b)
        self.assertEqual(b["source"], "tion of $x$.")
        self.assertIn("$x$", b["input"])

    def test_selected_only_history_and_scope(self):
        a, b = self.doc["blocks"]
        revise(a, "标题", "手动")
        save_project(self.root, self.doc)
        self.assertFalse(selected(self.doc, "page", a))
        self.assertEqual(selected(self.doc, "missing", a), [b])
        client = Mock(display="API")
        client.chat.return_value = ("局部重译", {})
        translate(
            self.doc, [a], client, {}, threading.Event(), lambda _: None, lambda d: save_project(self.root, d)
        )
        client.chat.assert_called_once()
        self.assertEqual(b["target"], "")
        loaded = load_project(self.root, self.src)
        self.assertEqual(loaded["blocks"][0]["target"], "局部重译")
        undo(loaded["blocks"][0])
        self.assertEqual(loaded["blocks"][0]["target"], "标题")
        atomic(cache(self.root, self.doc["sha"], "structure"), self.doc)
        self.assertEqual(load_project(self.root, self.src)["blocks"][0]["target"], "局部重译")

    def test_no_partial_corruption(self):
        a, b = self.doc["blocks"]
        a["source"] = "A $y$"
        revise(a, "旧版 $y$", "手动")
        client = Mock(display="API")
        client.chat.return_value = ("漏公式", {})
        with self.assertRaises(ValueError):
            translate(self.doc, [a], client, {}, threading.Event(), lambda _: None, lambda d: self.fail())
        self.assertEqual(a["target"], "旧版 $y$")
        client.chat.return_value = ("受保护 ⟦M1⟧", {})
        self.assertEqual(translate_text(client, a["source"], {}, {}), "受保护 $y$")

    def test_glossary(self):
        p = self.root / "terms.csv"
        write_terms(p, {"a,b": "一，二"})
        self.assertEqual(read_terms(p), {"a,b": "一，二"})
        with self.assertRaises(ValueError):
            terms_dict([("a", "A"), ("a", "B")])
        self.assertEqual(translate_text(None, "Force", {"Force": "力"}, {}), "力")

    def test_figure_and_table(self):
        rows = parse_page(
            1,
            [
                dict(
                    type="table",
                    bbox=[1, 1, 500, 500],
                    table_body="<table><tr><td></td><td><eq>x</eq></td></tr><tr><td>Speed</td><td>2</td></tr></table>",
                )
            ],
            (1000, 1000),
            None,
        )
        b = finalize(rows)[0]
        self.assertEqual(b["source"], "\t$x$\nSpeed\t2")
        check_target(b, "\t$x$\n速度\t2")
        self.assertRaises(ValueError, check_target, b, "\t$x$\n速度\t3")
        self.assertRaises(ValueError, check_target, b, "$x$\n速度\t2")
        self.assertRaises(ValueError, check_target, b, "\t$x$\n速度\t-2")

    def test_adjacent_word_tables_remain_distinct(self):
        from docx import Document

        from zotero_mineru.studio_export import native_table

        doc = Document()
        for _ in range(2):
            native_table(
                doc,
                [
                    [dict(text="Heading", rowspan=1, colspan=2)],
                    [dict(text=x, rowspan=1, colspan=1) for x in ("16", "-2")],
                ],
            )
        self.assertEqual([x.tag.split("}")[-1] for x in doc._element.body][:3], ["tbl", "p", "tbl"])
        self.assertEqual(doc.tables[1].cell(1, 1).text, "-2")

    def test_export_offline(self):
        import pymupdf

        from zotero_mineru.studio_export import export

        b = self.doc["blocks"][0]
        b["source"] = "abc<script>bad()</script> $x^2$"
        revise(b, "测试 $x^2$", "手动")
        for mode in ("html", "docx", "pdf", "dual", "md", "txt", "json"):
            path = self.root / ("result." + mode)
            export(self.doc, self.src, path, mode)
            self.assertGreater(path.stat().st_size, 50)
            if mode == "html":
                self.assertNotIn("<script>bad()", path.read_text(encoding="utf8"))
            if mode == "docx":
                with zipfile.ZipFile(path) as z:
                    self.assertIn(b"<m:oMath", z.read("word/document.xml"))
            if mode == "dual":
                with pymupdf.open(path, filetype="pdf") as d:
                    self.assertEqual(len(d), 2)
                    self.assertEqual(d[0].rect.width, 800)
                    link = d[0].get_links()[0]
                    self.assertEqual(link["uri"], "https://example.org/")
                    self.assertAlmostEqual(link["from"].x0, 440)
        self.assertRaises(ValueError, export, self.doc, self.src, self.src, "html")
        self.src.write_bytes(b"changed")
        self.assertRaises(ValueError, export, self.doc, self.src, self.root / "test.html", "html")
