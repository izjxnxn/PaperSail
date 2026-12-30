"""Offline budget-window tests. No machine clock changes or real API keys."""
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest import mock

from zotero_mineru import offpeak
from zotero_mineru.config import Config
from zotero_mineru.llm import LLMClient
from zotero_mineru.clients import ServiceError


def bj(text):
    return datetime.fromisoformat(text).replace(tzinfo=offpeak.BEIJING)


class PriceTests(unittest.TestCase):
    def test_weekday_boundaries_and_machine_timezone(self):
        for text, peak, change in (
                ("08:59:59", 0, "09:00"), ("09:00", 1, "12:00"),
                ("11:59:59", 1, "12:00"), ("12:00", 0, "14:00"),
                ("13:59:59", 0, "14:00"), ("14:00", 1, "18:00"),
                ("17:59:59", 1, "18:00"), ("18:00", 0, "09:00")):
            value = bj("2027-01-04 " + text)
            expected = bj(("2027-01-05 " if text == "18:00" else "2027-01-04 ") + change)
            for instant in (value, value.astimezone(timezone.utc)):
                self.assertEqual(offpeak.boundary(instant), (bool(peak), expected))

    def test_weekend_and_statutory_holidays(self):
        for day in ("2026-06-19", "2026-12-26", "2027-01-01", "2027-02-05", "2027-02-08",
                    "2027-04-05", "2027-06-09", "2027-09-15", "2027-10-01", "2027-10-09"):
            self.assertFalse(offpeak.boundary(bj(day+" 10:30"))[0])
        self.assertEqual(offpeak.boundary(bj("2026-12-31 18:00")), (False, bj("2027-01-04 09:00")))
        self.assertTrue(offpeak.boundary(bj("2027-02-09 10:00"))[0])

    def test_independent_providers(self):
        settings = dict(llm_provider="kimi_code", translate_provider="deepseek")
        self.assertFalse(offpeak.applies(settings, "summary"))
        self.assertTrue(offpeak.applies(settings, "translate"))
        settings.update(llm_provider="deepseek", translate_provider="moonshot")
        self.assertTrue(offpeak.applies(settings, "summary"))
        self.assertFalse(offpeak.applies(settings, "translate"))
        settings.update(translate_provider="", summary_agent="codex")
        self.assertTrue(offpeak.applies(settings, "translate"))
        self.assertFalse(offpeak.applies(settings, "summary"))
        self.assertTrue(offpeak.deepseek("custom", "https://api.deepseek.com/v1"))
        self.assertFalse(offpeak.deepseek("custom", "https://api.deepseek.com.example.org"))

    def test_request_wait_and_cancel(self):
        client = LLMClient("deepseek", "mock", "deepseek-flash")
        client.low_price_only = lambda: True
        clock = [bj("2027-01-04 08:59")]
        emitted = []
        def sent(*a, **kw):
            emitted.append(clock[0].hour)
        def noon(_):
            self.assertEqual(emitted, [8])
            clock[0] = bj("2027-01-04 12:00")
        with mock.patch.object(offpeak,"now",lambda: clock[0]), mock.patch.object(client.session,"post",sent), \
             mock.patch.object(client,"_decode",return_value={}), mock.patch.object(offpeak.time,"sleep",noon):
            client._post("/chat/completions", {})
            clock[0] = bj("2027-01-04 09:00")
            client._post("/chat/completions", {})
            clock[0] = bj("2027-01-04 14:00")
            client.cancelled = lambda: True
            with self.assertRaises(ServiceError):
                client._post("/chat/completions", {})
            self.assertEqual(emitted, [8, 12])

    def test_gui_sync_timezone_and_persistence(self):
        from test_gui import CheckboxTests
        case = CheckboxTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        w = case.window
        self.assertFalse(w.price_quick.isChecked())
        with mock.patch.object(offpeak,"now",return_value=bj("2027-01-04 09:35")):
            w.price_summary.click()
            self.assertTrue(all(b.isChecked() for b in w.price_switches))
            self.assertTrue(Config(w.config.home).data["deepseek_offpeak"])
            self.assertIn("01-03 17:35",w.price_translation_info.text())
            self.assertIn("01-03 20:00",w.price_translation_info.text())
            self.assertIn("恢复",w.price_status.text())
            self.assertTrue(w.translator.low_price_only and w.summarizer.low_price_only)
            self.assertFalse(w.summary_auto.isChecked())
        with mock.patch.object(offpeak,"now",return_value=bj("2027-07-06 09:35")):
            w.refresh_progress()
            self.assertIn("07-05 18:35",w.price_summary_info.text())
            with mock.patch.object(w.config,"save",side_effect=OSError("test")):
                w.price_quick.click()
            self.assertTrue(all(b.isChecked() for b in w.price_switches))
            w.price_translation.click()
            self.assertFalse(w.translator.low_price_only or w.summarizer.low_price_only)
            self.assertFalse(Config(w.config.home).data["deepseek_offpeak"])

    def test_summary_wait_and_resume(self):
        from test_paper_summary import WorkerTests
        case = WorkerTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        s = case.worker
        s.low_price_only = True
        s.handle("enqueue",[("PARENT01","Glass")])
        with mock.patch.object(offpeak,"now",return_value=bj("2027-01-04 14:00")):
            self.assertFalse(s.process_one())
            self.assertFalse(case.client.prompts)
            self.assertEqual(case.h.store.summaries()["PARENT01"]["stage"],"queued")
        with mock.patch.object(offpeak,"now",return_value=bj("2027-01-04 18:00")):
            self.assertTrue(s.process_one())
        with mock.patch.object(offpeak,"now",return_value=bj("2027-01-05 09:00")):
            for _ in range(4):
                s.process_one()
            self.assertEqual(case.h.store.summaries()["PARENT01"]["stage"],"done")
            self.assertEqual(len(case.client.prompts),1)

    def test_translation_wait_resume_and_local_publication(self):
        from test_translation import TranslatorFlowTests
        case = TranslatorFlowTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        t = case.translator(deepseek_offpeak=True)
        t.handle("enqueue",[("PAPER001","Glass","")])
        original = t._run_engine
        def run(*args):
            import json
            self.assertEqual(t.active_key, "PAPER001")
            job = json.loads((args[2]/"job.json").read_bytes())
            self.assertNotIn("low_price_flag", job)
            with mock.patch.object(offpeak, "now", return_value=bj("2027-01-04 14:00")):
                return original(*args)
        with mock.patch.object(offpeak,"now",return_value=bj("2027-01-04 09:00")):
            t.process_one()
            self.assertEqual(case.job()["stage"],"queued")
            self.assertFalse(case.job()["attempts"])
        with mock.patch.object(offpeak,"now",return_value=bj("2027-01-04 12:00")), mock.patch.object(t,"_run_engine",run):
            t.process_one()
            self.assertEqual(case.job()["stage"],"attach",case.job()["error"])
            self.assertFalse(t.active_key)
        with mock.patch.object(offpeak,"now",return_value=bj("2027-01-04 14:00")):
            t.process_one()
            self.assertEqual(case.job()["stage"],"done")
            self.assertEqual(len(case.h.state["attach_requests"]),1)

    def test_admitted_summary_finishes_all_parts_at_peak(self):
        from test_paper_summary import WorkerTests, answer
        case = WorkerTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        s = case.worker
        s.low_price_only = True
        s.settings.update(summary_budget=4000, summary_part_tokens=4000)
        (case.root/"MD_example.md").write_text(
            "".join(f"P{i:04} Measured deflection of a glass beam under the specified load.\n\n"
                    for i in range(525)), encoding="utf8")
        clock = [bj("2027-01-04 08:59")]
        hours = []
        def post(url, json, **kwargs):
            hours.append(clock[0].hour)
            clock[0] = bj("2027-01-04 09:00")
            prompt = json["messages"][-1]["content"]
            reply = answer() if "论文材料" in prompt else "notes"
            return dict(choices=[dict(message=dict(content=reply), finish_reason="stop")],
                        usage=dict(prompt_tokens=10, completion_tokens=5))
        def factory(*args, **kwargs):
            client = LLMClient(*args, **kwargs)
            client._decode = lambda data: data
            client.session.post = post
            return client
        s.llm_factory = factory
        with mock.patch.object(offpeak,"now",lambda:clock[0]), \
                mock.patch.object(offpeak, "wait_for_window", side_effect=AssertionError("paper was interrupted")):
            case.h.paper("PARENT02", "Next")
            case.h.markdown("MARK0002", "PARENT02", case.root/"MD_example.md")
            s.handle("enqueue",[("PARENT01","Glass"), ("PARENT02","Next")])
            for _ in range(6):
                s.process_one()
            self.assertEqual(hours,[8,9,9,9])
            jobs = case.h.store.summaries()
            self.assertEqual(jobs["PARENT01"]["stage"],"done")
            self.assertEqual(jobs["PARENT02"]["stage"],"queued")

    def test_studio_waits_only_before_first_row(self):
        from types import SimpleNamespace
        from threading import Event
        from zotero_mineru.config import DEFAULTS
        from zotero_mineru.studio_translate import client_for
        config = SimpleNamespace(data=dict(DEFAULTS, llm_provider="deepseek", deepseek_offpeak=True),
                                 llm_keys={"deepseek":"mock"})
        with mock.patch.object(offpeak, "wait_for_window", return_value=True) as admission:
            client = client_for(config, Event())
            self.addCleanup(client.session.close)
            self.assertIsNone(client.low_price_only)
            admission.assert_called_once()
        with mock.patch.object(offpeak, "now", return_value=bj("2027-01-04 10:00")):
            cancel = Event()
            cancel.set()
            with self.assertRaises(InterruptedError):
                client_for(config, cancel)
