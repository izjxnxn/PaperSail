"""The desktop CI environment deliberately does not install the full worker."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from translate_worker import paddle_layout as layout


class PaddleLayoutTests(unittest.TestCase):
    def test_pinned_class_mapping(self):
        self.assertEqual(len(layout.LABELS), 25)
        for index, target in {0: "plain text", 3: "figure", 5: "isolate_formula", 6: "title",
                              7: "figure_caption", 11: "isolate_formula", 14: "figure", 15: "formula",
                              17: "title", 21: "table", 22: "plain text", 24: "table_footnote"}.items():
            self.assertEqual(layout.kind(index, True), target)
        for index in (18, 19):
            self.assertEqual(layout.kind(index, True), "isolate_formula")
            self.assertEqual(layout.kind(index, False), "plain text")

    def test_quad_bounds_and_page_clipping(self):
        self.assertEqual(layout.rectangle([9, 3, 84, -4, 87, 54, 2, 47], 80, 50), (2, 0, 80, 50))
        self.assertIsNone(layout.rectangle([2, 4, 2, 4, 2, 7, 2, 7], 80, 50))
        self.assertIsNone(layout.rectangle([83, 4, 99, 4, 99, 7, 83, 7], 80, 50))

    def test_missing_and_modified_weights_stop_before_inference(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / layout.WEIGHTS
            with patch.dict(os.environ, PAPERSAIL_LAYOUT_MODEL=str(path)):
                with self.assertRaisesRegex(FileNotFoundError, "PP-DocLayoutV4"):
                    layout.verified_path()
                path.write_bytes(b"corrupted")
                with self.assertRaisesRegex(ValueError, "校验失败"):
                    layout.verified_path()
