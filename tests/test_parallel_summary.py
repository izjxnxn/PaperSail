"""Exercise the real scheduler, Markdown, API body, task database and mock Zotero together."""
import base64
from collections import defaultdict
import json
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest import mock

from test_core import Harness
from test_summary import png_bytes
from test_detailed_summary import ANSWER, phased_answer
import copy
from zotero_mineru.clients import ServiceError
from zotero_mineru.config import Config, DEFAULTS, summary_limit
from zotero_mineru.llm import LLMClient
from zotero_mineru.summarizer import INDEX_JSONL, Summarizer, request_meta
from zotero_mineru.summary import extract_figures


class ParallelSummaries(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.h = Harness(self.root)
        self.addCleanup(self.h.close)
        self.store = self.h.store
        settings = {**DEFAULTS, **self.h.settings, "llm_models": {"deepseek": "deepseek-flash"},
                    "summary_auto": True, "summary_ready": True, "summary_depth": "deep",
                    "summary_workflow": "detailed", "summary_note": True}
        self.calls = defaultdict(list)
        self.clients = []
        self.photos = {}
        self.release = threading.Event()
        self.errors = {}
        self.events = []
        outer = self

        class OfflineAPI(LLMClient):
            def _post(self, path, body):
                content = body["messages"][1]["content"]
                text = content[0]["text"] if isinstance(content, list) else content
                keys = set(re.findall(r"DOC\d{5}", text))
                if len(keys) != 1:
                    raise AssertionError(f"mixed papers {keys}")
                key = keys.pop()
                outer.calls[key].append(body)
                if not outer.release.wait(60):
                    raise AssertionError("test barrier timed out")
                if outer.errors.get(key):
                    raise outer.errors[key].pop()
                if "论文材料" in text:
                    from test_paper_summary import answer
                    reply = answer().replace("60 MPa", f"60 MPa ({key})")
                    return {"choices": [{"message": {"content": reply}, "finish_reason": "stop"}]}
                stage = "checked"
                record = copy.deepcopy(ANSWER)
                record["one_line"] = f"{stage}-{key}采用相场法"
                record["studies"][0]["evidence"][0]["quote"] = f"Measured displacement of {key}"
                if isinstance(content, list):
                    record["visual_checks"] = [{"image":1, "observation":f"Sample {key}", "readable":True}]
                response = phased_answer(record, text, [{"label":"[I1]"}])
                reply = json.dumps(response, ensure_ascii=False)
                return {"choices": [{"message": {"content": reply}, "finish_reason": "stop"}]}

        def client(*args, **kwargs):
            api = OfflineAPI(*args, **kwargs)
            self.clients.append(api)
            return api

        self.worker = Summarizer(self.store, settings, {"deepseek": "offline"}, self.h.state["bridge_token"],
                                 self.root / "work", lambda k, d: self.events.append((k, d)), llm_factory=client)
        self.addCleanup(self.stop)

    def stop(self):
        self.worker.close()
        self.release.set()
        if self.worker.ident:
            self.worker.join(10)
            self.assertFalse(self.worker.is_alive())

    def wait(self, check, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if check():
                return
            time.sleep(.01)
        self.fail_test()

    def fail_test(self):
        raise AssertionError((len(self.worker.progress()), len(self.calls), self.events[-8:]))

    def seed(self, n, pictures=False):
        keys = [f"DOC{i:05d}" for i in range(n)]
        for i, key in enumerate(keys):
            self.h.paper(key, key)
            path = self.root / f"MD_Test_{key}.md"
            md = f"# {key}\n" + f"Measured displacement of {key} at load step {i}. " * 32
            if pictures:
                data = base64.b64encode(png_bytes(250 + i, 150)).decode()
                md += f"\n![](data:image/png;base64,{data})\n"
                self.photos[key] = extract_figures(md)[1][0]["data"]
            path.write_text(md, encoding="utf-8")
            self.h.markdown(f"TXT{i:05d}", key, path)
            self.store.enqueue_summary(key, key, meta=request_meta(self.worker.settings, auto=bool(i % 2)))
        return keys

    def test_defaults_bounds_and_saved_preferences(self):
        self.assertEqual([summary_limit(x) for x in (0, 1, 20, 199, 200, 201, None, True)], [1, 1, 20, 199, 200, 200, 20, 20])
        cfg = Config(self.root / "old")
        cfg.path.write_text('{"settings_version":3,"summary_max_words":5000}', encoding="utf-8")
        saved = Config(cfg.home).data
        self.assertEqual((saved["summary_concurrency"], saved["summary_vision"], saved["summary_max_words"]), (20, True, 5000))
        cfg.path.write_text('{"summary_concurrency":350,"summary_vision":false}', encoding="utf-8")
        saved = Config(cfg.home).data
        self.assertEqual((saved["summary_concurrency"], saved["summary_vision"]), (200, False))

    def test_images_are_local_and_only_read_up_to_limit(self):
        folder = self.root / "images"
        folder.mkdir()
        (folder / "plot.png").write_bytes(png_bytes(320, 150))
        with mock.patch.object(Path, "resolve", side_effect=AssertionError("unexpected filesystem access")):
            for target in ("//example.invalid/share/a.png", "C:/other/a.png", "../a.png", "https://example.invalid/a.png"):
                self.assertFalse(extract_figures(f"![]({target})", base_dir=self.root)[1])
        text = "![](images/plot.png) ![](images/plot.png) ![](other.png)"
        with mock.patch.object(Path, "read_bytes", autospec=True, side_effect=Path.read_bytes) as read:
            _, figures = extract_figures(text, limit=1, base_dir=self.root)
        self.assertEqual(len(figures), 1)
        read.assert_called_once_with((folder / "plot.png").resolve())

    def test_concurrent_bilingual_papers_have_separate_pairs(self):
        self.worker.settings.update(summary_workflow="bilingual", summary_depth="bilingual", summary_note=False)
        keys = self.seed(5, pictures=True)
        self.worker.start()
        self.wait(lambda: len(self.calls) == len(keys))
        self.release.set()
        self.wait(lambda: all(j["stage"] == "done" for j in self.store.summaries().values()))
        for key, job in self.store.summaries().items():
            self.assertEqual(len(self.calls[key]), 1)
            content = self.calls[key][0]["messages"][1]["content"]
            self.assertIn("data:image/jpeg;base64," + self.photos[key],
                          [entry["image_url"]["url"] for entry in content if entry["type"] == "image_url"])
            for name in ("summary_path", "english_path"):
                body = Path(job["meta"][name]).read_text("utf-8")
                self.assertEqual(set(re.findall(r"DOC\d{5}", body)), {key})
        self.wait(lambda: sum(event == "summary_attached" for event, _ in self.events) == len(keys))
        self.assertEqual(len(list(self.root.rglob("SUM_*.md"))), 2 * len(keys))
        self.assertFalse(self.h.state["notes"])
        self.assertFalse((self.root / "output" / INDEX_JSONL).exists())

    def test_twenty_deep_reads_have_distinct_figures_drafts_and_attachments(self):
        keys = self.seed(21, pictures=True)
        self.assertEqual(len(set(self.photos.values())), 21)
        self.worker.start()
        self.wait(lambda: len(self.calls) == 20)
        self.assertEqual(len(self.worker.progress()), 20)
        self.assertEqual(len(self.clients), 20)
        self.assertEqual(len(self.store.queued_summaries()), 21)
        self.release.set()
        self.wait(lambda: all(j["stage"] == "done" for j in self.store.summaries().values()))
        self.assertCountEqual(self.calls, keys)
        self.assertEqual(len(set(c.session for c in self.clients)), 21)
        for key, job in self.store.summaries().items():
            self.assertIn("checked-" + key, job["card"]["one_line"])
            self.assertEqual(job["meta"]["figures_viewed"], 1)
            self.assertEqual(job["meta"]["usage"]["requests"], 4)
            first, second, unit, review = self.calls[key]
            for body in self.calls[key]:
                self.assertEqual(body["model"], "deepseek-flash")
                self.assertEqual(body["max_tokens"], 65536)
                content = body["messages"][1]["content"]
                if body is first:
                    self.assertEqual(content[3]["image_url"]["url"], "data:image/jpeg;base64," + self.photos[key])
                else:
                    self.assertIn(f"Measured displacement of {key}", content)
                    self.assertIn("[图 1]", content)
            self.assertIn("checked-" + key, review["messages"][1]["content"])
            self.assertIn("U1.R1",review["messages"][1]["content"])
            self.assertIn("checked-" + key, Path(job["meta"]["summary_path"]).read_text(encoding="utf-8"))
        self.assertCountEqual((r["parent_key"] for r in self.h.state["attach_requests"]), keys)
        for request in self.h.state["attach_requests"]:
            self.assertEqual(request["markdown_key"], "TXT" + request["parent_key"][3:])
        self.assertCountEqual((r["parent"] for r in self.h.state["notes"]), keys)
        index = self.root / "output" / INDEX_JSONL
        self.assertCountEqual((json.loads(row)["zotero_key"] for row in index.read_text(encoding="utf-8").splitlines()), keys)

    def test_upper_bound_and_cancel_queue_then_all(self):
        self.worker.settings["summary_concurrency"] = 201
        self.seed(201)
        self.worker.start()
        self.wait(lambda: len(self.calls) >= 200, seconds=45)
        self.assertEqual(len(self.worker.progress()), 200)
        self.assertEqual(self.worker.cancel(), 1)
        self.assertEqual(len(self.store.queued_summaries()), 200)
        self.assertEqual(self.worker.cancel(current=True), 0)
        self.assertFalse(self.worker.progress())
        self.release.set()
        self.wait(lambda: not self.worker.readings)
        self.assertEqual(len(self.clients), 200)
        self.assertEqual(sum(map(len, self.calls.values())), 200)
        self.assertFalse(self.store.summaries())
        self.assertFalse(self.h.state["attach_requests"])

    def test_late_failure_does_not_affect_requeued_paper(self):
        key, other = self.seed(2)
        self.worker.settings["summary_concurrency"] = 1
        self.errors[key] = [ServiceError("stale error")]
        self.worker.start()
        self.wait(lambda: len(self.calls) == 1)
        self.assertEqual(self.worker.cancel(current=True), 1)
        self.worker.command("enqueue", [(key, key)])
        self.wait(lambda: key in self.store.queued_summaries())
        self.release.set()
        self.wait(lambda: self.store.summaries()[key]["stage"] == "done")
        self.assertEqual(len(self.calls[key]), 4)
        self.assertNotIn(other, self.calls)
        self.assertEqual(len(self.h.state["attach_requests"]), 1)

    def test_live_limit_and_failures_do_not_mix_jobs(self):
        keys = self.seed(5)
        self.worker.settings["summary_concurrency"] = 1
        self.worker.start()
        self.wait(lambda: len(self.calls) == 1)
        self.worker.command("configure", ({**self.worker.settings, "summary_concurrency": 3}, self.worker.keys))
        self.wait(lambda: len(self.calls) == 3)
        self.assertEqual(self.worker.cancel(), 2)
        self.errors[keys[0]] = [ServiceError("HTTP 429", retryable=True) for _ in range(4)]
        self.errors[keys[1]] = [ServiceError("fatal")]
        self.errors[keys[2]] = [ServiceError("HTTP 503", retryable=True)]
        with mock.patch("zotero_mineru.llm.time"):  # skip HTTP retry delays, not the queue's next_try
            self.release.set()
            self.wait(lambda: len(self.h.state["attach_requests"]) == 1 and not self.worker.readings)
        jobs = self.store.summaries()
        self.assertEqual(jobs[keys[0]]["attempts"], 1)
        self.assertGreater(jobs[keys[0]]["next_try"], time.time())
        self.assertEqual(jobs[keys[1]]["stage"], "failed")
        self.store.update_summary(keys[0], next_try=0)
        self.wait(lambda: self.store.summaries()[keys[0]]["stage"] == "done")
        self.assertEqual([len(self.calls[k]) for k in keys], [7, 1, 4, 0, 0])
        self.assertCountEqual([r["parent_key"] for r in self.h.state["attach_requests"]], [keys[0], keys[2]])
