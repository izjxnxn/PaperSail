from test_core import Harness, ServiceError, archive_bytes
from unittest import mock
from contextlib import contextmanager
import json
import tempfile
import unittest
from pathlib import Path
from pypdf import PdfWriter
import test_research as tr
import test_summary as ts
import test_translation as tt
from zotero_mineru import config, summary, research, scholar
from zotero_mineru.markdown import unique_path
from zotero_mineru.summarizer import INDEX_JSONL, Summarizer
from zotero_mineru.llm import LLMClient

@contextmanager
def fixture(cls):
    t = cls()
    t.setUp()
    try:
        yield t
    finally:
        t.doCleanups()

@contextmanager
def base(name,select=True,**kw):
    tmp = tempfile.TemporaryDirectory(prefix=name)
    d = Path(tmp.name)
    h=Harness(d,**kw)
    try:
        h.paper("PARENT01","Title")
        h.pdf("PDFKEY01","PARENT01","orig.pdf")
        if select:h.select('PARENT01')
        yield h,h.engine,h.store,'PARENT01'
    finally:
        h.close()
        tmp.cleanup()
def advance_to(e,s,k,stage):
    e.handle("start",None)
    for _ in range(12):
        if s.job(k)['stage']==stage: return
        e.process_one()
        if e.uploads:
            from concurrent.futures import wait
            wait([f for f, _ in e.uploads.values()], timeout=10)
            e._collect()
    raise AssertionError(s.job(k)['stage'])

