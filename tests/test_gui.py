"""Checkbox-driven actions in the real window, against the fake Zotero/bridge service."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QSize, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QMessageBox, QScrollArea, QSpinBox, QTreeWidget

from test_core import PNG, Harness, item
from zotero_mineru.clients import MinerUClient
from zotero_mineru.config import Config
from zotero_mineru.gui import Window
from zotero_mineru.review import ReviewDialog
from zotero_mineru.summarizer import Reading

APP = QApplication.instance() or QApplication([])


class CheckboxTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "service").mkdir()
        self.service = Harness(self.root / "service")
        self.addCleanup(self.service.close)
        config = Config(self.root / "app")
        config.token = "test-token"
        config.data.update({"collections": ["COLLECT1"], "zotero_port": self.service.server.server_port,
                            "output_root": str(self.root / "output")})
        config.save()
        self.service.state["bridge_token"] = config.pairing["token"]
        for n in range(3):
            key = f"LEGACY0{n}"
            self.service.paper(key, f"Legacy {n}")
            self.service.pdf(f"PDFLEG0{n}", key, f"{n}.pdf")
            folder = self.root / "old" / key / ("f" * 64)
            (folder / "images").mkdir(parents=True)
            (folder / "images" / "a.png").write_bytes(PNG)
            (folder / "full.md").write_text("![](images/a.png)", encoding="utf-8")
            (folder / "conversion.json").write_text("{}", encoding="utf-8")
            self.service.markdown(f"OLDMD00{n}", key, folder / "full.md", link_mode="linked_file")
        self.service.paper("DONEMD01", "Has Markdown")
        self.service.pdf("PDFDONE1", "DONEMD01", "d.pdf")
        self.service.markdown("USERMD01", "DONEMD01", self.root / "user.md")
        self.service.markdown("USERSUM1", "DONEMD01", self.root / "SUM_user.md")
        self.service.pdf("PDFDUAL1", "DONEMD01", "双语_Liu 等_Has Markdown.pdf")
        self.service.paper("NOTRANS1", "Markdown and summary, not translated")
        self.service.pdf("PDFNOTR1", "NOTRANS1", "t.pdf")
        self.service.markdown("USERMD03", "NOTRANS1", self.root / "MD_user3.md")
        self.service.markdown("USERSUM3", "NOTRANS1", self.root / "SUM_user3.md")
        self.service.paper("NOSUMMRY", "Markdown without summary")
        self.service.pdf("PDFNOSUM", "NOSUMMRY", "n.pdf")
        self.service.markdown("USERMD02", "NOSUMMRY", self.root / "MD_user2.md")
        self.window = Window(config, smoke=True)
        self.addCleanup(self.close_window)
        self.wait(lambda: len(self.window._rows) == 6)

    def close_window(self):
        self.window.quit_app()
        for thread in (self.window.engine, self.window.summarizer, self.window.researcher, self.window.translator):
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive(), "background thread did not stop before closing the test database")
        self.window.store.close()
        # Closed test windows must not be repolished by the next application's theme change.
        self.window.deleteLater()
        APP.sendPostedEvents(self.window, QEvent.Type.DeferredDelete)

    def wait(self, predicate, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            APP.processEvents()
            if predicate():
                return
            time.sleep(0.05)
        self.fail("timed out")

    def row(self, key):
        return next(n for n, r in enumerate(self.window._rows) if r["key"] == key)

    def test_summary_parallelism_and_vision_settings(self):
        w = self.window
        spin = w.summary_concurrency
        self.assertEqual((spin.minimum(), spin.value(), spin.maximum()), (1, 20, 200))
        self.assertTrue(w.summary_vision.isChecked())
        self.assertTrue(w.vision_max.isEnabled())
        self.assertEqual(w.vision_max.value(), 0)
        self.assertEqual(w.index_images.currentData(),"all")
        self.assertTrue(w.vision_max.isHidden())
        self.assertFalse(hasattr(w, "index_fill"))
        w.index_images.setCurrentIndex(w.index_images.findData("sample"))
        self.assertFalse(w.vision_max.isHidden())
        self.assertIn("抽取 4", w.vision_max.text())
        w.vision_max.setValue(9)
        w.index_fen.setValue(28)
        spin.setValue(201)
        w.summary_vision.setChecked(False)
        self.assertTrue(w.save_settings())
        saved = Config(w.config.home).data
        self.assertEqual(saved["summary_concurrency"], 200)
        self.assertFalse(saved["summary_vision"])
        self.assertEqual(saved["summary_index_images"],"sample")
        self.assertEqual(saved["summary_vision_max"],9)
        self.assertEqual(saved["summary_index_fen"],28)
        self.assertEqual(saved["summary_workflow"], "bilingual")
        self.assertFalse(saved["summary_note"])
        self.assertEqual(saved["mineru_concurrency"], 20)
        spin.setValue(0)
        self.assertEqual(spin.value(), 1)
        w.summary_agent.setCurrentIndex(w.summary_agent.findData("codex"))
        self.assertTrue(spin.isHidden())
        w.summary_agent.setCurrentIndex(0)
        self.assertFalse(spin.isHidden())

    def test_independent_agent_choices_and_rescan(self):
        from zotero_mineru.agent_discovery import Installation
        w = self.window
        panel = w.agent_panel
        self.wait(panel.scan_btn.isEnabled)
        self.assertEqual((w.summary_agent.currentData(), w.translate_agent.currentData()), ("", ""))
        self.assertEqual(w.summary_agent.count(), 4)
        candidates = []
        for n in (1, 2):
            exe = self.root / str(n) / "codex.exe"
            exe.parent.mkdir()
            exe.touch()
            candidates.append(Installation(str(exe), "test"))
        cli = panel.fields["codex"][0]
        cli.setEditText(candidates[1].path)
        panel.populate(({"codex": candidates}, set()))
        self.assertEqual(cli.currentIndex(), 1)
        w.summary_agent.setCurrentIndex(w.summary_agent.findData("codex"))
        self.assertTrue(w.llm_provider.isHidden())
        self.assertTrue(w.summary_vision.isEnabled())
        self.assertFalse(w.translate_qps.isHidden())
        w.translate_agent.setCurrentIndex(w.translate_agent.findData("dsh"))
        self.assertTrue(w.translate_qps.isHidden())
        exe = self.root / "dsh.exe"
        exe.touch()
        panel.fields["dsh"][0].setEditText(str(exe))
        self.assertTrue(w.save_settings())
        saved = Config(w.config.home).data
        self.assertEqual((saved["summary_agent"], saved["translate_agent"]), ("codex", "dsh"))
        self.assertEqual(saved["agent_paths"]["codex"], candidates[1].path)
        w.summary_agent.setCurrentIndex(w.summary_agent.findData("doubao"))
        self.assertFalse(w.summary_vision.isEnabled())
        db = self.root / "doubao.exe"
        db.touch()
        panel.fields["doubao"][0].setEditText(str(db))
        w.translate_agent.setCurrentIndex(w.translate_agent.findData("doubao"))
        from zotero_mineru.agent_ui import ModelInfo
        from zotero_mineru.clients import ServiceError
        models = [ModelInfo("seed-2-2-preview", "豆包 2.2 Turbo", True, ("low", "medium", "high"), "high"),
                  ModelInfo("person-kimi-k3-2-flash", "Kimi K3.2 Flash", False, ("low", "high", "max"), "high")]
        panel.populate_models(panel.profile("doubao"), models)
        self.assertEqual(w.summary_models.model.count(), 3)
        self.assertFalse(w.summary_models.effort.isEnabled())
        w.summary_models.model.setCurrentIndex(1)
        w.translate_models.model.setCurrentIndex(2)
        summary, translate = w.summary_models.effort, w.translate_models.effort
        self.assertEqual([summary.itemData(i) for i in range(summary.count())], ["", "low", "medium", "high"])
        self.assertEqual([translate.itemData(i) for i in range(translate.count())], ["", "low", "high", "max"])
        self.assertIn("高", translate.itemText(0))
        translate.setCurrentIndex(3)
        summary.setCurrentIndex(2)
        panel.updated.emit()
        self.assertEqual((summary.currentData(), translate.currentData()), ("medium", "max"))
        self.assertEqual(panel.profile("doubao", "summary").model, "seed-2-2-preview")
        self.assertTrue(w.save_settings())
        from zotero_mineru.agent_discovery import spec
        saved = Config(w.config.home).data
        self.assertEqual(spec(saved, "summary").model, "seed-2-2-preview")
        self.assertEqual(spec(saved, "translate").model, "person-kimi-k3-2-flash")
        self.assertEqual(spec(saved, "summary").effort, "medium")
        self.assertEqual(spec(saved, "translate").effort, "max")
        self.assertFalse(w.summary_vision.isEnabled())
        self.assertFalse(w.vision_max.isEnabled())
        self.assertFalse(w.budget.isHidden())
        self.assertTrue(w.save_settings())
        self.assertEqual(Config(w.config.home).data["summary_depth"], "bilingual")
        panel.populate_models(panel.profile("doubao"), [models[0], ModelInfo(models[1].key, "Flash", False, ("low",), "low")])
        self.assertIn("不可用", translate.currentText())
        with self.assertRaises(ServiceError):
            panel.check_profile(panel.profile("doubao", "translate"))
        panel.populate_models(panel.profile("doubao"), models)
        w.summary_models.model.setCurrentIndex(2)
        self.assertEqual(summary.currentData(), "")
        w.summary_agent.setCurrentIndex(w.summary_agent.findData("dsh"))
        panel.populate_models(panel.profile("dsh"), [ModelInfo("account:pro", "Pro", True, ("off", "max"), "max")])
        w.summary_models.model.setCurrentIndex(1)
        self.assertFalse(summary.isHidden())
        summary.setCurrentIndex(1)
        self.assertEqual(panel.profile("dsh", "summary").effort, "off")
        w.summary_agent.setCurrentIndex(0)
        self.assertFalse(hasattr(w, "summary_depth"))
        self.assertFalse(hasattr(w, "summary_language"))
        self.assertFalse(w.budget.isHidden())
        self.assertFalse(w.llm_provider.isHidden())
        self.assertEqual(w.translate_agent.currentData(), "doubao")
        self.assertEqual(w.translate_models.model.currentData(), "person-kimi-k3-2-flash")
        previous = panel.profile("doubao")
        panel.busy.add("doubao")
        panel.fields["doubao"][0].setEditText(str(self.root / "new" / "doubao.exe"))
        self.assertFalse(w.translate_models.load.isEnabled())
        self.assertEqual(translate.currentData(), "max")
        panel.populate_models(previous, [ModelInfo("stale", "old", False, (), "")])
        self.assertTrue(w.translate_models.load.isEnabled())
        self.assertEqual(w.translate_models.model.findData("stale"), -1)

    def test_theme_override_tracking_and_persistence(self):
        w = self.window
        from zotero_mineru.design import DARK, STYLE
        hints = APP.styleHints()
        try:
            for value, system, expected in (
                ("light", Qt.ColorScheme.Dark, STYLE), ("dark", Qt.ColorScheme.Light, DARK),
                ("system", Qt.ColorScheme.Dark, DARK), ("system", Qt.ColorScheme.Light, STYLE)):
                w.theme.setCurrentIndex(w.theme.findData(value))
                hints.colorSchemeChanged.emit(system)
                APP.processEvents()
                self.assertEqual(APP.styleSheet(), expected)
                self.assertTrue(w.save_settings())
                self.assertEqual(Config(w.config.home).data["theme"], value)
                self.assertEqual(w.selected_collections(), ["COLLECT1"])
        finally:
            w.theme.setCurrentIndex(w.theme.findData("light"))

    def test_quick_appearance_and_navigation_with_unsaved_changes(self):
        w = self.window
        w.show()
        w.theme.setCurrentIndex(w.theme.findData("system"))
        APP.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Light)
        w.paper_search.setText("Legacy")
        w.token.setText("pending edits")
        for page in (0, 1, 2, 3):
            w.nav_buttons[page].click()
            APP.processEvents()
            self.assertEqual(w.sidebar_pages.currentIndex(), page)
            self.assertEqual(w.breadcrumb.text(), w.tabs.tabText(page))
            self.assertTrue(w.theme_button.isVisible())
            QTest.mouseClick(w.theme_button, Qt.MouseButton.LeftButton)
            expected = "light" if page % 2 else "dark"
            self.assertEqual(w.theme.currentData(), expected)
            self.assertEqual(APP.property("paperSailTheme"), expected)
            self.assertEqual(w.theme_button.property("glyph"), "moon" if page % 2 else "sun")
        self.assertEqual(w.paper_search.text(), "Legacy")
        self.assertEqual(w.token.text(), "pending edits")
        self.assertEqual(Config(w.config.home).token, "test-token")
        self.assertEqual(Config(w.config.home).data["theme"], "system")

    def test_settings_switches_and_compact_sidebar(self):
        w = self.window
        w.resize(980, 610)
        w.show()
        w.nav_buttons[2].click()
        APP.processEvents()
        for mode in ("dark", "light"):
            w.theme.setCurrentIndex(w.theme.findData(mode))
            APP.processEvents()
            side = w.sidebar_pages.currentWidget()
            self.assertTrue(side.rect().contains(w.theme.geometry()))
            self.assertGreater(w.theme.y(), w.settings_links[-1].geometry().bottom())
            for link in w.settings_links:
                self.assertTrue(link.isVisible())
                self.assertTrue(side.rect().contains(link.geometry()))
            before = w.ocr.isChecked()
            QTest.mouseClick(w.ocr, Qt.MouseButton.LeftButton, pos=QPoint(w.ocr.width()-12, w.ocr.height()//2))
            self.assertNotEqual(w.ocr.isChecked(), before)
            QTest.keyClick(w.ocr, Qt.Key.Key_Space)
            self.assertEqual(w.ocr.isChecked(), before)
            self.assertFalse(w.grab().isNull())

    def test_wide_layout_uses_available_space_and_keeps_dragged_sidebar(self):
        w = self.window
        w.resize(1366, 768)
        w.show()
        APP.processEvents()
        narrow = w.table.columnWidth(1)
        folder = w._folder_nodes["COLLECT1"]
        title = "示例分类与多栏布局宽屏显示测试"
        folder.setData(0, Qt.ItemDataRole.AccessibleTextRole, title)
        self.click_category(folder)
        for width in (1920, 2304, 2880, 3840):
            w.resize(width, 1100)
            APP.processEvents()
            margins = w.workspace_layout.contentsMargins()
            self.assertEqual(margins.left(), margins.right())
            self.assertLessEqual(margins.left(), 28)
            self.assertEqual(w.header_layout.contentsMargins().left(), margins.left() + 5)
            self.assertGreater(w.sidebar.width(), 220)
            self.assertGreater(w.table.columnWidth(1), narrow + (width - 1366) * .7)
            self.assertEqual(w.list_title.text(), title)
            self.assertGreaterEqual(w.list_title.width(), w.list_title.fontMetrics().horizontalAdvance(title))
            self.assertEqual(w.table.horizontalScrollBar().maximum(), 0)
        w.main_splitter.moveSplitter(408, 1)
        w.list_title.setText(title * 20)
        for width, height in ((980, 610), (928, 440), (2304, 1334)):
            w.resize(width, height)
            APP.processEvents()
            self.assertLess(w.list_title.geometry().right(), w.total_label.x())
            self.assertLess(w.total_label.geometry().right(), w.summary_btn.x())
            self.assertLess(w.more.geometry().right(), w.tabs.width())
            self.assertEqual(w.tabs.geometry().right() + 1, w.main_splitter.width())
            self.assertEqual(w.table.horizontalScrollBar().maximum(), 0)
        self.assertEqual(w.sidebar.width(), 408)

    def test_screen_fit_and_visible_selection_across_focus_changes(self):
        from zotero_mineru.design import color
        w = self.window
        for width, height, zoom in ((1920, 1080, 2), (2560, 1440, 1.75), (3840, 2160, 1.5)):
            available = QSize(round(width/zoom), round(height/zoom)-48)
            size = w.initial_size(available)
            self.assertGreaterEqual(size.width(), w.minimumWidth())
            self.assertGreaterEqual(size.height(), w.minimumHeight())
            self.assertLessEqual(size.width(), available.width())
            self.assertLessEqual(size.height()+40, available.height())
        w.resize(w.minimumSize())
        w.show()
        APP.processEvents()
        self.assertTrue(w.tree.viewport().height() > 0)
        self.click_category(w._folder_nodes["COLLECT1"])
        w.table.setCurrentIndex(w.paper_model.index(0, 1))
        w.paper_search.setFocus()
        for mode in ("dark", "light"):
            w.theme.setCurrentIndex(w.theme.findData(mode))
            APP.processEvents()
            for view in (w.tree, w.table):
                rect = view.visualRect(view.currentIndex())
                image = view.viewport().grab().toImage()
                ratio = image.devicePixelRatio()
                y = round(rect.center().y()*ratio)
                self.assertEqual(image.pixelColor(round(3*ratio), y).name(), color("selection"))
                self.assertEqual(image.pixelColor(0, y).name(), color("blue"))
        w.nav_buttons[2].click()
        APP.processEvents()
        self.assertGreater(w.sidebar_pages.currentWidget().verticalScrollBar().maximum(), 0)
        self.assertTrue(w.nav_buttons[0].isVisible())

    def prepare_categories(self):
        w = self.window
        for tag, count in (("A", 4), ("B", 3), ("C", 1)):
            collection = "FOLDER0" + tag
            self.service.state["collections"].append(
                {"key": collection, "data": {"name": tag, "parentCollection": False}})
            for n in range(count):
                key = f"PAPER0{tag}{n}"
                self.service.paper(key, f"{tag} paper {n}", collections=(collection,))
                self.service.pdf(f"FILE00{tag}{n}", key, f"{tag}{n}.pdf")
        w.show()
        w.scan()
        self.wait(lambda: w.tree.topLevelItem(0).childCount() == 4)
        root = w.tree.topLevelItem(0)
        nodes = {root.child(i).data(0, Qt.ItemDataRole.UserRole): root.child(i) for i in range(4)}
        nodes["COLLECT1"].setCheckState(0, Qt.CheckState.Unchecked)
        for key in ("FOLDER0A", "FOLDER0B"):
            nodes[key].setCheckState(0, Qt.CheckState.Checked)
        w.scan()
        self.wait(lambda: len(w._rows) == 7)
        return nodes

    def click_category(self, item, x=50):
        tree = self.window.tree
        rect = tree.visualItemRect(item)
        self.assertTrue(rect.isValid())
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(rect.left() + x, rect.center().y()))
        APP.processEvents()

    def test_browse_category_without_changing_batch(self):
        w = self.window
        nodes = self.prepare_categories()
        for tag, count in (("B", 3), ("A", 4), ("C", 1), ("B", 3)):
            self.click_category(nodes["FOLDER0" + tag])
            self.wait(lambda: len(w._rows) == count, seconds=3)
            self.assertEqual({r["title"] for r in w._rows}, {f"{tag} paper {n}" for n in range(count)})
            self.assertEqual(w.paper_model.rowCount(), count)
            self.assertEqual(w.selected_collections(), ["FOLDER0A", "FOLDER0B"])
        self.assertFalse(self.service.state["uploads"])

    def test_checkbox_does_not_move_browser_and_batch_restores_union(self):
        w = self.window
        nodes = self.prepare_categories()
        self.click_category(nodes["FOLDER0B"], 26)  # folder icon
        self.assertEqual(len(w._rows), 3)
        self.click_category(nodes["FOLDER0A"], 8)  # checkbox
        self.assertEqual(w.selected_collections(), ["FOLDER0B"])
        self.assertEqual(w.tree.currentItem(), nodes["FOLDER0B"])
        self.click_category(nodes["FOLDER0A"], 8)
        self.assertEqual(w.selected_collections(), ["FOLDER0A", "FOLDER0B"])
        self.assertEqual(len(w._rows), 3)
        w.header_clicked(0)
        self.wait(lambda: all(w.store.selected(f"PAPER0B{n}") for n in range(3)))
        self.assertFalse(any(w.store.selected(f"PAPER0A{n}") for n in range(4)))
        QTest.mouseClick(w.batch_button, Qt.MouseButton.LeftButton)
        self.wait(lambda: len(w._rows) == 7 and len(w.checked_rows()) == 3)
        self.assertIsNone(w.tree.currentItem())
        self.assertEqual({r["key"] for r in w.checked_rows()}, {f"PAPER0B{n}" for n in range(3)})

    def test_unchecked_preview_is_read_only_and_newest_click_wins(self):
        w = self.window
        nodes = self.prepare_categories()
        with mock.patch.object(w.engine, "command", wraps=w.engine.command) as command:
            self.click_category(nodes["FOLDER0C"])
            self.wait(lambda: len(w._rows) == 1)
            self.assertEqual(w._rows[0]["title"], "C paper 0")
            self.assertEqual(w.paper_model.rowCount(w.paper_model.index(0, 0)), 1)
            w.header_clicked(0)
            self.assertFalse(w.checked_rows())
            self.assertFalse(w.store.selected("PAPER0C0"))
            self.assertFalse(w.delete_action.isEnabled())
            self.assertFalse(w.switch.isEnabled())
            self.assertTrue(w.translate_btn.isEnabled())  # A and B are checked even when browsing C
            self.assertTrue(w.summary_btn.isEnabled())
            token = w._preview_token
            self.click_category(nodes["FOLDER0B"])
            self.assertEqual(len(w._rows), 3)
            w.handle_event("preview", (token, time.time(), [], "late error"))
            self.assertEqual(len(w._rows), 3)
            self.assertTrue(w.delete_action.isEnabled())
            self.assertTrue(w.switch.isEnabled())
            command.assert_not_called()
        self.assertEqual(w.config.data["collections"], ["FOLDER0A", "FOLDER0B"])
        self.assertFalse(self.service.state["uploads"])

    def test_browse_empty_library_and_unchecked_without_batch(self):
        w = self.window
        nodes = self.prepare_categories()
        for key in ("FOLDER0A", "FOLDER0B"):
            self.click_category(nodes[key], 8)
        w.scan()
        self.wait(lambda: not w._batch_scope)
        self.click_category(nodes["FOLDER0A"])
        self.wait(lambda: len(w._rows) == 4)
        self.click_category(w.tree.topLevelItem(0))
        self.wait(lambda: len(w._rows) == 14)
        self.service.state["items"].pop("PAPER0C0")
        self.click_category(nodes["FOLDER0C"])
        self.wait(lambda: w.table.empty_title.text() == "这里还没有论文")
        self.assertEqual(w.paper_model.rowCount(), 0)
        self.assertFalse(w.selected_collections())
        self.assertFalse(w.config.data["collections"])
        self.assertFalse(w.summary_btn.isEnabled())
        nodes["FOLDER0A"].setCheckState(0, Qt.CheckState.Checked)
        self.assertTrue(w.summary_btn.isEnabled())
        self.assertTrue(w.translate_btn.isEnabled())
        self.assertFalse(w.switch.isEnabled())

    def test_same_names_nested_and_shared_paper_refresh(self):
        w = self.window
        self.prepare_categories()
        for c in self.service.state["collections"]:
            if c["key"] in ("FOLDER0A", "FOLDER0B"):
                c["data"]["name"] = "Same"
            if c["key"] == "FOLDER0C":
                c["data"]["parentCollection"] = "FOLDER0B"
        self.service.state["items"]["PAPER0A0"]["data"]["collections"].append("FOLDER0B")
        w.include_sub.setChecked(False)
        w.scan()
        self.wait(lambda: w._folder_nodes["FOLDER0B"].childCount() == 1 and
                  any(len(p["collection_keys"]) == 2 for p in w._batch_rows))
        self.click_category(w._folder_nodes["FOLDER0B"])
        self.assertEqual({r["key"] for r in w._rows}, {"PAPER0A0", "PAPER0B0", "PAPER0B1", "PAPER0B2"})
        w.include_sub.setChecked(True)
        self.wait(lambda: len(w._rows) == 5)
        w.paper_search.setText("C paper")
        self.assertEqual(w.total_label.text(), "1 / 5")
        w.paper_search.clear()
        self.service.paper("PAPER0C1", "C paper 1", collections=("FOLDER0C",))
        QTest.mouseClick(w.scan_button, Qt.MouseButton.LeftButton)
        # The six preview rows can arrive before the scan for all checked folders.
        self.wait(lambda: len(w._rows) == 6 and len(w._batch_rows) == 9 and "FOLDER0C" in w._batch_scope)
        self.assertFalse(w._prompt_pending)
        QTest.mouseClick(w.batch_button, Qt.MouseButton.LeftButton)
        self.assertEqual(len(w._rows), 9)
        self.assertEqual(len({p["key"] for p in w._rows}), 9)

    def test_browse_during_active_conversion_preserves_requested_batch(self):
        w = self.window
        nodes = self.prepare_categories()
        w.engine.mineru_factory = self.service.engine.mineru_factory
        w.engine.stable_seconds = 0
        self.click_category(nodes["FOLDER0A"])
        w.header_clicked(0)
        self.wait(lambda: all(w.store.selected(f"PAPER0A{n}") for n in range(4)))
        w.toggle_switch()
        self.wait(lambda: w._watching)
        self.click_category(nodes["FOLDER0B"])
        self.assertEqual(len(w._rows), 3)
        self.click_category(nodes["FOLDER0C"])
        self.wait(lambda: len(w._rows) == 1)
        self.assertTrue(w.switch.isEnabled())  # Pause remains available during read-only browsing.
        self.wait(lambda: not w._watching, seconds=30)
        self.assertEqual({k: v["stage"] for k, v in w.store.jobs().items()},
                         {f"PAPER0A{n}": "done" for n in range(4)})
        self.assertEqual([r["title"] for r in w._rows], ["C paper 0"])
        self.assertEqual(w.selected_collections(), ["FOLDER0A", "FOLDER0B"])

    def test_return_to_preview_shows_cached_rows_then_refreshes(self):
        from threading import Event
        from zotero_mineru.clients import ZoteroClient

        w = self.window
        nodes = self.prepare_categories()
        self.click_category(nodes["FOLDER0C"])
        self.wait(lambda: len(w._rows) == 1)
        self.click_category(nodes["FOLDER0B"])
        self.service.paper("PAPER0C1", "Updated", collections=("FOLDER0C",))
        release = Event()
        original = ZoteroClient.papers

        def delayed(client, *args):
            release.wait(timeout=3)
            return original(client, *args)

        with mock.patch.object(ZoteroClient, "papers", delayed):
            try:
                self.click_category(nodes["FOLDER0C"])
                self.assertEqual([r["title"] for r in w._rows], ["C paper 0"])
            finally:
                release.set()
            self.wait(lambda: len(w._rows) == 2)
        self.assertEqual({r["title"] for r in w._rows}, {"C paper 0", "Updated"})
        self.assertEqual(w.selected_collections(), ["FOLDER0A", "FOLDER0B"])

    def test_virtual_selection_search_and_offscreen_rows(self):
        w = self.window
        sample = w._rows[self.row("LEGACY00")]
        rows = [dict(sample, key=f"J{i:07}", title=f"Paper {i}", selected=False,
                     search_text=f"paper {i}\nattachment-{i}.pdf") for i in range(10000)]
        with mock.patch.object(w.engine, "command") as command, mock.patch.object(w, "_child_path") as resolve:
            w.show()
            w.populate_rows({"rows": rows})
            APP.processEvents()
            self.assertEqual(w.paper_model.rowCount(), 10000)
            w.table.scrollToBottom()
            APP.processEvents()
            self.assertGreater(w.table.indexAt(QPoint(90, 20)).row(), 9950)
            resolve.assert_not_called()
            w.header_clicked(0)
            self.assertEqual(len(w.checked_rows()), 10000)
            self.assertEqual(len(command.call_args.args[1][0]), 10000)
            w.paper_search.setText("attachment-9999.pdf")
            self.assertEqual(w.paper_model.rowCount(), 1)
            self.assertEqual(w.paper_model.index(0, 1).data(), "Paper 9999")
            self.assertEqual(len(w.checked_rows()), 1)
            w.header_clicked(0)
            command.assert_called_with("choice", (["J0009999"], False))
            w.paper_search.clear()
            self.assertEqual(len(w.checked_rows()), 9999)
            self.assertFalse(rows[-1]["selected"])
            resolve.assert_not_called()

    def test_lazy_attachment_path_and_real_checkbox_click(self):
        from threading import get_ident
        w = self.window
        w.show()
        APP.processEvents()
        model = w.paper_model
        root = model.index(self.row("LEGACY00"), 0)
        child = model.index(0, 9, root)
        self.assertEqual(child.parent(), root)
        threads = []
        with mock.patch.object(w, "_child_path", side_effect=lambda c: threads.append(get_ident()) or Path("demo.pdf")):
            self.assertEqual(model.index(0, 1, root).data(), "0.pdf")
            w.table.expand(root)
            APP.processEvents()
            self.assertFalse(threads)
            child.data()
            self.wait(lambda: child.data() == "demo.pdf")
            self.assertEqual(len(threads), 1)
            self.assertNotEqual(threads[0], get_ident())
            w.table.collapse(root)
        rect = w.table.visualRect(root)
        QTest.mouseClick(w.table.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(rect.left()+11, rect.center().y()))
        self.wait(lambda: w.store.selected("LEGACY00"))
        self.assertEqual(w.checked_rows()[0]["key"], "LEGACY00")

    def test_preview_first_titles_revision_cache_and_forced_scan(self):
        from threading import Event
        from zotero_mineru.clients import ZoteroClient
        w = self.window
        nodes = self.prepare_categories()
        for i in range(110):
            self.service.paper(f"BIG{i:05}", f"Large {i}", collections=("FOLDER0C",))
        release = Event()
        original = ZoteroClient.papers
        requests = []

        def read(client, keys, *args):
            if keys == ["FOLDER0C"]:
                requests.append(1)
                release.wait(5)
            return original(client, keys, *args)

        with mock.patch.object(ZoteroClient, "papers", read):
            try:
                self.click_category(nodes["FOLDER0C"])
                self.wait(lambda: len(w._rows) == 40)
                self.assertFalse(w.switch.isEnabled())
                self.assertFalse(w.checked_rows())
                self.assertEqual(w.total_label.text(), "40+")
            finally:
                release.set()
            self.wait(lambda: len(w._rows) == 111 and not w._preview_busy)
            self.click_category(nodes["FOLDER0A"])
            self.click_category(nodes["FOLDER0C"])
            self.assertEqual(len(w._rows), 111)
            self.wait(lambda: not w._preview_busy)
            self.assertEqual(len(requests), 1)
            original_first = w._rows[0]
            self.service.state["items"].pop("BIG00045")
            self.service.state["items"]["BIG00046"]["data"]["title"] = "Revised title"
            self.service.state["revision"] += 1
            w._refresh_preview()
            self.wait(lambda: len(w._rows) == 110 and not w._preview_busy)
            self.assertIs(w._rows[0], original_first)
            self.assertTrue(any(p["title"] == "Revised title" for p in w._rows))
            self.assertEqual(len(requests), 2)
            self.service.state["items"].pop("BIG00047")
            w.scan_button.click()
            self.wait(lambda: len(w._rows) == 109 and not w._preview_busy)
            self.assertEqual(len(requests), 3)
        self.assertEqual(w.selected_collections(), ["FOLDER0A", "FOLDER0B"])
        self.assertFalse(self.service.state["uploads"])

    def test_rapid_switch_drops_real_delayed_result(self):
        from threading import Event
        from zotero_mineru.clients import ZoteroClient
        w = self.window
        nodes = self.prepare_categories()
        entered, release = Event(), Event()
        real = ZoteroClient.papers

        def block(client, *args):
            papers = real(client, *args)
            entered.set()
            release.wait(5)
            return papers

        with mock.patch.object(ZoteroClient, "papers", block):
            try:
                self.click_category(nodes["FOLDER0C"])
                self.wait(entered.is_set)
                for tag in "AB"*20:
                    self.click_category(nodes["FOLDER0"+tag])
                    self.assertTrue(all(p["title"].startswith(tag) for p in w._rows))
            finally:
                release.set()
            self.wait(lambda: not w._preview_pool.activeThreadCount())
        APP.processEvents()
        self.assertEqual([p["title"] for p in w._rows], [f"B paper {i}" for i in range(3)])
        self.assertFalse(w._preview_token)
        self.assertFalse(self.service.state["uploads"])

    def test_batch_choices_across_sql_pages(self):
        store = self.window.store
        keys = [f"K{i:07}" for i in range(10000)]
        store.set_choices(keys, True)
        store.set_choices(keys[1::2], False)
        for i in (0, 399, 400, 9999):
            store.set_value("pdf:" + keys[i], f"PDF{i}")
        checked, sources = store.paper_choices(keys)
        self.assertEqual(checked, set(keys[::2]))
        self.assertEqual(sources, {keys[i]: f"PDF{i}" for i in (0, 399, 400, 9999)})

    def test_review_whole_tree_deduplicated_unfiltered_and_cancel(self):
        w = self.window
        nodes = self.prepare_categories()
        self.click_category(nodes["FOLDER0A"])
        w.paper_search.setText("hide every row")
        w.include_sub.setChecked(True)
        # The hierarchy and attachments change in Zotero before the click.
        self.service.state["collections"][-1]["data"]["parentCollection"] = "FOLDER0B"
        self.service.state["collections"].append({"key": "FOLDER0D", "data": {"name": "D", "parentCollection": "FOLDER0C"}})
        self.service.state["items"]["PAPER0A0"]["data"]["collections"].append("FOLDER0B")
        self.service.markdown("SUMM0001", "PAPER0C0", self.root / "SUM_test.md")
        self.service.markdown("FULL0001", "PAPER0B0", self.root / "full.md")
        self.service.paper("NODOC001", "No attachments", collections=["FOLDER0D"])
        for i in range(55):
            self.service.paper(f"DEEP{i:04}", f"Deep {i}", collections=["FOLDER0D"])
        shown = []

        def cancel(dialog):
            table = dialog.findChild(QTreeWidget)
            shown.append({table.topLevelItem(i).text(5): table.topLevelItem(i).text(0)
                          for i in range(table.topLevelItemCount())})
            return 0

        with mock.patch.object(w, "smoke", False), mock.patch.object(ReviewDialog, "exec", cancel):
            w.scan_button.click()
            self.wait(lambda: shown)
            self.assertEqual(len(shown[0]), 63)
            self.assertEqual(shown[0]["NODOC001"], "缺少原文 PDF")
            self.assertEqual(shown[0]["PAPER0C0"], "立即转换")
            self.assertIn("DEEP0054", shown[0])
            self.assertNotIn("PAPER0B0", shown[0])
            w.include_sub.setChecked(False)
            w.scan_button.click()
            self.wait(lambda: len(shown) == 2)
            self.assertEqual(len(shown[1]), 6)
            self.assertNotIn("PAPER0C0", shown[1])
        self.assertFalse(w.store.jobs())
        self.assertFalse(w.checked_rows())
        self.assertFalse(self.service.state["uploads"])

    def test_review_translation_and_summary_while_previewing_other_folder(self):
        w = self.window
        nodes = self.prepare_categories()
        self.click_category(nodes["FOLDER0C"])
        self.wait(lambda: w._preview_token and not w._preview_busy)
        self.service.state["protocol"] = 5
        self.service.pdf("BILING01", "PAPER0A0", "双语_existing.pdf")
        self.service.pdf("MONO0001", "PAPER0A1", "译文_only.pdf")
        self.service.markdown("SUMM0001", "PAPER0B0", self.root / "SUM_test.md")
        self.service.markdown("FULL0002", "PAPER0B1", self.root / "MD_test.md")
        w.llm_key.setText("sk-test-key-123456")
        reports = []

        def confirm(dialog):
            reports.append((dialog.windowTitle(), dialog.findChild(QTreeWidget).topLevelItemCount()))
            return 1

        with mock.patch.object(w, "smoke", False), mock.patch.object(ReviewDialog, "exec", confirm), \
                mock.patch("zotero_mineru.gui.engine_command", return_value=["test"]), \
                mock.patch.object(w.translator, "command") as translate, mock.patch.object(w.summarizer, "command") as summarize:
            w.translate_btn.click()
            self.wait(lambda: len(reports) == 1)
            w.summary_btn.click()
            self.wait(lambda: len(reports) == 2)
            self.assertEqual(reports, [("扫描结果 · 双语 PDF", 6), ("扫描结果 · AI 总结", 6)])
            queued = [call.args[1] for call in translate.call_args_list if call.args[0] == "enqueue"]
            self.assertEqual({k for k, _ in queued[0]}, {"PAPER0" + key for key in ("A1","A2","A3","B0","B1","B2")})
            summarize.assert_any_call("enqueue", [("PAPER0B1", "B paper 1")])
        self.assertFalse(self.service.state["uploads"], "conversion first requires separate consent")

    def test_deepseek_efforts_follow_provider_and_save_separately(self):
        w = self.window
        self.assertEqual(w.summary_effort.currentData(), "high")
        self.assertFalse(hasattr(w, "revision_effort"))
        self.assertTrue(w.summary_vision.isChecked())
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("deepseek"))
        self.assertFalse(w.summary_effort.isHidden())
        for combo, value in ((w.summary_effort,"low"), (w.research_effort,"none")):
            combo.setCurrentIndex(combo.findData(value))
        self.assertIn("low", w._summary_notice())
        self.assertTrue(w.save_settings())
        data = Config(w.config.home).data
        self.assertEqual([data[k+"_deepseek_effort"] for k in ("summary","research")],["low","none"])
        self.assertFalse(hasattr(w,"alias_button"))
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("openai"))
        self.assertTrue(w.summary_effort.isHidden())
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("deepseek"))
        self.assertEqual(w.summary_effort.currentData(),"low")
        w.summary_agent.setCurrentIndex(w.summary_agent.findData("codex"))
        self.assertTrue(w.summary_effort.isHidden())

    def test_siliconflow_qwen_prefill_reopen_and_restore_official_addresses(self):
        from PySide6.QtWidgets import QPushButton
        from zotero_mineru.llm import LLMClient
        from zotero_mineru.translation import translation_model
        from zotero_mineru.researcher import research_model
        defaults = [("siliconflow", "https://api.siliconflow.cn/v1", "deepseek-ai/DeepSeek-V3.2"),
                    ("qianwen", "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1", "qwen3.8-flash"),
                    ("qwen", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus")]
        w = self.window
        for provider, base, model in defaults:
            w.llm_provider.setCurrentIndex(w.llm_provider.findData(provider))
            self.assertEqual((w.llm_base.text(), w.llm_model.currentText()), (base, model))
            w.llm_key.setText("test-" + provider)
        self.assertTrue(w.save_settings())
        home = w.config.home
        self.close_window()
        self.window = w = Window(Config(home), smoke=True)
        self.wait(lambda: len(self.window._rows) == 6)
        reset = next(b for b in w.findChildren(QPushButton) if b.text() == "恢复默认地址")
        for provider, base, model in defaults:
            w.llm_provider.setCurrentIndex(w.llm_provider.findData(provider))
            self.assertEqual((w.llm_base.text(), w.llm_model.currentText()), (base, model))
            self.assertEqual(w.llm_key.text(), "test-" + provider)
            w.llm_base.setText("https://example.invalid/v1")
            w.llm_provider.setCurrentIndex(w.llm_provider.findData("deepseek"))
            w.llm_provider.setCurrentIndex(w.llm_provider.findData(provider))
            self.assertEqual(w.llm_base.text(), "https://example.invalid/v1")
            reset.click()
            self.assertEqual(w.llm_base.text(), base)
            self.assertTrue(w.save_settings())
            saved = Config(home)
            for resolve in (translation_model, research_model):
                p, selected, endpoint = resolve(saved.data)
                client = LLMClient(p, saved.llm_keys[p], selected, endpoint)
                self.assertEqual((client.provider, client.model, client.base), (provider, model, base))
                self.assertEqual(client._url("/chat/completions"), base + "/chat/completions")

    def test_siliconflow_text_models_switching_and_list_updates(self):
        w = self.window
        for box in (w.llm_provider, w.research_provider, w.translate_provider):
            box.setCurrentIndex(box.findData("siliconflow"))
        self.assertEqual(w.llm_base.text(), "https://api.siliconflow.cn/v1")
        self.assertEqual(w.llm_model.currentText(), "deepseek-ai/DeepSeek-V3.2")
        self.assertFalse(w.summary_modes["sf_switch"].isHidden())
        w.llm_model.setCurrentText("deepseek-ai/DeepSeek-V4-Flash")
        s = w.summary_modes["sf_level"]
        self.assertFalse(s.isHidden())
        s.setCurrentIndex(s.findData("max"))
        self.assertIn("max", w._summary_notice())
        w.translate_model.setCurrentText("Qwen/Qwen3.6-35B-A3B")
        self.assertFalse(w.translate_efforts["sf_switch"].isHidden())
        self.assertEqual(w.translate_efforts["sf_switch"].currentData(), "none")
        w.research_model.setCurrentText("Pro/zai-org/GLM-5.2")
        self.assertFalse(w.research_modes["sf_level"].isHidden())
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("qianwen"))
        choices = ["Pro/zai-org/GLM-5.2", "new/text"]
        w.handle_event("llm_models", ("siliconflow", choices))
        self.assertEqual(w.llm_model.currentText(), "qwen3.8-flash")
        self.assertEqual(w.llm_model.findText("new/text"), -1)
        self.assertEqual(w.research_model.findText("new/text"), 1)
        self.assertEqual(w.translate_model.findText("new/text"), 1)
        self.assertEqual(w.translate_model.currentText(), "Qwen/Qwen3.6-35B-A3B")
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("siliconflow"))
        self.assertEqual(w.llm_model.findText("new/text"), 1)
        self.assertEqual(w.llm_model.currentText(), "deepseek-ai/DeepSeek-V4-Flash")
        self.assertTrue(w.save_settings())
        self.assertEqual(Config(w.config.home).data["summary_sf_level_effort"], "max")

    def test_qwen_text_presets_separate_keys_and_task_controls(self):
        w = self.window
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("qwen"))
        w.llm_key.setText("dashscope-key")
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("qianwen"))
        self.assertEqual(w.llm_base.text(), "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1")
        self.assertEqual(w.llm_model.currentText(), "qwen3.8-flash")
        self.assertFalse(w.llm_key.text())
        w.llm_key.setText("beijing-key")
        s = w.summary_modes["qwen38"]
        t = w.translate_efforts["qwen38"]
        self.assertFalse(s.isHidden() or t.isHidden() or w.research_modes["qwen38"].isHidden())
        self.assertEqual((s.currentData(), t.currentData()), ("", "none"))
        self.assertEqual(s.findData("high"), -1)
        s.setCurrentIndex(s.findData("medium"))
        self.assertIn("medium", w._summary_notice())
        w.research_provider.setCurrentIndex(w.research_provider.findData("qianwen"))
        w.research_model.setCurrentText("qwen4-max")
        r = w.research_modes["qwen4"]
        self.assertFalse(r.isHidden())
        self.assertEqual(r.findData("medium"), -1)
        r.setCurrentIndex(r.findData("high"))
        w.llm_model.setCurrentText("qwen3.7-max")
        self.assertTrue(s.isHidden() and t.isHidden())
        self.assertFalse(w.summary_modes["qwen_switch"].isHidden())
        w.llm_model.setCurrentText("qwen-long")
        self.assertTrue(all(box.isHidden() for box in w.summary_modes.values()))
        w.llm_model.setCurrentText("qwen3.8-flash")
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("qwen"))
        self.assertEqual(w.llm_key.text(), "dashscope-key")
        self.assertEqual(w.llm_model.currentText(), "qwen-plus")
        self.assertTrue(s.isHidden() and t.isHidden())
        self.assertFalse(r.isHidden())
        self.assertTrue(w.save_settings())
        saved = Config(w.config.home)
        self.assertEqual(saved.llm_keys["qianwen"], "beijing-key")
        self.assertEqual(saved.llm_keys["qwen"], "dashscope-key")
        self.assertEqual(saved.data["summary_qwen38_effort"], "medium")
        self.assertEqual(saved.data["research_qwen4_effort"], "high")
        self.assertEqual(saved.data["translate_qwen38_effort"], "none")

    def test_ark_endpoint_keys_and_independent_efforts(self):
        w = self.window
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("deepseek"))
        w.llm_key.setText("original-key")
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("ark"))
        self.assertEqual(w.llm_base.text(), "https://ark.cn-beijing.volces.com/api/v3")
        self.assertEqual(w.llm_key.text(), "")
        self.assertTrue(w.llm_model.currentText().startswith("doubao-seed-"))
        w.llm_model.setCurrentText("ep-20261230120000-test")
        w.llm_key.setText("ark-test-key")
        for box, value in ((w.summary_ark, "high"), (w.research_ark, "low"), (w.translate_efforts["ark"], "none")):
            self.assertFalse(box.isHidden())
            self.assertEqual(box.currentData(), "")
            box.setCurrentIndex(box.findData(value))
        self.assertIn("high", w._summary_notice())
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("deepseek"))
        self.assertTrue(w.summary_ark.isHidden() and w.research_ark.isHidden())
        self.assertEqual(w.llm_key.text(), "original-key")
        w.translate_provider.setCurrentIndex(w.translate_provider.findData("ark"))
        w.research_provider.setCurrentIndex(w.research_provider.findData("ark"))
        self.assertFalse(w.translate_efforts["ark"].isHidden() or w.research_ark.isHidden())
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("ark"))
        self.assertEqual(w.llm_model.currentText(), "ep-20261230120000-test")
        self.assertTrue(w.save_settings())
        saved = Config(w.config.home)
        self.assertEqual(saved.llm_keys["ark"], "ark-test-key")
        self.assertEqual(saved.llm_keys["deepseek"], "original-key")
        self.assertEqual(saved.data["llm_models"]["ark"], "ep-20261230120000-test")
        self.assertEqual([saved.data[t+"_ark_effort"] for t in ("summary", "research", "translate")],
                         ["high", "low", "none"])
        w.summary_agent.setCurrentIndex(w.summary_agent.findData("codex"))
        self.assertTrue(w.summary_ark.isHidden())

    def test_kimi_separate_keys_efforts_and_batch_size(self):
        w = self.window
        w.summary_concurrency.setValue(7)
        w.translate_qps.setValue(3)
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("moonshot"))
        w.llm_model.setCurrentText("kimi-k3.2-flash")
        w.llm_key.setText("test-open")
        s, t = w.summary_kimi["moonshot"], w.translate_efforts["moonshot"]
        self.assertFalse(s.isHidden() or t.isHidden())
        self.assertEqual((s.currentData(), t.currentData()), ("high", "low"))
        s.setCurrentIndex(s.findData("xhigh"))
        t.setCurrentIndex(t.findData("medium"))
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("kimi_code"))
        self.assertTrue(s.isHidden() and t.isHidden())
        self.assertEqual(w.llm_key.text(), "")
        w.llm_key.setText("test-member")
        a, b = w.summary_kimi["kimi_code"], w.translate_efforts["kimi_code"]
        self.assertFalse(a.isHidden() or b.isHidden())
        self.assertEqual([a.itemData(i) for i in range(a.count())], ["low", "high", "max"])
        self.assertEqual((a.currentData(), b.currentData()), ("high", "low"))
        self.assertFalse(w.summary_auto.isHidden())
        self.assertFalse(w.work_summary_auto.isChecked())
        a.setCurrentIndex(a.findData("low"))
        b.setCurrentIndex(b.findData("max"))
        self.assertTrue(w.save_settings())
        saved = Config(w.config.home)
        self.assertEqual(saved.llm_keys["moonshot"], "test-open")
        self.assertEqual(saved.llm_keys["kimi_code"], "test-member")
        self.assertEqual([saved.data[k] for k in ("summary_moonshot_effort", "translate_moonshot_effort",
                         "summary_kimi_code_effort", "translate_kimi_code_effort", "summary_concurrency",
                         "translate_qps")], ["xhigh", "medium", "low", "max", 7, 3])
        with mock.patch("zotero_mineru.gui.QInputDialog.getInt", return_value=(2, True)):
            self.assertEqual(w._member_batch([1, 2, 3], "总结"), [1, 2])
        w.translate_provider.setCurrentIndex(w.translate_provider.findData("moonshot"))
        self.assertFalse(t.isHidden() or a.isHidden())
        self.assertTrue(b.isHidden())
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("moonshot"))
        self.assertEqual(w.llm_key.text(), "test-open")
        w.llm_model.setCurrentText("kimi-latest")
        self.assertTrue(s.isHidden())
        w.translate_model.setCurrentText("kimi-k3.2-flash")
        self.assertFalse(t.isHidden())
        w.translate_agent.setCurrentIndex(w.translate_agent.findData("codex"))
        self.assertTrue(t.isHidden())

    def test_kimi_collection_batch_limits_summary_and_translation(self):
        from zotero_mineru.review import ReviewDialog, Missing
        rows = [dict(key=str(i), title=str(i), creator="", date="", collections="") for i in (3, 1, 2)]
        for task in ("summary", "translation"):
            dialog = ReviewDialog(self.window, task, "test", 3, [Missing(row) for row in rows], "", "", member=True)
            dialog.batch.setValue(2)
            self.assertEqual([row["key"] for row in dialog.direct], ["1", "2"])
            dialog.deleteLater()

    def test_translation_effort_follows_effective_provider_and_is_independent(self):
        w = self.window
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("deepseek"))
        self.assertFalse(w.translate_effort.isHidden())
        self.assertEqual(w.translate_effort.currentData(), "none")
        w.translate_effort.setCurrentIndex(w.translate_effort.findData("max"))
        self.assertTrue(w.save_settings())
        data = Config(w.config.home).data
        self.assertEqual(data["translate_deepseek_effort"], "max")
        self.assertEqual(data["summary_deepseek_effort"], "high")
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("ollama"))
        self.assertTrue(w.translate_effort.isHidden())
        w.translate_provider.setCurrentIndex(w.translate_provider.findData("openai"))
        openai = w.translate_efforts["openai"]
        self.assertFalse(openai.isHidden())
        openai.setCurrentIndex(openai.findData("medium"))
        w.translate_provider.setCurrentIndex(w.translate_provider.findData("deepseek"))
        self.assertTrue(openai.isHidden())
        self.assertFalse(w.translate_effort.isHidden())
        self.assertEqual(w.translate_effort.currentData(), "max")
        self.assertTrue(w.save_settings())
        self.assertEqual(Config(w.config.home).data["translate_openai_effort"],"medium")
        w.translate_agent.setCurrentIndex(w.translate_agent.findData("codex"))
        self.assertTrue(w.translate_effort.isHidden())

    def test_deleting_one_language_does_not_offer_to_regenerate_both(self):
        w = self.window
        row = {"key": "PARENT01", "title": "Example", "summaries": [{"key": "ZH01"}, {"key": "EN01"}]}
        with mock.patch.object(w, "_rows", [row]), mock.patch.object(QMessageBox, "question") as ask:
            w.after_trash({"paper": "PARENT01", "kinds": ["summary"], "removed_summaries": ["EN01"]})
            ask.assert_not_called()

    def test_summary_and_translation_have_no_post_review_actions(self):
        w = self.window
        self.assertFalse(hasattr(w, "summary_workflow"))
        self.assertFalse(hasattr(w, "resummary_action"))
        self.assertFalse(hasattr(w, "review_candidates"))
        self.assertFalse(hasattr(w, "show_quality"))
        self.assertTrue(w.save_settings())
        self.assertEqual(w.config.data["summary_workflow"], "bilingual")

    def test_work_auto_switch_is_synced_and_persisted(self):
        w = self.window
        self.assertFalse(w.work_summary_auto.isChecked() or w.summary_auto.isChecked())
        self.assertFalse(w.work_summary_auto.isHidden())
        self.assertEqual(w._conversion_summary_notice(), "")
        w.work_summary_auto.click()
        self.assertTrue(w.summary_auto.isChecked())
        self.assertTrue(Config(w.config.home).data["summary_auto"])
        self.assertIn("自动", w._conversion_summary_notice())
        w.summary_auto.click()
        self.assertFalse(w.work_summary_auto.isChecked())
        self.assertTrue(w.save_settings())
        self.assertFalse(Config(w.config.home).data["summary_auto"])
        with mock.patch.object(w.config, "save", side_effect=OSError("只读")):
            w.work_summary_auto.click()
        self.assertFalse(w.work_summary_auto.isChecked() or w.summary_auto.isChecked() or w.config.data["summary_auto"])

    def test_kimi_auto_only_for_confirmed_conversion(self):
        w = self.window
        w.llm_provider.setCurrentIndex(w.llm_provider.findData("kimi_code"))
        w.llm_key.setText("test-member")
        self.assertTrue(w.save_settings())
        w.work_summary_auto.click()
        self.assertIn("会员额度", w._conversion_summary_notice())
        self.assertTrue(Config(w.config.home).data["summary_auto"])
        w.summarizer.close()
        w.summarizer.join(5)
        self.service.paper("PDFONLY1", "Confirmed conversion")
        self.service.pdf("SOURCE01", "PDFONLY1", "first.pdf")
        w.engine.mineru_factory = self.service.engine.mineru_factory
        w.engine.stable_seconds = 0
        with mock.patch.object(w, "smoke", False), mock.patch.object(ReviewDialog, "exec", return_value=1):
            w.scan_button.click()
            self.wait(lambda: "PDFONLY1" in w.store.summaries())
        self.assertEqual(w.store.job("PDFONLY1")["stage"], "done")
        meta = w.store.summaries()["PDFONLY1"]["meta"]
        self.assertTrue(meta["approved"])
        self.assertFalse(meta["auto"])
        self.assertEqual(meta["destination"][0], "kimi_code")
        with mock.patch.object(w.engine, "command") as command:
            w._start_conversion(["PARENT01"])
            command.assert_called_once_with("start_review", (["PARENT01"], True))
            w.work_summary_auto.click()
            w._start_conversion(["PARENT02"])
            command.assert_called_with("start", ["PARENT02"])

    def test_review_confirm_converts_only_missing_and_chains_on_explicit_consent(self):
        w = self.window
        self.service.paper("NEWPDF01", "PDF without full text")
        self.service.pdf("FILE0001", "NEWPDF01", "original.pdf")
        self.service.paper("NOPDF001", "No PDF")
        w.llm_key.setText("sk-test-key-123456")
        w.engine.mineru_factory = self.service.engine.mineru_factory
        w.engine.stable_seconds = 0
        w.summarizer.close()
        w.summarizer.join(5)

        def confirm(dialog):
            dialog.convert.setChecked(True)
            return 1

        with mock.patch.object(w, "smoke", False), mock.patch.object(ReviewDialog, "exec", confirm):
            w.summary_btn.click()
            self.wait(lambda: "NEWPDF01" in w.store.summaries())
        self.assertEqual(set(w.store.jobs()), {"NEWPDF01"})
        self.assertEqual(w.store.job("NEWPDF01")["stage"], "done")
        self.assertTrue(w.store.summaries()["NEWPDF01"]["meta"]["approved"])
        self.assertNotIn("NOPDF001", w.store.summaries())
        self.assertFalse(w.config.data["summary_auto"])

    def test_review_markdown_confirmation_excludes_existing_and_does_not_use_preview(self):
        w = self.window
        self.service.paper("TOREAD01", "Pending paper")
        self.service.pdf("FIRSTPDF", "TOREAD01", "file.pdf")
        self.service.markdown("ONLYCARD", "TOREAD01", self.root / "SUM_card.md")
        self.service.paper("DELETED1", "Deleted paper")
        self.service.state["items"]["DELETED1"]["data"]["deleted"] = 1
        self.service.state["items"]["USERMD02"]["data"]["deleted"] = 1
        w.paper_search.setText("invisible")
        w.engine.mineru_factory = self.service.engine.mineru_factory
        w.engine.stable_seconds = 0
        with mock.patch.object(w, "smoke", False), mock.patch.object(ReviewDialog, "exec", return_value=1) as ask:
            w.scan_button.click()
            self.wait(lambda: len(self.service.state["attach_requests"]) == 2)
            self.wait(lambda: not w._watching)
            ask.assert_called_once()
        sent = {d["parent_key"] for d in self.service.state["attach_requests"]}
        self.assertEqual(sent, {"TOREAD01", "NOSUMMRY"})
        self.assertFalse(w.store.summaries())

    def test_review_ignores_stale_response_and_failed_scan(self):
        from threading import Event
        from zotero_mineru.clients import ZoteroClient, ServiceError
        w = self.window
        entered, release = Event(), Event()
        real = ZoteroClient.papers

        def block(client, *args):
            entered.set()
            release.wait(5)
            return real(client, *args)

        with mock.patch.object(w, "_confirm_review") as offer, mock.patch.object(QMessageBox, "warning") as warning:
            with mock.patch.object(ZoteroClient, "papers", block):
                try:
                    w.scan_button.click()
                    self.wait(entered.is_set)
                    w.include_sub.toggle()
                finally:
                    release.set()
                self.wait(lambda: w.scan_button.isEnabled())
            with mock.patch.object(ZoteroClient, "papers", side_effect=ServiceError("模拟读取失败")):
                w.scan_button.click()
                self.wait(lambda: warning.called)
            self.assertIn("模拟读取失败", warning.call_args.args[2])
            offer.assert_not_called()
            self.assertFalse(self.service.state["uploads"])

    def test_visible_scan_button_refreshes_collection(self):
        w = self.window
        w.show()
        APP.processEvents()
        btn = w.scan_button
        self.assertTrue(btn.isVisible())
        self.assertEqual(btn.text(), "立即扫描")
        self.assertFalse(btn.icon().isNull())
        self.service.paper("SCAN0001", "New paper in selected collection")
        self.service.pdf("SCANPDF1", "SCAN0001", "new.pdf")
        with mock.patch.object(w, "scan", wraps=w.scan) as scan:
            QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
            scan.assert_called_once_with(prompt=True)
        self.wait(lambda: any(row["key"] == "SCAN0001" for row in w._rows))
        self.assertFalse(w._watching)
        self.assertFalse(self.service.state["uploads"])

    def test_wheel_never_steps_choices_or_numbers(self):
        w = self.window
        combos = w.findChildren(QComboBox)
        spins = w.findChildren(QSpinBox)
        self.assertIn(w.model, combos)
        self.assertIn(w.research_provider, combos)
        self.assertIn(w.status_filter, combos)
        self.assertIn(w.port, spins)
        for field in combos + spins:
            with self.subTest(field=next((k for k, v in vars(w).items() if v is field), field)):
                changes = []
                signal = field.currentIndexChanged if isinstance(field, QComboBox) else field.valueChanged
                signal.connect(changes.append)
                pos = field.rect().center()
                for delta in (-120, 120, -240, 240):
                    event = QWheelEvent(pos, field.mapToGlobal(pos), QPoint(), QPoint(0, delta),
                                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                        Qt.ScrollPhase.NoScrollPhase, False)
                    APP.sendEvent(field, event)
                self.assertEqual(changes, [])

    def test_mineru_limit_and_expiry_dialog(self):
        w = self.window
        control = w.mineru_concurrency
        self.assertEqual((control.minimum(), control.value(), control.maximum()), (1, 20, 50))
        control.setValue(72)
        self.assertTrue(w.save_settings())
        self.assertEqual(Config(self.root / "app").data["mineru_concurrency"], 50)
        w.handle_event("mineru_auth", ("A0211", "API Token 已过期"))
        self.assertFalse(w.mineru_warning.isHidden())
        box = w._token_dialog
        self.assertIn("已过期", box.windowTitle())
        with mock.patch("zotero_mineru.gui.QDesktopServices.openUrl") as launch:
            next(b for b in box.buttons() if "官网" in b.text()).click()
            self.assertEqual(launch.call_args.args[0].toString(), "https://mineru.net/apiManage/token")
        self.assertFalse(w.mineru_warning.isHidden())
        w.handle_event("mineru_verified", None)
        self.assertTrue(w.mineru_warning.isHidden())
        self.assertEqual(w.token_state.text(), "已验证")

    def test_scroll_settings_and_select_explicitly(self):
        w = self.window
        w.tabs.setCurrentWidget(w.settings_page)
        w.show()
        APP.processEvents()
        area = w.settings_page.findChild(QScrollArea)
        bar = area.verticalScrollBar()
        for field in (w.model, w.language, w.llm_model, w.port):
            area.ensureWidgetVisible(field)
            field.setFocus()
            APP.processEvents()
            self.assertTrue(field.hasFocus())
            before = field.currentText() if isinstance(field, QComboBox) else field.value()
            start = bar.value()
            delta = -120 if start < bar.maximum() else 120
            pos = field.mapTo(w, field.rect().center())
            QTest.wheelEvent(w.windowHandle(), pos, QPoint(0, delta))
            APP.processEvents()
            self.assertNotEqual(bar.value(), start)
            self.assertEqual(field.currentText() if isinstance(field, QComboBox) else field.value(), before)

        combo = w.model
        area.ensureWidgetVisible(combo)
        APP.processEvents()
        QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
        view = combo.view()
        self.assertTrue(view.isVisible())
        # Let Qt finish suppressing the mouse release that opened the popup.
        QTest.qWait(APP.doubleClickInterval() + 50)
        target = 1 - combo.currentIndex()
        row = view.model().index(target, 0)
        QTest.mouseMove(view.viewport(), view.visualRect(row).center())
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(row).center())
        APP.processEvents()
        self.assertEqual(combo.currentIndex(), target)
        self.assertTrue(w.save_settings())
        self.assertEqual(Config(w.config.home).data["model"], combo.itemData(target))

    def test_open_model_list_scrolls_without_replacing_typed_model(self):
        w = self.window
        w.tabs.setCurrentWidget(w.settings_page)
        w.show()
        combo = w.llm_model
        combo.addItems([f"example-{i}" for i in range(80)])
        combo.setEditText("custom-model")
        w.settings_page.findChild(QScrollArea).ensureWidgetVisible(combo)
        combo.showPopup()
        APP.processEvents()
        try:
            view = combo.view()
            bar = view.verticalScrollBar()
            bar.setValue(0)
            self.assertTrue(view.isVisible())
            viewport = view.viewport()
            pos = viewport.rect().center()
            APP.sendEvent(viewport, QWheelEvent(pos, viewport.mapToGlobal(pos), QPoint(), QPoint(0, -120),
                                                 Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                                 Qt.ScrollPhase.NoScrollPhase, False))
            APP.processEvents()
            self.assertGreater(bar.value(), 0)
            self.assertEqual(combo.currentText(), "custom-model")
        finally:
            combo.hidePopup()

    def test_engine_rollback_hold_blocks_auto_only(self):
        from zotero_mineru import engine_updates as eu
        w = self.window
        w.config.data.update(check_engine_updates=True, auto_install_engine=True, check_updates=False)
        box = w.updates
        box.candidate = eu.Package("2.8.8","0.8.2","a"*64,300)
        with mock.patch.object(eu, "state", return_value={"active":"2.8.4","hold":"2.8.8"}), \
                mock.patch.object(w,"install_engine") as install, mock.patch("zotero_mineru.updates.busy",return_value=False):
            box.refresh_engine()
            self.assertIn("暂停",box.engine_status.text())
            box.auto_engine()
            install.assert_not_called()
            box.engine_update.click()
            install.assert_called_once_with()
            box.candidate=eu.Package("2.9.0","0.9.0","b"*64,300)
            box.refresh_engine()
            box.auto_engine()
            install.assert_called_with(automatic=True)

    def test_engine_updates_wait_until_idle(self):
        from zotero_mineru import engine_updates as eu
        w = self.window
        box = w.updates
        w.config.data.update(check_engine_updates=True, auto_install_engine=True, check_updates=False)
        box.candidate = eu.Package("2.9.0","0.8.3","a"*64,300)
        box.refresh_engine()
        with mock.patch.object(w,"install_engine") as install:
            with mock.patch("zotero_mineru.updates.busy",return_value=True):
                box.auto_engine()
                self.assertTrue(box.idle_engine.isActive())
                install.assert_not_called()
            with mock.patch("zotero_mineru.updates.busy",return_value=False):
                box.auto_engine()
                self.assertFalse(box.idle_engine.isActive())
                install.assert_called_once_with(automatic=True)

    def test_installed_engine_suppresses_startup_download_prompt(self):
        with mock.patch("zotero_mineru.gui.engine_command", return_value=["installed.exe"]), \
                mock.patch.object(QMessageBox, "question") as question:
            self.window.offer_engine_download()
        question.assert_not_called()

    def test_missing_engine_offers_download_and_manual_button_works(self):
        with mock.patch("zotero_mineru.gui.engine_command", return_value=None), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                mock.patch.object(self.window, "install_engine") as install:
            self.window.offer_engine_download()
        install.assert_called_once()
        self.assertEqual(self.window.download_engine_button.text(), "安装或更新引擎")

    def test_resource_download_updates_progress_and_reenables_button(self):
        self.window.download_engine_button.setEnabled(False)
        self.window.handle_event("engine_download", {"text": "正在下载：12 MB", "percent": 25})
        self.assertIn("12 MB", self.window.translate_engine_label.text())
        self.assertEqual(self.window.resource_progress.value(), 25)
        self.assertFalse(self.window.resource_progress.isHidden())
        with mock.patch.object(QMessageBox, "information") as information:
            self.window.handle_event("engine_download_done", {"ok": True, "text": "下载和配置成功"})
        information.assert_called_once()
        self.assertTrue(self.window.download_engine_button.isEnabled())
        self.assertEqual(self.window.resource_progress.value(), 100)

    def test_resource_install_progress_and_failure_dialog(self):
        self.window.handle_event("engine_download", {"text": "正在校验…", "percent": None})
        self.assertEqual(self.window.resource_progress.maximum(), 0)
        self.window.handle_event("engine_download", {"text": "正在解压配置…", "percent": 60})
        self.assertEqual(self.window.resource_progress.value(), 60)
        with mock.patch.object(QMessageBox, "warning") as warning, \
                mock.patch.object(QMessageBox, "information") as information:
            self.window.handle_event("engine_download_done", {"ok": False, "text": "下载失败"})
        warning.assert_called_once()
        information.assert_not_called()
        self.assertEqual(self.window.resource_progress.value(), 0)

    def test_search_limits_actions_and_preserves_checks(self):
        w = self.window
        with mock.patch.object(w.engine, "command") as engine:
            for key in ("LEGACY00", "LEGACY02"):
                w.paper_model.setData(w.paper_model.index(self.row(key), 0), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
            w.paper_search.setText("  leGaCy 0 ")
            self.assertEqual([r["key"] for r in w.checked_rows()], ["LEGACY00"])
            self.assertIn("已隐藏 1", w.selected_label.text())
            w.llm_key.setText("sk-test-key-123456")
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                    mock.patch.object(w.summarizer, "command") as summary:
                w.generate_summaries()
            summary.assert_any_call("enqueue", [("LEGACY00", "Legacy 0")])
            w.header_clicked(0)
            engine.assert_called_with("choice", (["LEGACY00"], False))
            w.paper_search.setText("no papers match")
            self.assertFalse(w.table.empty.isHidden())
            self.assertEqual(w.checked_rows(), [])
            w.paper_search.setText("2.PDF")
            self.assertTrue(w.table.empty.isHidden())
            self.assertEqual([r["key"] for r in w.checked_rows()], ["LEGACY02"])
            w.paper_search.clear()
            self.assertEqual([r["key"] for r in w.checked_rows()], ["LEGACY02"])
            self.assertEqual(self.service.state["attach_requests"], [])

    def test_scan_offer_and_actions_ignore_hidden_papers(self):
        w = self.window
        for r in w._rows:
            r.update(markdowns=[], status="未勾选")
        w.table.setCurrentIndex(w.paper_model.index(0, 0, w.paper_model.index(self.row("LEGACY02"), 0)))
        w.paper_search.setText("legacy 1")
        self.assertEqual(w._current(), (None, None))
        with mock.patch.object(w, "smoke", False), mock.patch.object(w, "save_settings", return_value=True), \
                mock.patch.object(w.engine, "command") as engine, mock.patch("zotero_mineru.gui.QMessageBox") as box:
            dialog = box.return_value
            dialog.clickedButton.return_value = dialog.addButton.return_value
            w.offer_conversion()
            self.assertEqual(engine.call_args_list, [
                mock.call("choice", (["LEGACY01"], True)), mock.call("start", ["LEGACY01"])])
            self.assertNotIn("Legacy 2", dialog.setInformativeText.call_args.args[0])

    def test_compact_navigation_columns_and_log(self):
        w = self.window
        w.resize(980, 610)
        w.show()
        for i in (1, 3, 2, 2, 0):
            w.nav_buttons[i].click()
            APP.processEvents()
            self.assertEqual(w.tabs.currentIndex(), i)
            self.assertEqual([j for j,b in enumerate(w.nav_buttons) if b.isChecked()], [i])
            if i == 2:
                w.settings_links[-1].click()
                self.assertTrue(w.settings_links[-1].isChecked())
                self.assertGreater(w.settings_page.scroll.verticalScrollBar().value(), 0)
                w.settings_links[0].click()
                self.assertTrue(w.settings_links[0].isChecked())
        self.assertTrue(w.table.isColumnHidden(2))
        action = w.column_button.menu().actions()[0]
        action.trigger()
        self.assertFalse(w.table.isColumnHidden(2))
        self.assertGreaterEqual(w.table.columnWidth(1), 250)
        action.trigger()
        self.assertTrue(w.table.isColumnHidden(2))
        w.log_button.click()
        self.assertTrue(w.logs.isVisible())
        w.log_button.click()
        self.assertFalse(w.logs.isVisible())
        self.assertIn("PaperSail", w.windowTitle())
        self.assertFalse(w.windowIcon().isNull())
        self.assertIn("PaperSail", w.tray.toolTip())
        self.assertFalse(w.tray.icon().isNull())
        w.handle_event("watching", True)
        self.assertEqual(w.switch.text(), "暂停转换")
        with mock.patch.object(w.engine, "command") as command:
            w.switch.click()
            command.assert_called_once_with("pause")
        w.handle_event("watching", False)
        self.assertEqual(w.switch.text(), "开始转换")

    def test_update_detects_same_protocol_old_bridge_then_installed(self):
        w = self.window
        self.service.state.update(protocol=5, bridge_version="2.3.1")
        w.engine.command("bridge-check")
        self.wait(lambda: "2.3.1" in w.updates.plugin.text())
        self.assertIn("更新至 2.5.0", w.updates.plugin.text())
        self.assertIn("建议更新", w.connection.text())
        self.service.state.update(bridge_version="2.5.0")
        w.engine.command("bridge-check")
        self.wait(lambda: "已匹配" in w.updates.plugin.text())
        self.assertNotIn("建议更新", w.connection.text())
        self.assertFalse(self.service.state["attach_requests"])

    def test_updates_do_not_exit_during_jobs(self):
        from zotero_mineru import updates
        w = self.window
        box = w.updates
        box.ready = ("test asset", "test path")
        box.deferred = "idle"
        with mock.patch.object(w, "quit_app") as quit_app:
            for worker, field, value in ((w,"_watching",True), (w.engine,"manual",{"retry"}),
                                         (w.engine,"uploads",{"pdf": object()}), (w.researcher,"running","review"),
                                         (w.translator,"process",object()), (w.summarizer,"readings",{"key": Reading({})})):
                with mock.patch.object(worker, field, value):
                    self.assertTrue(updates.busy(w))
                    box.when_idle()
                    quit_app.assert_not_called()
            with mock.patch.object(updates, "busy", return_value=False):
                box.when_idle()
                quit_app.assert_called_once()
                self.assertEqual(box.pending_install, box.ready)
        box.pending_install = None

    def test_install_with_failed_conversions_and_removed_summaries(self):
        from zotero_mineru import updates
        w = self.window
        box = w.updates
        self.wait(lambda: not updates.busy(w))
        store = w.store
        store.enqueue({"key": "FAILED01", "title": "Failed PDF"}, {})
        store.update("FAILED01", stage="failed", resume_stage="upload", error="parse failed")
        with store.lock:
            store.enqueue_summary("REMOVED1", "Old card")
            store.update_summary("REMOVED1", stage="done", result_key="CARD0001")
            self.assertTrue(store.mark_card_removed("REMOVED1", "CARD0001", time.time() + 1))
        box.ready = ("asset", "target")
        with mock.patch("zotero_mineru.update_ui.QMessageBox") as dialog, \
                mock.patch.object(w, "quit_app") as quit_app:
            prompt = dialog.return_value
            now = object()
            prompt.addButton.side_effect = [now, object(), object()]
            prompt.clickedButton.return_value = now
            box.install()
            self.assertEqual(prompt.addButton.call_args_list[0].args[0], "退出并安装")
            self.assertNotIn("任务结束后", prompt.setText.call_args.args[0])
            box.when_idle()
            quit_app.assert_called_once()
            box.shutdown()
            self.assertEqual(box.pending_install, box.ready)
        box.pending_install = None
        self.assertEqual(store.summaries()["REMOVED1"]["stage"], "removed")
        self.assertEqual(store.job("FAILED01")["error"], "parse failed")
        store.set_selected("FAILED01", True)
        self.assertEqual(store.retry_failed("jobs", ["FAILED01"]), {"FAILED01"})
        self.assertEqual(store.job("FAILED01")["stage"], "upload")

    def test_install_waits_for_live_queue_even_with_history(self):
        from zotero_mineru import updates
        w = self.window
        box = w.updates
        self.wait(lambda: not updates.busy(w))
        store = w.store
        box.ready = ("asset", "target")
        box.deferred = "idle"
        with mock.patch.object(w, "quit_app") as quit_app:
            with store.lock:
                store.enqueue_summary("REVIEW01", "Manual review")
                store.update_summary("REVIEW01", stage="review")
            self.assertFalse(updates.busy(w))
            for enqueue, update in ((store.enqueue_summary, store.update_summary),
                                    (store.enqueue_translation, store.update_translation)):
                with store.lock:
                    enqueue("PENDING1", "Waiting")
                    update("PENDING1", next_try=time.time() + 3600)
                for stage in ("queued", "attach", "export"):
                    update("PENDING1", stage=stage)
                    self.assertTrue(updates.busy(w))
                    box.when_idle()
                    quit_app.assert_not_called()
                update("PENDING1", stage="failed", resume_stage="attach")
            box.when_idle()
            quit_app.assert_called_once()
            self.assertEqual(box.pending_install, box.ready)
        box.pending_install = None

    def test_check_download_and_ask(self):
        from zotero_mineru import updates
        import hashlib
        box = self.window.updates
        body = b"simulated installer"
        major, minor, patch = updates.version(updates.__version__)
        future = f"{major}.{minor}.{patch + 1}"
        asset = updates.Asset(f"PaperSail-{future}-Setup-x64.exe", "https://github.com/", hashlib.sha256(body).hexdigest(),
                              len(body), future)
        release = updates.Release(future, "notes", asset, None, None)
        with mock.patch.object(updates, "check",return_value=release) as check, \
                mock.patch.object(updates,"stream",return_value=[body]), \
                mock.patch.object(box,"offer") as offer:
            box.search.click()
            self.wait(lambda: not box.working)
            check.assert_called_once()
            offer.assert_called_once()
            with mock.patch("zotero_mineru.update_ui.QMessageBox") as dialog:
                box.setup.click()
                self.wait(lambda: not box.working)
                dialog.return_value.exec.assert_called_once()
                self.assertIsNone(box.pending_install)
                self.assertEqual(box.ready[1].read_bytes(),body)

    def test_exit_update_deferred_or_cancelled(self):
        box = self.window.updates
        box.ready = ("asset","target")
        box.deferred = "exit"
        with mock.patch("zotero_mineru.updates.busy", return_value=True):
            box.shutdown()
            self.assertIsNone(box.pending_install)
        with mock.patch("zotero_mineru.updates.busy", return_value=False):
            box.cancel_plan()
            box.shutdown()
            self.assertIsNone(box.pending_install)
            box.deferred = "exit"
            box.shutdown()
            self.assertEqual(box.pending_install, box.ready)
        box.cancel_plan()
        box.pending_install = None

    def test_daily_update_setting_is_saved_and_respected(self):
        box = self.window.updates
        box.auto.setChecked(False)
        self.assertTrue(self.window.save_settings())
        self.assertFalse(Config(self.window.config.home).data["check_updates"])
        with mock.patch.object(box, "run") as run:
            box.start()
            run.assert_not_called()
            self.window.config.data["check_updates"] = True
            box.start()
            box.start()
            self.assertEqual(run.call_count,1)

    def test_summaries_use_checkboxes_not_row_selection(self):
        table = self.window.table
        model = table.model()
        done = model.index(self.row("DONEMD01"), 0)
        self.assertFalse(done.flags() & Qt.ItemFlag.ItemIsUserCheckable, "all outputs are already attached")
        self.assertNotIn("重新总结", done.data(Qt.ItemDataRole.ToolTipRole) or "")
        self.assertEqual(self.window._rows[self.row("DONEMD01")]["translation_status"], "已有双语")
        untranslated = model.index(self.row("NOTRANS1"), 0)
        self.assertTrue(untranslated.flags() & Qt.ItemFlag.ItemIsUserCheckable, "can still be ticked for a bilingual PDF")
        self.assertIn("生成双语 PDF", untranslated.data(Qt.ItemDataRole.ToolTipRole))
        self.assertTrue(model.index(self.row("NOSUMMRY"), 0).flags() & Qt.ItemFlag.ItemIsUserCheckable,
                        "a paper with Markdown but no summary can be ticked for summarising")
        self.assertTrue(all(model.index(n, 0).data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
                            for n in range(model.rowCount()) if model.index(n, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable))
        self.assertEqual(self.window._rows[self.row("LEGACY00")]["status"], "已有 Markdown", "a 1.x result is just Markdown")
        for key in ("LEGACY00", "LEGACY02", "DONEMD01"):
            model.setData(model.index(self.row(key), 0), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
        table.setCurrentIndex(model.index(self.row("LEGACY01"), 0))  # highlight does not change the action
        self.window.llm_key.setText("sk-test-key-123456")
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                mock.patch.object(self.window.summarizer, "command") as command:
            self.window.generate_summaries()
        queued = [c for c in command.call_args_list if c.args[0] == "enqueue"]
        self.assertEqual(queued, [mock.call("enqueue", [("LEGACY00", "Legacy 0"), ("LEGACY02", "Legacy 2")])])
        self.assertEqual(self.service.state["attach_requests"], [])

    def test_paper_being_read_shows_a_progress_bar(self):
        from PySide6.QtGui import QPainter, QPixmap
        from PySide6.QtWidgets import QStyleOptionViewItem
        from zotero_mineru.gui import PROGRESS_ROLE, SUMMARY_COLUMN, translation_percent
        self.assertEqual((translation_percent("翻译中 37%"), translation_percent("翻译中"), translation_percent("排队中")),
                         (37, 2, None))
        self.window.summarizer.close()  # keep the worker from touching the jobs this test sets up
        self.window.summarizer.join(timeout=5)
        self.window.store.enqueue_summary("NOSUMMRY", "Markdown without summary")
        self.window.store.enqueue_summary("LEGACY00", "Legacy 0")
        reads = self.window.summarizer.readings
        reads["NOSUMMRY"] = Reading(self.window.store.summaries()["NOSUMMRY"])
        reads["NOSUMMRY"].steps = (1, 2, time.monotonic())
        self.window.engine.command("publish")
        self.wait(lambda: self.window._rows[self.row("NOSUMMRY")]["summary_status"] == "排队中")
        reading = self.window.paper_model.index(self.row("NOSUMMRY"), SUMMARY_COLUMN)
        waiting = self.window.paper_model.index(self.row("LEGACY00"), SUMMARY_COLUMN)
        self.assertTrue(reading.data().startswith("阅读中 5"), reading.data())
        self.assertGreaterEqual(reading.data(PROGRESS_ROLE), 50)
        self.assertEqual(waiting.data(), "排队中", "queued papers have no reading progress")
        self.assertIsNone(waiting.data(PROGRESS_ROLE))
        pixmap = QPixmap(200, 24)
        painter = QPainter(pixmap)
        option = QStyleOptionViewItem()
        option.rect = pixmap.rect()
        self.window.progress_delegate.paint(painter, option,
                                            self.window.table.model().index(self.row("NOSUMMRY"), SUMMARY_COLUMN))
        painter.end()
        reads["LEGACY00"] = Reading(self.window.store.summaries()["LEGACY00"])
        self.window.refresh_progress()
        self.assertGreaterEqual(reading.data(PROGRESS_ROLE), 50)
        self.assertIsNotNone(waiting.data(PROGRESS_ROLE))
        del reads["NOSUMMRY"]
        self.window.refresh_progress()
        self.assertIsNotNone(waiting.data(PROGRESS_ROLE))
        self.assertEqual(reading.data(), "排队中")
        self.assertIsNone(reading.data(PROGRESS_ROLE))

    def test_stop_summaries_confirms_then_cancels_at_once(self):
        self.window.summarizer.close()  # keep the worker from touching the jobs this test sets up
        self.window.summarizer.join(timeout=5)
        with mock.patch.object(QMessageBox, "information") as info:
            self.window.stop_summaries()
        self.assertIn("没有排队", info.call_args[0][2])
        store = self.window.store
        store.enqueue_summary("NOSUMMRY", "Markdown without summary")
        store.enqueue_summary("LEGACY00", "Legacy 0")
        self.window.summarizer.readings["NOSUMMRY"] = Reading(store.summaries()["NOSUMMRY"])
        with mock.patch.object(self.window, "_ask_stop", return_value="") as ask:
            self.window.stop_summaries()
        ask.assert_called_once_with("Markdown without summary", 1)
        self.assertEqual(len(store.summaries()), 2, "不停止 changes nothing")
        with mock.patch.object(self.window, "_ask_stop", return_value="queue"):
            self.window.stop_summaries()
        self.assertEqual(list(store.summaries()), ["NOSUMMRY"], "the paper being read keeps going")
        self.assertIn("写完后结束", self.window.statusBar().currentMessage())
        with mock.patch.object(self.window, "_ask_stop", return_value="all"):
            self.window.stop_summaries()
        self.assertEqual(store.summaries(), {})
        self.assertIn("已停止", self.window.statusBar().currentMessage())
        self.assertIn("不再继续调用大模型", self.window.logs.toPlainText())
        with mock.patch.object(QMessageBox, "exec", return_value=0):
            self.assertEqual(self.window._ask_stop("A paper", 3), "", "closing the dialog stops nothing")

    def test_bilingual_pdf_uses_ticked_papers_after_confirming(self):
        table = self.window.table
        for key in ("NOTRANS1", "DONEMD01"):  # DONEMD01 already has one: it cannot be ticked, so it is never sent
            table.model().setData(table.model().index(self.row(key), 0), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
        table.setCurrentIndex(table.model().index(self.row("NOSUMMRY"), 0))  # the highlighted row must not matter
        self.window.llm_key.setText("sk-test-key-123456")
        self.wait(lambda: self.window.engine.bridge_info.get("protocol"))
        with mock.patch("zotero_mineru.gui.engine_command", return_value=["engine.exe"]), \
                mock.patch.object(self.window.translator, "command") as command, \
                mock.patch.object(self.window, "offer_plugin_update") as offer, \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as question:
            self.window.generate_translations()
        self.assertEqual(offer.call_args[0][2], "2.3", "the fake Zotero has an older plugin: offer the update first")
        self.assertIn("1 篇论文", question.call_args[0][2])
        self.assertIn("左边译文、右边原文", question.call_args[0][2])
        queued = [c for c in command.call_args_list if c.args[0] == "enqueue"]
        self.assertEqual(queued, [mock.call("enqueue", [("NOTRANS1", "Markdown and summary, not translated")],
                                            sources={"NOTRANS1": "PDFNOTR1"})])
        with mock.patch("zotero_mineru.gui.engine_command", return_value=None), \
                mock.patch.object(QMessageBox, "warning") as warning:
            self.window.generate_translations()
        self.assertIn("BabelDocWorker", warning.call_args[0][2])

    def test_preview_uses_specific_pdf_and_has_no_attachment_prompt(self):
        w = self.window
        w.llm_key.setText("sk-test-key-123456")
        w.translate_tables.setChecked(True)
        paper = next(r for r in w._rows if r["key"] == "NOTRANS1")
        with mock.patch("zotero_mineru.gui.engine_command", return_value=["engine.exe"]), \
                mock.patch("zotero_mineru.gui.page_count",return_value=5), \
                mock.patch("zotero_mineru.gui.QInputDialog.getText",return_value=("2,4",True)), \
                mock.patch.object(w.translator,"command") as command, \
                mock.patch.object(w,"offer_plugin_update") as offer, \
                mock.patch.object(QMessageBox,"question",return_value=QMessageBox.StandardButton.Yes) as ask, \
                mock.patch.object(QMessageBox,"warning") as warning:
            w.generate_translations(preview=paper)
        warning.assert_not_called()
        offer.assert_not_called()
        self.assertIn("约 2 页", ask.call_args.args[2])
        command.assert_any_call("pages", [("NOTRANS1",paper["title"],"PDFNOTR1","2,4")])
        self.assertTrue(w.config.data["translate_tables"])

    def test_header_toggles_all_checkable_rows(self):
        old = lambda r: r["key"].startswith("LEGACY")  # noqa: E731
        self.window.header_clicked(0)
        self.assertTrue(all(r["selected"] for r in self.window._rows if old(r)))
        self.wait(lambda: all(self.window.store.selected(f"LEGACY0{n}") for n in range(3)))
        self.window.header_clicked(0)
        self.wait(lambda: not any(self.window.store.selected(f"LEGACY0{n}") for n in range(3))
                  and not any(r["selected"] for r in self.window._rows if old(r)))
        for _ in range(20):  # let the rescan triggered by the last click reach the window
            APP.processEvents()
            time.sleep(0.05)
        self.window.llm_key.setText("sk-test-key-123456")
        with mock.patch.object(self.window, "_confirm_review") as review:
            self.window.generate_summaries()
            self.wait(lambda: review.called)
        self.assertEqual(review.call_args.args[0], "summary")
        self.assertEqual(len(review.call_args.args[3]), 4)
        self.assertEqual(self.service.state["attach_requests"], [])


class ConversionPromptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "service").mkdir()
        self.service = Harness(self.root / "service")
        self.addCleanup(self.service.close)
        self.config = Config(self.root / "app")
        self.config.data["check_updates"] = False
        self.config.token = "test-token"
        self.config.data.update({"collections": ["COLLECT1"], "zotero_port": self.service.server.server_port,
                                 "output_root": str(self.root / "output")})
        self.config.save()
        self.service.state["bridge_token"] = self.config.pairing["token"]
        self.service.paper("NEWPAPER", "Unconverted paper")
        self.service.pdf("NEWPDF01", "NEWPAPER", "n.pdf")
        self.service.paper("DONEPAPR", "Converted paper")
        self.service.pdf("DONEPDF1", "DONEPAPR", "d.pdf")
        self.service.markdown("DONEMD01", "DONEPAPR", self.root / "MD_done.md")

    def open_window(self, choose):
        """Open the window with the prompt answered by `choose(box, buttons)`; returns the shown texts."""
        shown = []

        port = self.service.server.server_port

        def exec_(box):
            # Keep MinerU traffic on the local fake service.
            engine = box.parent().engine
            engine.mineru_factory = lambda token: MinerUClient(token, f"http://127.0.0.1:{port}", allow_local=True)
            engine.mineru = engine.mineru_factory("test-token")
            shown.append(box.text() + "\n" + box.informativeText())
            buttons = {b.text(): b for b in box.buttons()}
            box._clicked = choose(buttons)

        with mock.patch.object(QMessageBox, "exec", exec_), \
                mock.patch.object(QMessageBox, "clickedButton", lambda box: getattr(box, "_clicked", None)):
            with mock.patch.object(Window, "offer_engine_download"):
                window = Window(self.config, smoke=False)
            window.tray.hide()
            self.addCleanup(lambda: (window.quit_app(), window.engine.join(5), window.summarizer.join(5), window.store.close()))
            end = time.monotonic() + 15
            while time.monotonic() < end and (not shown or window._prompt_pending):
                APP.processEvents()
                time.sleep(0.05)
            for _ in range(20):
                APP.processEvents()
                time.sleep(0.05)
        return window, shown

    def test_returning_offers_conversion_and_confirm_starts_switch(self):
        window, shown = self.open_window(lambda buttons: buttons["确认开启转换（推荐）"])
        self.assertEqual(len(shown), 1)
        self.assertIn("1 篇论文的 PDF 还没有转换", shown[0])
        self.assertIn("Unconverted paper", shown[0])
        self.assertNotIn("Converted paper\n", shown[0])
        end = time.monotonic() + 20
        while time.monotonic() < end and not self.service.state["attach_requests"]:
            APP.processEvents()
            time.sleep(0.05)
        self.assertEqual(len(self.service.state["batches"]), 1)
        while time.monotonic() < end and window._watching:
            APP.processEvents()
            time.sleep(0.05)
        self.assertFalse(window._watching, "switch closes itself after the batch")
        self.assertIn("自动关闭", window.statusBar().currentMessage())

    def test_not_now_converts_nothing_until_next_visit(self):
        window, shown = self.open_window(lambda buttons: buttons["暂不转换"])
        self.assertEqual(len(shown), 1)
        self.assertEqual(self.service.state["batches"], {})
        self.assertFalse(window._watching)
        self.assertFalse(window.store.selected("NEWPAPER"))
        window.engine.command("scan")  # a routine re-scan does not ask again
        for _ in range(40):
            APP.processEvents()
            time.sleep(0.05)
        self.assertEqual(len(shown), 1)


class PaperTreeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "service").mkdir()
        self.service = Harness(self.root / "service")
        self.addCleanup(self.service.close)
        config = Config(self.root / "app")
        config.token = "test-token"
        config.data.update({"collections": ["COLLECT1"], "zotero_port": self.service.server.server_port,
                            "output_root": str(self.root / "output")})
        config.save()
        self.service.state["bridge_token"] = config.pairing["token"]
        self.service.paper("PARENT01", "Paper with a summary")
        self.service.pdf("PDFKEY01", "PARENT01", "a.pdf")
        md = self.root / "MD_Liu 等_Paper.md"
        md.write_text("# Paper", encoding="utf-8")
        self.service.markdown("MDKEY001", "PARENT01", md)
        self.service.markdown("SUMKEY01", "PARENT01", self.root / "SUM_Liu 等_Paper.md")
        self.service.state["items"]["NOTEKEY1"] = item("NOTEKEY1", "note", parentItem="PARENT01",
                                                       note="<div><h1>AI 论文总结：Paper</h1></div>")
        self.window = Window(config, smoke=True)
        self.addCleanup(self.stop_window)
        self.wait(lambda: self.window.paper_model.rowCount() == 1)

    def stop_window(self):
        self.window.quit_app()
        for worker in (self.window.engine, self.window.summarizer, self.window.researcher, self.window.translator):
            worker.join(5)
            self.assertFalse(worker.is_alive())
        self.window.store.close()

    def wait(self, predicate, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            APP.processEvents()
            if predicate():
                return
            time.sleep(0.05)
        self.fail("timed out")

    def test_unrelated_note_with_similar_title_is_not_trashed(self):
        model = self.window.paper_model
        top = model.index(0, 0)
        self.window.table.expand(top)
        self.window.table.setCurrentIndex(model.index(2, 0, top))

        def answer(box):
            self.assertIsNone(box.checkBox())
            box._clicked = next(b for b in box.buttons() if b.text() == "移入回收站")

        with mock.patch.object(QMessageBox, "exec", answer), \
                mock.patch.object(QMessageBox, "clickedButton", lambda box: box._clicked), \
                mock.patch.object(self.window.engine, "command") as command:
            self.window.delete_selected()
            self.assertEqual([c["key"] for c in command.call_args.args[1][1]], ["SUMKEY01"])

    def test_switch_resume_only_and_failure_only(self):
        row = dict(self.window._rows[0], selected=True, markdowns=[], conversion_stage="parsing")
        window = self.window
        with mock.patch.object(window, "checked_rows", return_value=[row]), \
                mock.patch.object(window, "save_settings", return_value=True), \
                mock.patch.object(window.engine, "command") as command, \
                mock.patch.object(QMessageBox, "information") as info, \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            with mock.patch.object(window, "smoke", False):
                window.toggle_switch()
                command.assert_called_once_with("start", ["PARENT01"])
                row["conversion_stage"] = "failed"
                command.reset_mock()
                window.toggle_switch()
                command.assert_not_called()
                info.assert_called_once()

    def test_expand_shows_files_and_delete_syncs_to_zotero(self):
        self.window.store.enqueue_summary("PARENT01", "Paper")
        self.window.store.update_summary("PARENT01", stage="done", result_key="SUMKEY01", note_key="NOTEKEY1")
        model = self.window.paper_model
        top = model.index(0, 0)
        self.assertEqual(model.rowCount(top), 4)
        labels = [model.index(n, 2, top).data() for n in range(model.rowCount(top))]
        self.assertEqual(labels, ["PDF 原文", "Markdown 全文", "AI 总结卡片", "笔记"])
        self.window.table.expand(top)
        self.window.table.setCurrentIndex(model.index(2, 0, top))  # the SUM_ card

        def answer(box):
            self.assertIsNotNone(box.checkBox(), "offers to delete the AI note too")
            box._clicked = next(b for b in box.buttons() if b.text() == "移入回收站")

        with mock.patch.object(QMessageBox, "exec", answer), \
                mock.patch.object(QMessageBox, "clickedButton", lambda box: getattr(box, "_clicked", None)), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as question:
            self.window.delete_selected()
            self.wait(lambda: self.service.state["items"]["NOTEKEY1"]["data"].get("deleted"))
            self.wait(lambda: question.called)
            self.wait(lambda: "PARENT01" in self.window.store.summaries())
        self.assertTrue(self.service.state["items"]["SUMKEY01"]["data"]["deleted"])
        self.assertFalse(self.service.state["items"]["MDKEY001"]["data"].get("deleted"))
        self.assertIn("重新生成 AI 总结", question.call_args[0][1])
        self.assertEqual(self.window.store.summaries()["PARENT01"]["stage"], "queued", "re-summary queued")
        self.wait(lambda: model.rowCount(model.index(0, 0)) == 2)
        self.assertTrue(self.window.table.isExpanded(model.index(0, 0)), "expansion kept across refreshes")

    def test_delete_needs_a_child_selected(self):
        self.window.table.setCurrentIndex(self.window.paper_model.index(0, 0))
        with mock.patch.object(QMessageBox, "information") as info:
            self.window.delete_selected()
        self.assertIn("展开", info.call_args[0][2])
        self.assertEqual(self.service.state["attach_requests"], [])


class IconTests(unittest.TestCase):
    def test_brand_ico_frames(self):
        import struct
        from PySide6.QtGui import QImage
        from zotero_mineru.design import write_brand
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_brand(root)
            data = (root / "app.ico").read_bytes()
            self.assertEqual(struct.unpack_from("<HHH", data), (0, 1, 10))
            for i, size in enumerate((16, 20, 24, 32, 40, 48, 64, 96, 128, 256)):
                length, start = struct.unpack_from("<II", data, 6 + 16*i + 8)
                image = QImage.fromData(data[start:start + length])
                self.assertEqual(image.size().toTuple(), (size, size))
                self.assertTrue(image.hasAlphaChannel())
            self.assertTrue((root / "PaperSail.svg").is_file())
            self.assertEqual(QImage(str(root / "PaperSail.png")).width(), 512)


if __name__ == "__main__":
    unittest.main()


class ResearchTabTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "service").mkdir()
        self.service = Harness(self.root / "service")
        self.addCleanup(self.service.close)
        config = Config(self.root / "app")
        config.token = "test-token"
        config.llm_keys["deepseek"] = "sk-test"
        config.data.update({"collections": ["COLLECT1"], "zotero_port": self.service.server.server_port,
                            "output_root": str(self.root / "output")})
        config.save()
        self.service.state["bridge_token"] = config.pairing["token"]
        self.window = Window(config, smoke=True)
        self.addCleanup(self.close_window)
        self.sent = []
        self.window.researcher.command = lambda action, data=None: action != "configure" and self.sent.append(action)
        end = time.monotonic() + 15
        while time.monotonic() < end and not self.window.research_tree.topLevelItemCount():
            APP.processEvents()
            time.sleep(0.05)

    def close_window(self):
        self.window.quit_app()
        self.window.researcher.join(timeout=5)
        self.window.engine.join(timeout=5)
        self.window.store.close()

    def test_switch_needs_a_collection_then_confirms_estimate_and_starts(self):
        w = self.window
        self.assertEqual(w.tabs.tabText(1), "研究综述与追踪")
        self.assertFalse(w.config.data["research_enabled"], "off by default")
        with mock.patch.object(QMessageBox, "information") as info:
            w.toggle_research()
        info.assert_called_once()
        self.assertEqual(self.sent, [], "no collection chosen: nothing starts")
        w.research_tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
        self.assertEqual(w.research_roots(), ["COLLECT1"])
        w.toggle_research()
        self.assertEqual(self.sent, ["estimate"], "the cost estimate comes first")
        w.after_estimate({"collections": [{"key": "COLLECT1", "name": "测试分类", "papers": 2, "children": 0,
                                           "input": 12000, "calls": 2}], "input": 12000, "calls": 2, "scope": 1, "model": "m"})
        self.assertTrue(w.config.data["research_enabled"])
        self.assertEqual(self.sent, ["estimate", "both"], "confirmed: review then tracking run at once")
        self.assertEqual(w.research_switch.text(), "关闭定期任务")
        self.assertEqual(Config(self.root / "app").data["research_roots"], ["COLLECT1"], "the choice is saved")
        w.toggle_research()
        self.assertFalse(w.config.data["research_enabled"])
        self.assertEqual(w.research_switch.text(), "开启定期任务")

    def test_status_rows_follow_the_collection_tree(self):
        w = self.window
        w.config.data["research_roots"] = ["COLLECT1"]
        w.handle_event("research", {"rows": [{"key": "COLLECT1", "name": "测试分类", "path": "测试分类", "status": "done",
                                              "error": "", "generated": time.time(), "files": {}, "papers_total": 2,
                                              "coverage": {"card": 1, "abstract": 1, "meta": 0}, "tracked": "2026-10-28",
                                              "new_papers": 3, "tracking_error": ""}],
                                     "running": "", "progress": "", "review_last": time.time(), "track_last": 0})
        row = w.research_table.topLevelItem(0)
        self.assertEqual((row.text(0), row.text(2), row.text(3), row.text(5)), ("测试分类", "1 / 1 / 0", "已生成", "3 篇（10-28）"))
        self.assertIn("上次综述", w.research_state.text())
