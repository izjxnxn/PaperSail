import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from test_core import Harness
from zotero_mineru.clients import ServiceError
from zotero_mineru.config import Config, DEFAULTS
from zotero_mineru.paper_summary import GUIDE, HEADINGS, NOTES, parse_pair
from zotero_mineru.summary import summarize
from zotero_mineru.summarizer import Summarizer


def answer(zh=(0,1,2,3,4,5), en=None):
    return "\n\n".join("# " + name + "\n\n" + "\n\n".join(
        "## " + HEADINGS[lang][i] + "\n\n" + desc for i in indices)
        for lang, name, indices, desc in (
            ("zh", "玻璃起裂", zh, "试样在 60 MPa 起裂。"),
            ("en", "Crack initiation in glass", en or zh, "Cracks initiated at 60 MPa.")))


class Fake:
    display = "Example Model"
    def __init__(self):
        self.prompts = []
        self.reply = answer()

    def chat(self, system, text, **kwargs):
        self.prompts.append(text)
        return (self.reply if "论文材料" in text else "保留 " + text[-12:]), dict(input=6, output=7)


class PaperTests(unittest.TestCase):
    def test_paired_structure_optional_sections_and_failures(self):
        for selected in ((0,1,4,5), (0,1,2,4,5), (0,1,3,4,5), range(6)):
            result = parse_pair(answer(selected))
            for lang in ("zh", "en"):
                self.assertEqual(result[lang].count("## "), len(selected))
        for invalid in ("generated_by: bad\n"+answer(), answer()+"\nps_records: |-",
                        answer()+"\n<!-- data -->", answer()+"\n[P1]", answer()+"\n## Notes\nword",
                        answer()+'\n**generated_by**: bad', answer()+'\n{"ps_records": []}',
                        answer()+'\n""', answer()+'\n“”',
                        answer((0,1,4,5),range(6)), answer((0,1,5)), answer((0,1,4,4,5)),
                        answer().replace("试样在 60 MPa 起裂。","English only."), answer().split("# Crack")[0]):
            with self.assertRaises(ServiceError):
                parse_pair(invalid)

    def test_retrieval_guide_is_a_soft_target_in_one_call(self):
        model = Fake()
        model.reply = answer().replace("试样在 60 MPa 起裂。", "同一工况。" * 1100 + "保留末尾反例。", 1)
        card, usage = summarize(model, {}, "Paper on crack growth. " * 150,
                                workflow="bilingual", depth="bilingual")
        self.assertEqual(usage["calls"], 1)
        prompt = model.prompts[0].split("\n论文材料\n")[0]
        self.assertTrue(prompt.startswith(GUIDE))
        for term in ("首段", "原文专名和缩写", "关键假设", "关键公式", "反例", "篇幅仅供参考"):
            self.assertIn(term, prompt)
        self.assertEqual(card["articles"], parse_pair(model.reply))

    def test_long_input_keeps_last_section_without_indexing(self):
        model = Fake()
        text = ("Long paper with many paragraphs and some formulae.\n\n" * 900) + "LAST_SECTION"
        card, usage = summarize(model, {}, text, budget=4000, part_tokens=4000,
                                workflow="bilingual", depth="bilingual")
        self.assertGreater(usage["calls"], 1)
        self.assertTrue(all(p.startswith(NOTES) for p in model.prompts[:-1]))
        self.assertTrue(model.prompts[-1].startswith(GUIDE))
        self.assertIn("LAST_SECTION", model.prompts[-1])
        self.assertNotIn("evidence_ids", model.prompts[-1])
        self.assertEqual(set(card), {"articles"})

    def test_old_profile_becomes_pure_output_with_no_disk_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.json"
            p.write_text(json.dumps(dict(summary_language="en", summary_workflow="custom",
                                         summary_depth="index", summary_note=True)), "utf8")
            before = p.read_bytes()
            d = Config(Path(tmp)).data
            self.assertEqual(d["summary_workflow"],"bilingual")
            self.assertFalse(d["summary_note"])
            self.assertEqual(before,p.read_bytes())


class WorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.h = h = Harness(root)
        self.addCleanup(h.close)
        h.state.update(summary_pair=True,summary_refresh=True,protocol=5)
        h.paper("PARENT01","Glass")
        md = root / "MD_example.md"
        md.write_text("Example source paper, no claims or links.\n"*80, "utf8")
        h.markdown("MARK0001","PARENT01",md)
        settings = dict(DEFAULTS, **h.settings)
        settings.update(llm_provider="deepseek",summary_vision=False,summary_note=True,summary_auto=False,
                        summary_aliases="SHOULD_NOT_BE_SENT",summary_focus="SHOULD_NOT_BE_SENT")
        self.client = Fake()
        self.worker = Summarizer(h.store, settings, {"deepseek":"synthetic"}, h.state["bridge_token"],
                                 root / "work", lambda *_:None, llm_factory=lambda *a,**kw:self.client)

    def do(self, action="enqueue", data=None):
        self.worker.handle(action, data if data is not None else [("PARENT01","Glass")])
        for _ in range(5):
            if not self.worker.process_one():
                break
        return self.h.store.summaries()["PARENT01"]

    def test_first_write_is_two_plain_documents_and_no_index(self):
        job = self.do()
        self.assertEqual(job["stage"], "done", job["error"])
        self.assertEqual(len(self.client.prompts), 1)
        self.assertNotIn("SHOULD_NOT_BE_SENT", self.client.prompts[0])
        self.assertNotIn("ps_records", self.client.prompts[0])
        self.assertFalse(self.h.state["notes"])
        self.assertEqual(len(list(self.root.rglob("SUM_*.md"))),2)
        for key,lang in (("summary_path","zh"), ("english_path","en")):
            target = Path(job["meta"][key])
            self.assertEqual(target.name, f"SUM_{lang.upper()}_example.md")
            self.assertEqual(target.read_text("utf8"), parse_pair(answer())[lang])
        self.assertFalse(list((self.root/"output").glob("*")))
        self.do()
        self.assertEqual(len(self.client.prompts),1)

    def test_link_output_keeps_both_existing_attachments_without_rereading(self):
        self.worker.settings["storage_mode"]="link"
        job=self.do()
        self.assertEqual(job["stage"], "done", job["error"])
        files=list((self.root/"output").glob("*"))
        self.assertEqual(len(files),2)
        job=self.do()
        self.assertEqual(job["stage"],"done",job["error"])
        self.assertTrue(all(p.exists() for p in files))
        self.assertEqual(len(list((self.root/"output").glob("*"))),2)
        self.assertEqual(len(self.client.prompts),1)

    def test_scan_archives_unattached_old_review_and_allows_direct_pair(self):
        h = self.h
        h.engine.settings.update(self.worker.settings)
        draft = self.worker.work_dir / "PARENT01/review/old/SUM_example.md"
        draft.parent.mkdir(parents=True)
        draft.write_text("old text", "utf8")
        h.store.enqueue_summary("PARENT01", "Glass")
        h.store.update_summary("PARENT01", stage="review", resume_stage="attach", file=str(draft),
                               meta={"workflow":"detailed", "requires_review":True})
        self.assertFalse(h.store.archive_old_review("PARENT01", 0))
        for _ in range(2):
            h.engine.handle("scan", None)
            row = h.rows()["PARENT01"]
            self.assertEqual(row["summary_status"], "未总结")
            self.assertFalse(row["summaries"])
        self.assertFalse(self.client.prompts)
        self.assertEqual(h.store.db.execute("SELECT count(*) FROM summary_archive").fetchone()[0],1)
        job = self.do()
        self.assertEqual(job["stage"], "done", job["error"])
        self.assertNotIn("requires_review", job["meta"])
        self.assertEqual(draft.read_text("utf8"), "old text")
        h.engine.handle("scan", None)
        self.assertEqual(len(h.rows()["PARENT01"]["summaries"]), 2)
        self.assertEqual(h.rows()["PARENT01"]["summary_status"], "已有总结")

    def test_scan_retires_old_refresh_and_preserves_real_zotero_pair(self):
        h = self.h
        h.engine.settings.update(self.worker.settings)
        job = self.do()
        h.store.enqueue_summary("PARENT01", "Glass", again=True, meta={"refresh":{"key":job["result_key"]}})
        h.store.update_summary("PARENT01", stage="review")
        h.engine.handle("scan", None)
        self.assertEqual(h.rows()["PARENT01"]["summary_status"], "已有总结")
        self.assertEqual(h.store.summaries()["PARENT01"]["stage"], "done")
        self.assertEqual(len(self.client.prompts),1)

    def test_manual_membership_batch_and_no_unsolicited_auto_summary(self):
        import test_core
        h = self.h
        self.worker.settings.update(llm_provider="kimi_code", summary_auto=True, summary_concurrency=2)
        self.worker.keys["kimi_code"] = "test"
        h.engine.settings.update(self.worker.settings)
        h.paper("PARENT02", "Beam")
        h.pdf("SOURCE02", "PARENT02", "beam.pdf")
        body = "The study compares beam deflections under different boundary conditions.\n"*60
        with mock.patch.object(test_core, "archive_bytes", return_value=test_core.archive_bytes(body)):
            h.engine.handle("start_review", (["PARENT02"], False))
            h.drain()
        self.assertNotIn("PARENT02", h.store.summaries())
        self.worker.handle("enqueue", [("PARENT01", "Glass"), ("PARENT02", "Beam")])
        for _ in range(8):
            if not self.worker.process_one():
                break
        jobs = h.store.summaries()
        self.assertEqual([j["stage"] for j in jobs.values()], ["done", "done"], [j["error"] for j in jobs.values()])
        self.assertEqual(len(self.client.prompts),2)

    def test_membership_limit_pauses_pending_summary_without_calling_paid_api(self):
        h = self.h
        self.worker.settings.update(llm_provider="kimi_code")
        self.worker.keys.update(kimi_code="test",moonshot="other")
        self.worker.handle("enqueue", [("PARENT01", "Glass"), ("PARENT02", "Beam")])
        with mock.patch.object(self.client, "chat", side_effect=ServiceError("HTTP 429", code="kimi_code_limit")) as api:
            self.worker.process_one()
            self.assertFalse(self.worker.process_one())
            self.assertEqual(api.call_count, 1)
        self.assertEqual(h.store.summaries()["PARENT02"]["stage"], "failed")
        self.assertFalse(h.state["attach_requests"])

    def test_bad_output_and_old_plugin_never_write(self):
        self.client.reply = answer()+"\ngenerated_by: Example"
        job=self.do()
        self.assertEqual(job["stage"],"failed")
        self.assertFalse(self.h.state["attach_requests"])
        self.assertFalse(list(self.root.rglob("SUM_*.md")))

    def test_old_plugin_stops_before_paid_call(self):
        self.h.state["summary_pair"]=False
        job=self.do()
        self.assertEqual(job["stage"], "queued")
        self.assertFalse(self.client.prompts)

    def test_ambiguous_source_is_detected_before_request(self):
        second = self.root / "MD_second.md"
        second.write_text("Another paper\n"*150, "utf8")
        self.h.markdown("MARK0002", "PARENT01", second)
        job = self.do()
        self.assertEqual(job["stage"], "failed")
        self.assertIn("多份 Markdown", job["error"])
        self.assertEqual(len(self.client.prompts), 0)
        self.assertFalse(self.h.state["attach_requests"])

    def test_conversion_then_summary_and_rescan(self):
        import test_core
        h = self.h
        h.engine.settings.update(self.worker.settings)
        h.paper("PARENT02", "Beam deflection")
        source = h.pdf("SOURCE02", "PARENT02", "beam.pdf")
        data = source.read_bytes()
        body = "# Beam\n\n" + "A measured displacement was compared to a reference solution.\n"*80
        body += "\n![](images/a.png)\n\n$w=12$ mm\n\nLAST_SECTION"
        with mock.patch.object(test_core, "archive_bytes", return_value=test_core.archive_bytes(body)):
            h.engine.handle("start_review", (["PARENT02"], True))
            h.drain()
        self.assertEqual(h.store.job("PARENT02")["stage"], "done")
        self.assertEqual(h.store.summaries()["PARENT02"]["stage"], "queued")
        for _ in range(5):
            if not self.worker.process_one():
                break
        job = h.store.summaries()["PARENT02"]
        self.assertEqual(job["stage"], "done", job["error"])
        self.assertEqual(len(self.client.prompts), 1)
        self.assertIn("LAST_SECTION", self.client.prompts[0])
        self.assertIn("$w=12$", self.client.prompts[0])
        self.assertEqual(job["meta"]["pdf_key"], "SOURCE02")
        self.assertEqual(job["meta"]["markdown_key"], h.store.job("PARENT02")["result_key"])
        h.engine.handle("scan", None)
        row = h.rows()["PARENT02"]
        self.assertEqual(len(row["markdowns"]), 1)
        self.assertEqual(len(row["summaries"]), 2)
        self.assertEqual(source.read_bytes(), data)
        self.assertEqual(len(h.state["uploads"]), 1)
        self.assertFalse(h.state["notes"])

    def test_import_export_both_and_no_other_files(self):
        self.worker.settings["export_copy"]=True
        job=self.do()
        self.assertEqual(job["stage"],"done",job["error"])
        self.assertEqual({p.name for p in (self.root/"output").glob("*")},
                         {"SUM_ZH_example.md","SUM_EN_example.md"})