class ConversionTests(unittest.TestCase):
    def test_link_response_lost(self):
        with base("link", storage_mode="link") as (h,e,s,k):
            advance_to(e,s,k,"attach")
            path = Path(s.job(k)["markdown"])
            before = path.read_bytes()
            bridge = e.zotero.bridge

            def lost(op, **params):
                result = bridge(op, **params)
                if op == "attach":
                    raise ServiceError("lost after commit", retryable=True)
                return result

            with mock.patch.object(e.zotero, "bridge", side_effect=lost):
                e.process_one()
            s.update(k, next_try=0)
            h.drain()
            self.assertEqual(s.job(k)["stage"], "done")
            self.assertEqual(len(h.state["attach_requests"]), 2)
            self.assertEqual(path.read_bytes(), before)

    def test_import_lost_and_unknown_path(self):
        with base("lostcopy",export_copy=True) as (h,e,s,k):
            advance_to(e,s,k,"attach")
            path = Path(s.job(k)["markdown"])
            result = e.zotero.bridge("attach",parent_key=k,file=str(path),mode="import",title=path.stem)
            result["skipped"] = True
            with mock.patch.object(e.zotero,"bridge",return_value=dict(result,path="")):
                e.process_one()
            self.assertTrue(path.is_file())
            self.assertEqual(s.job(k)["stage"],"failed")
            e.handle("retry",("jobs",[k]))
            with mock.patch.object(e.zotero,"bridge",return_value=result):
                h.drain()
            self.assertEqual(s.job(k)["stage"],"done")
            self.assertEqual(Path(s.job(k)["exported"]).read_bytes(),Path(result["path"]).read_bytes())
            self.assertEqual(len(h.state["uploads"]),1)

    def test_scope(self):
        with base("retry") as (h,e,s,k):
            advance_to(e,s,k,"queued")
            e.handle("pause", None)
            h.paper("PARENT02","B",collections=("OTHER001",))
            for key in (k,"PARENT02"):
                if key != k:
                    s.enqueue(dict(key=key,title="B"), {})
                s.update(key,stage="failed",resume_stage="queued")
                s.enqueue_summary(key,"Title")
                s.update_summary(key,stage="failed")
                s.enqueue_translation(key,"Title")
                s.update_translation(key,stage="failed")
            h.select("PARENT02")
            e.handle("choice", ([k], False))
            e.handle("retry", ("jobs",[k,"PARENT02"]))
            self.assertFalse(e.manual)
            e.handle("choice", ([k], True))
            e.handle("retry", ("jobs",[k,"PARENT02"]))
            self.assertEqual(e.manual, {k})
            self.assertEqual(s.job("PARENT02")["stage"],"failed")
            self.assertEqual(s.summaries()[k]["stage"],"failed")
            self.assertEqual(s.translations()[k]["stage"],"failed")

    def test_sources(self):
        for case in ("removed","deleted","moved","changed","extra"):
            with self.subTest(case=case), base(case) as (h,e,s,k):
                advance_to(e,s,k,"parsing")
                data = h.state["items"]["PDFKEY01"]["data"]
                if case == "removed":
                    h.state["items"].pop("PDFKEY01")
                if case == "deleted":
                    data["deleted"] = 1
                if case == "moved":
                    data["parentItem"] = "PARENT02"
                if case == "changed":
                    h.state["paths"]["PDFKEY01"].write_bytes(b"%PDF-changed")
                h.pdf("PDFKEY02",k,"extra.pdf")
                e.handle("scan",None)
                h.drain()
                self.assertEqual(len(h.state["attach_requests"]),int(case == "extra"))
                self.assertEqual(s.job(k)["stage"],"done" if case=="extra" else "failed")

    def test_pause_401_pages_redownload_one_corrupt_part(self):
        with base("parts") as (h,e,s,k):
            writer = PdfWriter()
            for _ in range(401):
                writer.add_blank_page(width=100,height=100)
            writer.write(str(h.state["paths"]["PDFKEY01"]))
            advance_to(e,s,k,"upload")
            original = e.mineru.upload

            def pause(*args, **kwargs):
                original(*args,**kwargs)
                e.command("pause")

            with mock.patch.object(e.mineru,"upload",side_effect=pause):
                e.process_one()
                h.settle()
            self.assertEqual(len(h.state["uploads"]),1)
            e.handle("pause",None)
            advance_to(e,s,k,"build")
            self.assertEqual(len(h.state["uploads"]),3)
            Path(s.job(k)["parts"][1]["zip"]).write_bytes(b"bad")
            with mock.patch.object(e.mineru,"download",wraps=e.mineru.download) as download:
                h.drain()
                self.assertEqual(download.call_count,1)
            self.assertEqual(s.job(k)["stage"],"done")
            self.assertEqual(len(h.state["uploads"]),3)

    def test_empty(self):
        with base("empty") as (h,e,s,k):
            advance_to(e,s,k,"build")
            Path(s.job(k)["parts"][0]["zip"]).write_bytes(archive_bytes(""))
            h.drain()
            self.assertEqual(s.job(k)["stage"],"failed")
            self.assertTrue(s.selected(k))
            self.assertFalse(h.state["attach_requests"])

    def test_export(self):
        with base("copy",export_copy=True) as (h,e,s,k):
            advance_to(e,s,k,"attach")
            with mock.patch("zotero_mineru.engine.publish_file",side_effect=PermissionError("copy")):
                h.drain()
            self.assertEqual(s.job(k)["resume_stage"],"export")
            e.handle("retry",("jobs",[k]))
            h.drain()
            self.assertEqual(s.job(k)["stage"],"done")
            self.assertTrue(Path(s.job(k)["exported"]).is_file())
            self.assertEqual(len(h.state["attach_requests"]),1)
            self.assertEqual(len(h.state["uploads"]),1)

    def test_pin(self):
        with base("pin") as (h,e,s,k):
            from test_core import real_pdf
            selected = real_pdf(2)
            h.pdf("PDFKEY02",k,"other.pdf",content=selected)
            e.handle("source",(k,"PDFKEY02"))
            e.handle("start",[k])
            h.drain()
            self.assertEqual(h.state["uploads"],[selected])

    def test_translation_only(self):
        with base("translation") as (h,e,s,k):
            h.state["items"].pop("PDFKEY01")
            h.pdf("TRANSL01",k,"paper.zh.dual.pdf")
            e.handle("start",None)
            h.drain()
            self.assertFalse(h.state["uploads"])

    def test_collision(self):
        with base("collision",storage_mode="link") as (h,e,s,k):
            advance_to(e,s,k,"build")
            out = h.root/"output"
            out.mkdir(exist_ok=True)
            name = s.job(k)["md_name"]
            (out/name).write_text("previous")
            target = unique_path(out,name,k)
            target.write_text("earlier")
            h.drain()
            self.assertEqual((out/name).read_text(),"previous")
            self.assertEqual(target.read_text(),"earlier")
            self.assertEqual(s.job(k)["stage"],"done")

    def test_waits(self):
        with base("waits") as (h,e,s,k):
            advance_to(e,s,k,"parsing")
            s.update(k,waits=7)
            with mock.patch.object(e.mineru,"results",side_effect=ServiceError("retry",retryable=True)):
                e.process_one()
            self.assertEqual(s.job(k)["stage"],"parsing")
            self.assertEqual(s.job(k)["attempts"],1)

    def test_publish(self):
        with base("publish") as (h,e,s,k):
            e.handle("scan",None)
            for i in range(100):
                key = f"H{i:07}"
                s.enqueue(dict(key=key,title="example"),{})
                s.update(key,stage="done")
                s.enqueue_summary(key,"example")
                s.update_summary(key,stage="done",card={"one_line":"summary"})
                s.enqueue_translation(key,"example")
                s.update_translation(key,stage="done")
            with mock.patch("zotero_mineru.store.json.loads",wraps=json.loads) as loads:
                e.publish()
                self.assertEqual(loads.call_count,0)

