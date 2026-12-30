"""The main window owns cancellation. Merely inspecting the store must not clear it."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from zotero_mineru.config import Config
from zotero_mineru.store import Store


class StartupQueueTests(unittest.TestCase):
    def test_only_previous_model_queue_is_cancelled_before_workers_start(self):
        from test_gui import APP, Window
        from zotero_mineru import gui
        with TemporaryDirectory() as temp:
            cfg = Config(Path(temp))
            path = cfg.home / "jobs-v2.sqlite3"
            store = Store(path)
            try:
                with store.db:
                    store.db.execute("INSERT INTO jobs (key,stage,created,updated) VALUES ('CONVERT1','queued',1,1)")
                for key, stage in (("WAIT0001", "queued"), ("READY001", "attach"),
                                   ("DONE0001", "done"), ("FAIL0001", "failed")):
                    store.enqueue_summary(key, key)
                    store.update_summary(key, stage=stage)
                    store.enqueue_translation(key, key)
                    store.update_translation(key, stage=stage)
                store.enqueue_summary("PRIOR001", "old summary")
                store.update_summary("PRIOR001", stage="done", result_key="KEEP0001")
                self.assertTrue(store.enqueue_summary("PRIOR001", "refresh", again=True,
                                                      meta={"refresh": {"key": "KEEP0001"}}))
                store.update_translation("WAIT0001", next_try=4102444800)
            finally:
                store.close()
            store = Store(path)
            try:
                self.assertEqual(store.translations()["WAIT0001"]["stage"], "queued")
                self.assertEqual(len(store.queued_summaries()), 2)
            finally:
                store.close()

            started = []
            def inspect_start(worker):
                if hasattr(worker, "store"):
                    self.assertFalse(worker.store.queued_summaries())
                    self.assertNotIn("WAIT0001", worker.store.translations())
                started.append(type(worker).__name__)

            with mock.patch.object(gui.Engine, "start", inspect_start), \
                    mock.patch.object(gui.Summarizer, "start", inspect_start), \
                    mock.patch.object(gui.Translator, "start", inspect_start), \
                    mock.patch.object(gui.Researcher, "start", inspect_start):
                window = Window(cfg, smoke=True)
                try:
                    self.assertEqual(len(started), 4)
                    self.assertIn("总结 2 篇、翻译 1 篇", window.logs.toPlainText())
                    store = window.store
                    self.assertEqual(store.summaries()["PRIOR001"]["result_key"], "KEEP0001")
                    self.assertEqual(store.job("CONVERT1")["stage"], "queued")
                    for records in (store.summaries(), store.translations()):
                        self.assertEqual(records["READY001"]["stage"], "attach")
                        self.assertEqual(records["DONE0001"]["stage"], "done")
                        self.assertEqual(records["FAIL0001"]["stage"], "failed")
                    self.assertTrue(store.enqueue_summary("WAIT0001", "new"))
                    self.assertTrue(store.enqueue_translation("WAIT0001", "new"))
                    window.hide()
                    window.show()
                    APP.processEvents()
                    self.assertIn("WAIT0001", store.queued_summaries())
                    self.assertEqual(store.translations()["WAIT0001"]["stage"], "queued")
                finally:
                    window.close()
                    window.store.close()
                    window.deleteLater()
