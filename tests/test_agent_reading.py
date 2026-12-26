"""End-to-end file receipt checks, without credentials, local agents or an actual library."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from zotero_mineru.agent_client import AgentClient, read_answer
from zotero_mineru.agent_discovery import AgentSpec
from zotero_mineru.agent_reading import Paper, PaperSources, ReadingPass, split_markdown
from zotero_mineru.agent_paper_mcp import read_asset
from zotero_mineru.clients import ServiceError
from zotero_mineru.summary import Cancelled, summarize, template, render_card
from zotero_mineru.summarizer import request_meta

TEXT = "## Article\n" + "A paragraph and some mathematical notation.\n" * 220 + "\n## References\nEnd\n## Appendix\nProof\n"


def receipt(name, raw):
    return dict(sessionUpdate="tool_call_update", kind="read", status="completed",
                locations=[dict(path=str(name))], rawOutput=raw)


class FileReadingTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtGui import QImage
        from pypdf import PdfWriter
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.image = self.root/"picture.png"
        img = QImage(20, 18, QImage.Format.Format_RGB32)
        img.fill(0x123456)
        self.assertTrue(img.save(str(self.image)))
        self.pdf = self.root/"paper-source.pdf"
        writer = PdfWriter()
        writer.add_blank_page(300, 400)
        writer.add_blank_page(300, 400)
        writer.write(str(self.pdf))
        self.exe = self.root/"doubao.exe"
        self.exe.touch()
        self.client = AgentClient(AgentSpec("doubao", str(self.exe), "flash", "max"))

    def test_contiguous_text_and_appendix(self):
        for text in (TEXT, "界"*20000, TEXT*21):
            parts = list(split_markdown(text))
            self.assertEqual("".join(parts), text)
            self.assertLessEqual(max(map(len, parts)), 3300)
        p = Paper(TEXT, self.root, self.pdf, 1)
        self.assertEqual("".join(p.parts.values()), TEXT)
        self.assertEqual(p.files["paper.pdf"], self.pdf.read_bytes())
        self.assertEqual(p.files["paper.md"].decode(), TEXT)
        self.assertNotIn("paper.pdf", ReadingPass(p, "", None).required)
        with self.assertRaises(ServiceError):
            Paper(TEXT+"\0", self.root, "", 1)
        p = Paper(TEXT+"\0", self.root, self.pdf, 1)
        self.assertEqual(p.pages, 2)
        self.assertIn("⟦U+0000⟧", "".join(p.parts.values()))

    def text_pdf(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
        writer = PdfWriter()
        for text in ("FIRST PAGE", "LAST PAGE"):
            page = writer.add_blank_page(200, 300)
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                     NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F"): font})
            data = DecodedStreamObject()
            data.set_data(f"BT /F 12 Tf 10 100 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = writer._add_object(data)
        writer.write(str(self.pdf))

    def test_handoff_uses_original_or_extracted_text_and_fails_closed(self):
        for paper in (PaperSources(TEXT, None, print), PaperSources(None, self.pdf, print),
                      PaperSources(TEXT, self.pdf, print, pdf_sha="changed")):
            with self.assertRaises(ServiceError):
                paper.open()
        self.text_pdf()
        source = PaperSources(None, self.pdf, lambda _: None)
        ref = source.open()
        text = read_asset(ref.paper, {"file":"paper.md"})["text"]
        self.assertIn("PDF 文字层", text)
        self.assertIn("FIRST PAGE", text)
        self.assertIn("LAST PAGE", text)
        self.assertIn("LAST PAGE", read_asset(ref.paper, {"file":"paper.pdf", "page":2})["text"])
        ref.stage(self.root)
        with self.assertRaises(ServiceError):
            ref.update(receipt("../paper.md", "foreign"))
        with self.assertRaises(ServiceError):
            ref.update(dict(receipt("paper.pdf", ""), kind="execute"))

    def test_doubao_handoff_files_after_full_and_context_rejection(self):
        from zotero_mineru.agent_acp import AcpSession
        from zotero_mineru.llm import ContextTooLong
        sources = PaperSources(TEXT, self.pdf, lambda _: None)
        client = AcpSession(self.client.spec, 30, translation=True, sources=sources)
        ids, turns = [], []
        def rpc(method, args, deadline, **kwargs):
            if method == "initialize":
                return dict(protocolVersion=1)
            if method == "session/new":
                ids.append(str(len(ids)+1))
                return dict(sessionId=ids[-1], configOptions=[dict(id=k,currentValue=v) for k,v in
                    dict(model="flash", effort="max", _permissions="ask_always").items()])
            sid = args["sessionId"]
            prompt = args["prompt"][0]["text"]
            turns.append((sid, prompt.splitlines()[-1]))
            if len(turns)==3:
                raise ContextTooLong("context")
            if sid!="1":
                for name, expected in (("paper.md", TEXT.encode()), ("paper.pdf", self.pdf.read_bytes())):
                    self.assertIn(name, prompt)
                    self.assertEqual((Path(client.cwd)/name).read_bytes(), expected)
                    kwargs["update"](dict(sessionId=sid, update=receipt(name,"read")))
            kwargs["update"](dict(sessionId=sid, update=dict(sessionUpdate="agent_message_chunk",
                              content=dict(type="text",text="result"))))
            return dict(stopReason="end_turn")
        with patch("zotero_mineru.agent_acp.RpcPipe") as pipe:
            pipe.return_value.call.side_effect = rpc
            try:
                client.chat("s", "1")
                client._room = 0
                client.chat("s", "2")
                client.chat("s", "3")
                client.chat("s", "4")
                self.assertEqual(turns, [("1","1"), ("2","2"), ("2","3"), ("3","3"), ("3","4")])
            finally:
                client.close()
            self.assertFalse(Path(client.cwd).exists())

    def test_codex_context_rejection_uses_scoped_resume_and_real_read_only_mcp(self):
        from http.client import HTTPConnection
        from urllib.parse import urlsplit
        from uuid import uuid4
        from zotero_mineru.agent_translation import local_worker
        self.text_pdf()
        cli = self.root/"codex.exe"
        cli.touch()
        agent = AgentSpec("codex", str(cli), "gpt-6.1-terra", "medium")
        ids = [str(uuid4()) for _ in range(3)]
        calls = []
        def run(argv, cwd, prompt, *_):
            if prompt.endswith("\n3") and "resume" in argv:
                self.assertEqual(argv[argv.index("resume")+1], ids[0])
                return 1, "", "context_length_exceeded"
            calls.append((argv, cwd))
            i = len(calls)-1
            self.assertNotIn("--ephemeral",argv)
            self.assertNotIn("--last",argv)
            self.assertIn('model_reasoning_effort="medium"', argv)
            self.assertIn("gpt-6.1-terra", argv)
            if i in (1,3):
                self.assertEqual(argv[argv.index("resume")+1], ids[i//2])
            else:
                self.assertNotIn("resume", argv)
            if i in (2,3):
                url = urlsplit(json.loads(next(x.split("=",1)[1] for x in argv if x.startswith("mcp_servers."))))
                for name, expected in (("paper.md",TEXT), ("paper.pdf","LAST PAGE")):
                    self.assertIn(name, prompt)
                    connection = HTTPConnection(url.hostname, url.port, timeout=3)
                    request = dict(jsonrpc="2.0", id=1, method="tools/call",
                                   params=dict(name="read_paper",arguments=dict(file=name,page=2)))
                    connection.request("POST", url.path, json.dumps(request))
                    data = json.loads(connection.getresponse().read())
                    connection.close()
                    self.assertIn(expected, data["result"]["content"][0]["text"])
            elif i==4:
                self.assertNotIn("mcp_servers",str(argv))
                self.assertNotEqual(cwd,calls[0][1])
            output = [dict(type="thread.started", thread_id=ids[i//2]),
                      dict(type="item.completed", item=dict(type="agent_message", text="ok")),
                      dict(type="turn.completed")]
            return 0, "\n".join(map(json.dumps,output)), ""
        with patch("zotero_mineru.agent_client.run_command",side_effect=run):
            for text in (TEXT,"another paper"):
                with local_worker(agent,"m",lambda:False,sources=PaperSources(text,self.pdf,lambda _: None)) as server:
                    server.client.chat("s", "1")
                    if text==TEXT:
                        server.client.chat("s", "2")
                        server.client.chat("s", "3")
                        server.client.chat("s", "4")
        self.assertEqual(len(calls),5)
        self.assertFalse(any(Path(path).exists() for _,path in calls))

    def test_ordinary_summary_parts_share_session_until_review(self):
        sessions, turns = [], []
        def rpc(method, args, deadline, **kwargs):
            if method == "initialize":
                return dict(protocolVersion=1)
            if method == "session/new":
                sessions.append(str(len(sessions)+1))
                if len(sessions)==2:
                    self.assertEqual((Path(args["cwd"])/"paper.md").read_bytes(),TEXT.encode())
                    self.assertEqual((Path(args["cwd"])/"paper.pdf").read_bytes(),self.pdf.read_bytes())
                return dict(sessionId=sessions[-1],configOptions=[dict(id=k,currentValue=v) for k,v in
                    dict(model="flash", effort="max", _permissions="ask_always").items()])
            turns.append(args["sessionId"])
            kwargs["update"](dict(sessionId=turns[-1], update=dict(sessionUpdate="agent_message_chunk",
                              content=dict(type="text",text=template("zh").replace("……","结果")))))
            return dict(stopReason="end_turn")
        with patch("zotero_mineru.agent_acp.RpcPipe") as pipe:
            pipe.return_value.call.side_effect=rpc
            _, usage = summarize(self.client, {"pdf_path":str(self.pdf)}, TEXT, budget=600, depth="deep")
        self.assertGreater(len(turns),3)
        self.assertEqual(turns, ["1"]*(len(turns)-1)+["2"])
        self.assertEqual(usage["requests"],len(turns))
        self.assertIsNone(self.client._acp)

    def test_dsh_translation_queue_handoff_uses_only_current_paper_and_not_summary(self):
        from test_core import Harness
        from zotero_mineru.config import DEFAULTS
        from zotero_mineru.translation import Translator
        from zotero_mineru.llm import LLMClient
        from zotero_mineru.clients import ZoteroClient
        from http.client import HTTPConnection
        from urllib.parse import urlsplit
        self.text_pdf()
        h = Harness(self.root)
        self.addCleanup(h.close)
        h.state["protocol"] = 5
        for n in (1,2):
            parent = f"PAPER00{n}"
            h.paper(parent, f"Paper {n}")
            h.pdf(f"PDFORIG{n}", parent, "paper.pdf", self.pdf.read_bytes())
            for prefix in ("SUM", "MD"):
                file = self.root / f"{prefix}_Paper{n}.md"
                file.write_text(f"{prefix} paper {n}",encoding="utf-8")
                h.markdown(f"{prefix}KEY{n}", parent, file)
        cli = self.root/"dsh.exe"
        cli.touch()
        settings = {**DEFAULTS, **h.settings, "translate_agent":"dsh", "agent_paths":{"dsh":str(cli)}}
        translator = Translator(h.store, settings, {}, h.state["bridge_token"], self.root/"work",
                                self.root/"home", lambda *_:None, command=lambda:["test"],
                                zotero_factory=lambda _,token:ZoteroClient(h.server.server_port,token))
        self.addCleanup(translator.close)
        turns, servers = [], []
        def rpc(method,args,deadline,**kwargs):
            if method=="initialize":
                return dict(protocolVersion=1)
            if method=="session/new":
                servers.append(args["mcpServers"])
                return dict(sessionId=str(len(servers)),configOptions=[])
            sid=args["sessionId"]
            turns.append(sid)
            if len(turns)==2:
                kwargs["update"](dict(sessionId=sid,update=dict(sessionUpdate="usage_update",size=20,used=20)))
            if sid=="2":
                url=urlsplit(servers[-1][0]["url"])
                conn=HTTPConnection(url.hostname,url.port,timeout=3)
                req=dict(jsonrpc="2.0",id=1,method="tools/call",
                         params=dict(name="read_paper",arguments=dict(file="paper.md")))
                conn.request("POST",url.path,json.dumps(req))
                response=json.loads(conn.getresponse().read())
                conn.close()
                self.assertEqual(response["result"]["content"][0]["text"],"MD paper 1")
            kwargs["update"](dict(sessionId=sid,update=dict(sessionUpdate="agent_message_chunk",
                             content=dict(type="text",text="译文"))))
            return dict(stopReason="end_turn")
        def engine(key,command,folder,secret):
            job=json.loads((folder/"job.json").read_text(encoding="utf-8"))
            llm=LLMClient("custom",secret,job["model"],job["base"])
            for n in range(3):
                self.assertEqual(llm.chat("s",str(n))[0],"译文")
            raise ServiceError("test complete")
        with patch("zotero_mineru.agent_acp.RpcPipe") as pipe, patch.object(translator,"_run_engine",side_effect=engine):
            pipe.return_value.call.side_effect=rpc
            for key in ("PAPER001","PAPER002"):
                translator.handle("enqueue",[(key,key)])
                with self.assertRaisesRegex(ServiceError,"test complete"):
                    translator.translate(h.store.translations()[key])
        self.assertEqual(turns,["1","1","2","3","3","3"])
        self.assertEqual([len(s) for s in servers],[0,1,0])

    def test_images_and_limits(self):
        inline = "data:image/png;base64," + base64.b64encode(self.image.read_bytes()).decode()
        text = TEXT + f'![x](picture.png)\n<img src="picture.png">\n![y]({inline})'
        p = Paper(text, self.root, self.pdf, 2)
        self.assertEqual(len(p.pictures), 2)
        self.assertEqual("".join(p.parts.values()).count("fig-001.png"), 2)
        self.assertNotIn("base64", "".join(p.parts.values()))
        with self.assertRaises(ServiceError):
            Paper(text, self.root, self.pdf, 1)
        for invalid in ("http://example.org/p.png", "../x", "%2e%2e/x", "//host/share/file", "C:/x", "absent.png", "doubao.exe"):
            with self.assertRaises(ServiceError):
                Paper(TEXT+f"![a]({invalid})",self.root,None,2)
        with self.assertRaises(ServiceError):
            Paper(TEXT+"![a][ref]", self.root, None, 1)

    def test_tool_replay_partial_and_failed_media_never_count(self):
        p = Paper(TEXT+"![x](picture.png)", self.root, self.pdf, 2)
        r = ReadingPass(p, "test", lambda _:None)
        r.stage(self.root)
        md = next(iter(p.parts))
        r.update(dict(receipt(md, p.parts[md]), sessionUpdate="tool_call"))
        self.assertFalse(r.seen)
        for bad in [receipt(md, p.parts[md][:200]), receipt("../"+md, p.parts[md]),
                    receipt("fig-001.png", "Native execution failed: FILE_NOT_FOUND"),
                    receipt("fig-001.png", "Read media file other.png (image). See the attachment in the multimodal content that follows."),
                    receipt("paper.pdf", "PDF pages extracted: pages 1-5 (5 pages) from paper.pdf (1 MB)"),
                    dict(receipt(md,p.parts[md]),kind="execute")]:
            with self.assertRaises(ServiceError):
                r.update(bad)
        for name, text in p.parts.items():
            r.update(receipt(name,text))
        with self.assertRaisesRegex(ServiceError,"漏读"):
            r.finish()
        r.update(receipt("fig-001.png","Read media file fig-001.png (image). See the attachment in the multimodal content that follows."))
        with self.assertRaisesRegex(ServiceError,"漏读"):
            r.finish()
        r.update(receipt("paper.pdf","PDF pages extracted: pages 2-2 (1 page) from paper.pdf (1 MB)"))
        self.assertEqual(r.finish()["pdf_pages"],[2])
        (self.root/md).write_bytes(b"new")
        with self.assertRaisesRegex(ServiceError,"修改"):
            r.finish()

    def test_close_read_from_fresh_workspaces(self):
        for fault in ("", "skip", "same", "duplicate", "truncated", "wrong-effort", "wrong-session"):
            meta, sessions, prompts, folders = {}, [], [], []
            def rpc(method, args, deadline, **kwargs):
                if method == "initialize":
                    return dict(protocolVersion=1)
                if method == "session/new":
                    sessions.append("a" if fault == "same" else str(len(sessions)))
                    folders.append(Path(args["cwd"]))
                    return dict(sessionId=sessions[-1], configOptions=[
                        dict(id="model",currentValue="flash"),
                        dict(id="effort",currentValue="low" if fault=="wrong-effort" else "max"),
                        dict(id="_permissions",currentValue="ask_always")])
                self.assertEqual(method, "session/prompt")
                prompts.append(args["prompt"][0]["text"])
                for path in folders[-1].glob("*.md"):
                    if len(sessions)==2 and fault=="skip" and path.name=="part-001.md":
                        continue
                    kwargs["update"](dict(sessionId="wrong" if fault=="wrong-session" else sessions[-1],
                                          update=receipt(path,path.read_text(encoding="utf8"))))
                text = template("zh").replace("……",f"稿件{len(sessions)}")
                if len(sessions)==2:
                    if fault=="duplicate":
                        text *= 2
                    if fault=="truncated":
                        text = text[:24]
                kwargs["update"](dict(sessionId=sessions[-1], update=dict(sessionUpdate="agent_message_chunk",
                                  content=dict(type="text",text=text))))
                return dict(stopReason="end_turn")
            with patch("zotero_mineru.agent_acp.RpcPipe") as pipe:
                pipe.return_value.call.side_effect = rpc
                def run():
                    return summarize(self.client,meta,TEXT,depth="files",base_dir=self.root)
                if fault:
                    with self.assertRaises(ServiceError,msg=fault):
                        run()
                    self.assertNotIn("reading_audit",meta)
                else:
                    card,usage = run()
                    self.assertEqual(usage["calls"],2)
                    self.assertEqual(len(set(folders)),2)
                    self.assertEqual(len(meta["reading_audit"]["passes"]),2)
                    self.assertEqual(card["one_line"],"稿件2")
                    self.assertIn("稿件1",prompts[1])
                    self.assertNotIn("稿件1",prompts[0])
                    self.assertNotIn("A paragraph",prompts[0])
                    self.assertIn("reading_passes: 2",render_card(meta,card,"zh","agent"))
                    self.assertIn(f"verified_markdown_parts: {len(list(split_markdown(TEXT)))}\n",
                                  render_card(meta,card,"zh","agent"))
                self.assertFalse(any(p.exists() for p in folders))

    def test_cancel_and_approval(self):
        with self.assertRaises(Cancelled),patch("subprocess.Popen",side_effect=AssertionError):
            summarize(self.client,{},TEXT,depth="files",base_dir=self.root,cancelled=lambda:True)
        data = {"summary_agent":"doubao","agent_paths":{"doubao":str(self.exe)}}
        orig = request_meta(data)
        data.update(summary_depth="files")
        self.assertNotEqual(orig["destination"],request_meta(data)["destination"])

    def test_mcp_only_current_paper(self):
        p = Paper(TEXT+"![x](picture.png)", self.root, self.pdf, 2)
        self.assertEqual(read_asset(p,{"file":"part-001.md"})["text"],p.parts["part-001.md"])
        self.assertEqual(read_asset(p,{"file":"fig-001.png"})["type"],"image")
        for args in ({"file":"..\\part-001.md"},{"file":"paper.pdf","page":8},{"file":"paper.pdf","page":1}):
            with self.assertRaises(ValueError):
                read_asset(p,args)
        item=dict(type="mcp_tool_call",server="papersail",tool="read_paper",status="completed")
        def answer():
            return "\n".join([json.dumps(dict(type="item.completed",item=item)),
                              json.dumps(dict(type="item.completed",item=dict(type="agent_message",text="ok"))),
                              json.dumps(dict(type="turn.completed"))])
        with self.assertRaises(ServiceError):
            read_answer("codex",answer())
        self.assertEqual(read_answer("codex",answer(),paper_tool=True)[0],"ok")
        item["server"]="other"
        with self.assertRaises(ServiceError):
            read_answer("codex",answer(),paper_tool=True)