class IntegrityTests(unittest.TestCase):
    def test_migration_and_no_duplicate_upload(self):
        from zotero_mineru.store import Store
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"old.sqlite"
            store = Store(path)
            store.enqueue({"key":"PARENT01","title":"old"}, {})
            store.update("PARENT01", stage="parsing", batch_id="old-job")
            with store.db:
                for column in ("source_sha","attach_mode","waits","exported"):
                    store.db.execute(f"ALTER TABLE jobs DROP COLUMN {column}")
            store.close()
            store = Store(path)
            try:
                job = store.job("PARENT01")
                self.assertEqual((job["batch_id"],job["stage"],job["source_sha"],job["waits"]),
                                 ("old-job","parsing","",0))
            finally:
                store.close()

    def test_settings(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"settings.json"
            for text in ('{', '{"llm_keys_dpapi":{"test":"YWJjZA=="}}'):
                path.write_text(text)
                with mock.patch("zotero_mineru.config._dpapi",side_effect=OSError("dummy")):
                    with self.assertRaises(RuntimeError):
                        config.Config(Path(d)).save()
                self.assertEqual(path.read_text(),text)
            path.write_text("{}")
            config.Config(Path(d)).save()
            self.assertFalse(config.Config(Path(d)).data["summary_auto"])

    def test_old_auto(self):
        with base("auto",summary_auto=True) as (h,e,s,k):
            advance_to(e,s,k,"build")
            Path(s.job(k)["parts"][0]["zip"]).write_bytes(archive_bytes(ts.PAPER))
            h.drain()
            settings = {**config.DEFAULTS,**h.settings}
            client = ts.ScriptedClient()
            worker = Summarizer(s,settings,{},h.state["bridge_token"],h.root/"work",
                                lambda *a:None,llm_factory=lambda *a,**kw:client)
            worker.process_one()
            settings.update(summary_auto=False)
            worker.handle("configure",(settings,{"deepseek":"dummy"}))
            s.update_summary(k,next_try=0)
            with mock.patch.object(client,"chat",wraps=client.chat) as chat:
                worker.process_one()
                chat.assert_not_called()
            self.assertEqual(s.summaries()[k]["stage"],"failed")

    def test_no_pdf_repair_and_index(self):
        with fixture(ts.SummarizerTests) as t:
            k = "PARENT01"
            t.h.state["items"].pop("PDFKEY01")
            t.worker.handle("enqueue",[(k,"title")])
            t.drain()
            job = t.h.store.summaries()[k]
            self.assertEqual(job["stage"],"done")
            job["card"]["sections"]["研究内容"] = "存量卡片。"*800
            t.h.store.update_summary(k,card=job["card"])
            with mock.patch.object(t.client,"chat",wraps=t.client.chat) as chat:
                for _ in range(2):
                    t.worker.repair()
                    t.drain()
                chat.assert_not_called()
            self.assertEqual(t.h.store.summaries()[k]["result_key"],job["result_key"])
            index = Path(t.worker.settings["output_root"])/INDEX_JSONL
            self.assertIn(k,index.read_text(encoding="utf-8"))
            t.h.state["items"][job["result_key"]]["data"]["deleted"] = 1
            t.h.engine.scan()
            self.assertNotIn(k,index.read_text(encoding="utf-8"))

    def test_summary_export_and_index_retry(self):
        with fixture(ts.SummarizerTests) as t:
            k = "PARENT01"
            t.worker.settings["export_copy"] = True
            t.worker.handle("enqueue", [(k,"title")])
            with mock.patch("zotero_mineru.summarizer.write_index",side_effect=PermissionError("index")):
                t.drain()
            job = t.h.store.summaries()[k]
            self.assertEqual((job["stage"],job["resume_stage"]),("failed","export"))
            t.h.select(k)
            t.h.store.retry_failed("summaries",[k])
            with mock.patch.object(t.client,"chat") as chat:
                t.drain()
                chat.assert_not_called()
            self.assertEqual(t.h.store.summaries()[k]["stage"],"done")
            self.assertEqual(len(t.h.state["attach_requests"]),1)
            self.assertEqual(len(list(Path(t.worker.settings["output_root"]).glob("SUM_*.md"))),1)

    def test_card_copy(self):
        with fixture(ts.SummarizerTests) as t:
            t.worker.settings["export_copy"] = True
            t.worker.handle("enqueue",[("PARENT01","title")])
            t.drain()
            job = t.h.store.summaries()["PARENT01"]
            folder = Path(t.worker.settings["output_root"])
            copy = next(folder.glob("SUM_*.md"))
            text = copy.read_text(encoding="utf-8")
            self.assertIn("zotero://select/library/items/"+job["meta"]["markdown_key"],text)
            self.assertNotIn("](<"+job["meta"]["markdown_rel"]+">)",text)

    def test_translation_source(self):
        with fixture(tt.TranslatorFlowTests) as t:
            worker = t.translator(storage_mode="link",translate_mono=True)
            worker.handle("enqueue",[("PAPER001","Title")])
            worker.process_one()
            self.assertEqual(t.job()["meta"]["source"],str(t.original))
            self.assertTrue(t.original.exists())

    def test_cancel_continuation(self):
        client = LLMClient("deepseek","dummy-token","model")
        calls = []

        def scripted(*args,**kwargs):
            calls.append(True)
            return ("intro\n",True,{"input":1,"output":1})

        with mock.patch.object(client,"_openai",side_effect=scripted):
            with self.assertRaises(summary.Cancelled):
                summary.summarize(client,{},ts.PAPER,depth="quick",cancelled=lambda:bool(calls))
        self.assertEqual(len(calls),1)

    def test_html_figures(self):
        import base64
        uri = "data:image/png;base64," + base64.b64encode(ts.png_bytes(320,240)).decode()
        counts = {}
        text, figures = summary.extract_figures(f'<img alt="plot" src="{uri}" width="280">',counts=counts)
        self.assertEqual(text,"[图 1]")
        self.assertEqual(len(figures),1)
        self.assertEqual(counts,{"available":1,"ignored":0})

    def test_budget(self):
        card,_ = summary.parse_card(ts.CARD,"zh")
        card["one_line"] = "长"*120
        card["sections"]["研究内容"] = "温度。"*2000
        self.assertLessEqual(summary.card_words(summary.fit_card(None,card,"zh",1000)),1000)

    def test_doi(self):
        data = {"extra":"DOI: 10.1234/TestArticle\nPrivate Dummy Memo"}
        self.assertEqual(scholar.item_doi(data),"10.1234/testarticle")
        self.assertEqual(scholar.item_doi({"extra":"10.1234/abc\nPrivate"}),"")
        self.assertFalse(scholar.normalize_doi(data["extra"]))
        client = scholar.ScholarClient()
        with mock.patch.object(client,"request",return_value={}) as request:
            client.openalex_work(scholar.item_doi(data))
            self.assertNotIn("private",str(request.call_args).lower())
            client.openalex_work("10.1234/foo?#")
            self.assertIn("foo%3F%23",request.call_args.args[2])

    def test_incremental(self):
        with fixture(tr.ResearcherTests) as t:
            worker = t.worker
            self.assertEqual(worker.review_all(),3)
            d = t.service.state["items"]["PAPER002"]["data"]
            d.update(DOI="10.1234/corrected")
            self.assertEqual(worker.review_all(),2)
            (t.root/"storage"/"MDPAPER002"/"MD_PAPER002.md").write_text("Changed data")
            self.assertEqual(worker.review_all(),2)
            t.service.state["items"]["PAPER003"]["data"]["collections"] = []
            worker.review_all()
            self.assertNotIn("LEAF0002",(t.out/tr.INDEX_JSONL).read_text(encoding="utf-8"))
            worker.settings.update(output_root=str(t.root/"relocated"),research_html=False)
            self.assertEqual(worker.review_all(),0)
            files = worker.store.research()["LEAF0001"]["files"]
            self.assertTrue(Path(files["review"]).is_file())
            self.assertIn("relocated",files["review"])
            self.assertNotIn("map",files)

    def test_collisions(self):
        with fixture(tr.ResearcherTests) as t:
            for a,b in [("Group:A","GroupA"),("X"*40+"a","X"*40+"b")]:
                t.service.state["collections"][1]["data"]["name"] = a
                t.service.state["collections"][2]["data"]["name"] = b
                t.worker.review_all()
                records = t.worker.store.research()
                names = {records[k]["files"]["review"] for k in ("LEAF0001","LEAF0002")}
                self.assertEqual(len(names),2)
                self.assertTrue(all(Path(n).is_file() for n in names))

    def test_stop_both(self):
        with fixture(tr.ResearcherTests) as t:
            original = t.model.chat

            def stop(*args,**kwargs):
                t.worker.cancel()
                return original(*args,**kwargs)

            with mock.patch.object(t.model,"chat",side_effect=stop), mock.patch.object(t.worker,"track_all") as track:
                t.worker.handle("both",None)
                track.assert_not_called()

    def test_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"paper.md"
            path.write_text("# Method\nThe load was 17 kN.\n")
            rows = [{"code":"P1","quote":"The load was 17 kN."},{"code":"P1","quote":"The load was 29 kN."},
                    {"code":"P8","quote":"The load was 17 kN."}]
            matches = research.locate_evidence(rows,[dict(code="P1",key="PARENT01",markdown_path=str(path))])
            self.assertEqual(len(matches),1)
            self.assertEqual((matches[0]["section"],matches[0]["line"],matches[0]["key"]),("Method",2,"PARENT01"))

    def test_references(self):
        report = research.normalize_report({"overview":"P999, P1000","branches":[
            {"name":"Group","papers":["P999","P1000"]}]},{"P1000"})
        self.assertNotIn("P999",report["overview"])
        self.assertEqual(report["branches"][0]["papers"],["P1000"])

    def test_grouped_parent(self):
        children = [dict(name=str(i),report=dict(overview="x "*2000)) for i in range(3)]
        call = mock.Mock(return_value='{"overview":"Group C1 C2 C3"}')
        report,info = research.review(call,path="test",lang="zh",papers=[],children=children,budget=1000)
        self.assertEqual(info["groups"],3)
        self.assertIn("C3",report["overview"])
        self.assertEqual(call.call_count,4)
