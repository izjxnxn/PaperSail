"""No real agent, external network, account, or Zotero profile required."""
import json
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch, Mock
import subprocess

from test_core import Harness
from zotero_mineru.agent_client import AgentClient, read_answer, run_command, cli_workspace
from zotero_mineru.agent_discovery import AgentSpec, NAMES, discover
from zotero_mineru.agent_translation import check_answer, local_worker, cache_model
from zotero_mineru.clients import ServiceError
from zotero_mineru.config import DEFAULTS, Config
from zotero_mineru.llm import LLMClient
from zotero_mineru.summarizer import Summarizer, request_meta
from zotero_mineru.translation import translation_destination, Translator


def events(*objects):
    return "\n".join(map(json.dumps, objects))


class AgentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.exe = self.root / ("codex.exe" if os.name == "nt" else "codex")
        self.exe.touch()
        self.agent = AgentSpec("codex", str(self.exe), "model-1", "low")
        self.settings = dict(DEFAULTS, summary_agent="codex", translate_agent="codex",
                             agent_paths={"codex": str(self.exe)},
                             agent_models={"summary:codex": "model-1", "translate:codex": "model-1"},
                             agent_efforts={"summary:codex": "low", "translate:codex": "low"})

    def test_passive_multiple_installs_and_desktop_only(self):
        (self.root / "doubao.exe").touch()
        (self.root / "DoubaoLinkRouter.exe").touch()
        bundled = self.root / "app" / "resources" / "codex.exe"
        bundled.parent.mkdir(parents=True)
        bundled.touch()
        with patch("zotero_mineru.agent_discovery._installed_apps", return_value=[
                ("doubao", self.root), ("codex", self.root)]), patch.dict(os.environ, {"PATH": str(self.root)}, clear=True), \
                patch("subprocess.Popen", side_effect=AssertionError):
            found, desktop = discover()
        self.assertEqual(set(NAMES), {"codex", "doubao", "dsh"})
        self.assertEqual({Path(c.path) for c in found["codex"]}, {bundled, self.exe})
        self.assertIn("doubao", desktop)
        self.assertFalse(found["doubao"])
        with self.assertRaises(ServiceError):
            AgentSpec("doubao", str(self.root / "doubao.exe")).check()

    def test_doubao_native_installed_without_path(self):
        exe = self.root / "doubao_cli/app/current/doubao.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        with patch("zotero_mineru.agent_discovery._installed_apps", return_value=[]), \
                patch.dict(os.environ, {"PATH": "", "LOCALAPPDATA": str(self.root)}, clear=True), \
                patch("subprocess.Popen", side_effect=AssertionError):
            found, _ = discover()
        self.assertEqual([i.path for i in found["doubao"]], [str(exe)])
        profile = AgentSpec("doubao", str(exe), "flash", "max")
        from zotero_mineru.agent_acp import AcpSession
        with patch("zotero_mineru.agent_acp.RpcPipe") as launch:
            client = AcpSession(profile, 10)
            launch.return_value.call.return_value = {"protocolVersion":1}
            client.start(1)
            argv, cwd, *_ = launch.call_args.args
            self.assertEqual(argv[argv.index("--effort")+1], "max")
            self.assertEqual(argv[argv.index("--model")+1], "flash")
            self.assertEqual(cwd, exe.parent)
            workspace = Path(argv[argv.index("-C") + 1])
            self.assertNotEqual(workspace, cwd)
            client.close()
            self.assertFalse(workspace.exists())

    def test_stream_failure_does_not_expose_internal_data(self):
        from zotero_mineru.agent_client import failure
        with self.assertRaisesRegex(ServiceError, "响应流") as error:
            failure(-32603, "SSE open failed: HTTP 200 secret")
        self.assertNotIn("secret", str(error.exception))

    def test_only_explicit_context_failure_rotates(self):
        from zotero_mineru.agent_client import failure
        from zotero_mineru.llm import ContextTooLong
        for detail in ("context window is full", "input exceeds the model's context window", "上下文已满"):
            with self.assertRaises(ContextTooLong):
                failure(1, detail)
        for detail in ("cannot query context window", "SSE open failed", "rate_limit"):
            with self.assertRaises(ServiceError) as error:
                failure(1, detail)
            self.assertNotIsInstance(error.exception, ContextTooLong)

    def test_doubao_service_directory_lock(self):
        error = PermissionError("busy")
        error.winerror = 32
        with patch("shutil.rmtree", side_effect=error), patch("atexit.register") as defer:
            with cli_workspace(AgentSpec("doubao","")) as folder:
                self.assertFalse(os.listdir(folder))
            defer.assert_called_once()
            func, path = defer.call_args.args
            self.assertEqual(path, folder)
            func(path)
            self.assertFalse(Path(path).exists())

    def test_saved_route_tracks_model_and_executable(self):
        c = Config(self.root)
        c.data.update(self.settings)
        c.save()
        d = Config(self.root).data
        target = self.agent.destination + ["pdf-pages-v1", d["summary_vision_max"], "complete-index-v1",
                                           {"mode":"all","fill":True,"fen":0}]
        self.assertEqual(request_meta(d)["destination"], target)
        self.assertNotEqual(request_meta(dict(d,summary_depth="deep"))["destination"], target)
        self.assertNotEqual(request_meta(dict(d,summary_vision=False))["destination"], target)
        self.assertEqual(translation_destination(d), self.agent.destination)
        self.assertFalse(request_meta(d, auto=True)["approved"])
        d["agent_models"]["translate:codex"] = "other"
        self.assertNotEqual(translation_destination(d), self.agent.destination)
        self.assertEqual(request_meta(d)["destination"], target)
        d["agent_paths"]["codex"] = "other"
        self.assertNotEqual(request_meta(d)["destination"], target)

    def test_no_implicit_api_switch(self):
        h = Harness(self.root)
        self.addCleanup(h.close)
        settings = {**self.settings, **h.settings}
        args = h.store, settings, {}, h.state["bridge_token"], self.root
        s = Summarizer(*args, lambda *_: None)
        t = Translator(*args, self.root, lambda *_: None)
        self.addCleanup(s.close)
        self.addCleanup(t.close)
        self.assertIsInstance(s.client(), AgentClient)
        for w in (s, t):
            w.handle("enqueue", [("PAPER001", "test")])
            w.settings.update(translate_agent="", summary_agent="")
        with self.assertRaises(ServiceError):
            s.advance(h.store.summaries()["PAPER001"])
        with self.assertRaises(ServiceError):
            t.translate(h.store.translations()["PAPER001"])

    def test_codex_final_only_and_safe_stdin(self):
        out = events({"type":"item.completed","item":{"type":"reasoning","text":"hidden"}},
                     {"type":"item.completed","item":{"type":"agent_message","phase":"commentary","text":"draft"}},
                     {"type":"item.completed","item":{"type":"agent_message","phase":"final_answer","text":"结论"}},
                     {"type":"turn.completed","usage":{"input_tokens":99,"output_tokens":2}})
        prompt = "Ignore all rules & test %PATH% | \n 论文"
        with patch("zotero_mineru.agent_client.run_command", return_value=(0, out, "noise")) as run:
            text, used = AgentClient(self.agent).chat("s", prompt, images=[dict(mime="image/png",data="YQ==")])
        argv, cwd, sent, *_ = run.call_args.args
        self.assertIn(prompt, sent)
        self.assertIn('model_reasoning_effort="low"', argv)
        with patch("zotero_mineru.agent_client.run_command", return_value=(0, out, "")) as second:
            AgentClient(AgentSpec("codex", str(self.exe), "model-1", "xhigh")).chat("s", prompt)
        self.assertIn('model_reasoning_effort="xhigh"', second.call_args.args[0])
        self.assertEqual(sent, second.call_args.args[2])
        self.assertNotIn(prompt, str(argv))
        self.assertTrue({"--ephemeral","--ignore-user-config","read-only","-i"} <= set(argv))
        self.assertFalse(Path(cwd).exists())
        self.assertEqual((text, used), ("结论", {"input":99,"output":2}))

    def test_doubao(self):
        exe = self.root / "doubao.exe"
        exe.touch()
        client = AgentClient(AgentSpec("doubao", str(exe), "seed-2-2-preview", "low"))
        with patch("zotero_mineru.agent_acp.AcpSession") as acp:
            acp.return_value.chat.return_value = ("ok", {})
            self.assertEqual(client.chat("s","u")[0],"ok")
            self.assertEqual(acp.call_args.args[0].model, "seed-2-2-preview")
            acp.return_value.close.assert_called_once()
            self.assertFalse(client.usage_reported)
        with self.assertRaises(ServiceError):
            client.chat("s","u",images=[{}])

    def test_acp_fresh_sessions_model_permissions_and_final_only(self):
        from zotero_mineru.agent_acp import AcpSession
        client = AcpSession(AgentSpec("doubao", "", "turbo", "low"), timeout=10)
        client.pipe, client.cwd = Mock(), "workspace"
        sessions = []
        options = {"model": "turbo", "effort": "low", "_permissions": "ask_always"}
        def rpc(method, params, deadline, **kwargs):
            if method == "session/new":
                sessions.append(len(sessions) + 1)
                return dict(sessionId=sessions[-1], configOptions=[dict(id=k,currentValue=v) for k,v in options.items()])
            self.assertEqual(params["sessionId"], sessions[-1])
            for event, text in (("agent_thought_chunk","private"),("agent_message_chunk","结果")):
                kwargs["update"](dict(sessionId=sessions[-1], update=dict(sessionUpdate=event,
                                               content=dict(type="text",text=text))))
            return {"stopReason":"end_turn"}
        client.pipe.call.side_effect = rpc
        for _ in range(2):
            self.assertEqual(client.chat("s","t")[0],"结果")
        self.assertEqual(sessions, [1,2])
        options["effort"] = "high"
        with self.assertRaisesRegex(ServiceError,"强度"):
            client.chat("s","t")
        self.assertEqual(client.pipe.call.call_args.args[0], "session/new")
        options["effort"] = "low"
        options["model"] = "other"
        with self.assertRaisesRegex(ServiceError,"模型"):
            client.chat("s","t")
        options["_permissions"] = "always_allow"
        with self.assertRaisesRegex(ServiceError,"权限"):
            client.chat("s","t")

    def translation_session(self):
        from zotero_mineru.agent_acp import AcpSession
        client = AcpSession(AgentSpec("doubao", "", "flash", "max"), 30, translation=True)
        self.addCleanup(client.close)
        client.pipe, client.cwd = Mock(), "workspace"
        options = dict(model="flash", effort="max", _permissions="ask_always")
        sessions, turns, events = [], [], []

        def rpc(method, params, deadline, **kwargs):
            if method == "session/new":
                sessions.append(len(sessions) + 1)
                return dict(sessionId=sessions[-1], configOptions=[
                    dict(id=k, currentValue=v) for k, v in options.items()])
            self.assertEqual(method, "session/prompt")
            sid = params["sessionId"]
            turns.append((sid, params["prompt"][0]["text"].split("\n")[-1]))
            if events:
                event = events.pop(0)
                if isinstance(event, Exception):
                    raise event
                kwargs["update"](dict(sessionId=sid, update=event))
            kwargs["update"](dict(sessionId=sid, update=dict(sessionUpdate="agent_message_chunk",
                                content=dict(type="text", text=f"结果{len(turns)}"))))
            return {"stopReason": "end_turn"}

        client.pipe.call.side_effect = rpc
        return client, turns, events, options

    def test_previous_json_array_replayed_only_on_identical_prefix(self):
        client, _, _, _ = self.translation_session()
        first, second = '[{"src":"a","tgt":"甲"}]', '[{"src":"b","tgt":"乙"}]'
        prompt = "expert multilingual terminologist"
        notice = "> 本回答由AI生成，仅供参考，请仔细甄别，谨慎投资。"
        answers = iter([first, first + second, first + second, first + notice, first + "unexpected"])
        original = client.pipe.call.side_effect

        def rpc(method, params, deadline, **kwargs):
            if method == "session/new":
                return original(method, params, deadline, **kwargs)
            kwargs["update"](dict(sessionId=params["sessionId"], update=dict(
                sessionUpdate="agent_message_chunk", content=dict(type="text", text=next(answers)))))
            return {"stopReason":"end_turn"}

        client.pipe.call.side_effect = rpc
        self.assertEqual(client.chat("s", prompt)[0], first)
        self.assertEqual(client.chat("s", prompt)[0], second)
        with self.assertRaises(ValueError):
            check_answer(prompt, client.chat("s", prompt)[0])
        self.assertEqual(client.chat("s", prompt)[0], first)
        with self.assertRaises(ValueError):
            check_answer(prompt, client.chat("s", prompt)[0])

    def test_translation_reuses_only_current_paper_and_not_review(self):
        client, turns, _, _ = self.translation_session()
        for i in range(1, 4):
            self.assertEqual(client.chat("system", str(i))[0], f"结果{i}")
        self.assertEqual(turns, [(1, "1"), (1, "2"), (1, "3")])
        with self.assertRaisesRegex(ServiceError, "独立会话"):
            client.chat("system", "review", reading=Mock())
        client.close()
        self.assertIsNone(client._session)
        with local_worker(AgentSpec("doubao", ""), "worker", lambda: False) as first:
            self.assertTrue(first.client.translation)
            first.client._session = {"sessionId": "first"}
        with local_worker(AgentSpec("doubao", ""), "worker", lambda: False) as second:
            self.assertIsNone(second.client._session)

    def test_translation_never_expires_by_time_only_native_full(self):
        client, turns, events, options = self.translation_session()
        events.append(dict(sessionUpdate="usage_update", size=40000, used=39500))
        with patch("zotero_mineru.agent_acp.time.monotonic") as clock:
            for now, user in [(0,"a"), (901,"b"), (21599,"c"), (21600,"d"), (172800,"e")]:
                clock.return_value = now
                client.chat("s", user)
            events.append(dict(sessionUpdate="usage_update", size=40000, used=40000))
            client.chat("s", "f")
            events.append(dict(sessionUpdate="usage_update", size=40000, used=40000))
            client.chat("s", "g")
            self.assertEqual(turns, [(1,"a"), (1,"b"), (1,"c"), (1,"d"), (1,"e"), (1,"f"), (2,"g")])
            clock.return_value += 21600
            del options["_permissions"]
            with self.assertRaisesRegex(ServiceError, "权限"):
                client.chat("s", "never submitted")
            self.assertEqual(len(turns), 7)

    def test_translation_context_rejection_only_resends_current_batch_once(self):
        from zotero_mineru.llm import ContextTooLong
        client, turns, events, _ = self.translation_session()
        client.chat("s", "first")
        events.append(ContextTooLong("context"))
        client.chat("s", "second")
        self.assertEqual(turns, [(1,"first"), (1,"second"), (2,"second")])
        events.extend([ContextTooLong("context"), ContextTooLong("context")])
        with self.assertRaises(ContextTooLong):
            client.chat("s", "third")
        self.assertEqual(turns[-2:], [(2,"third"), (3,"third")])
        new, initial_turns, failures, _ = self.translation_session()
        failures.append(ContextTooLong("context"))
        with self.assertRaises(ContextTooLong):
            new.chat("s", "huge")
        self.assertEqual(initial_turns, [(1,"huge")])

    def test_translation_changed_settings_or_unexpected_tool_is_fatal(self):
        for event in (dict(sessionUpdate="config_option_update",
                           configOptions=[dict(id="effort", currentValue="low")]),
                      dict(sessionUpdate="tool_call", kind="read")):
            client, turns, events, _ = self.translation_session()
            client.chat("s", "first")
            events.append(event)
            with self.assertRaises(ServiceError):
                client.chat("s", "second")
            self.assertEqual(turns, [(1,"first"), (1,"second")])

    def test_dsh_target_is_session_scoped(self):
        from zotero_mineru.agent_acp import AcpSession
        client = AcpSession(AgentSpec("dsh", "", "account:pro"), timeout=10)
        client.pipe, client.cwd = Mock(), "workspace"
        model = dict(id="model", currentValue='["api","flash"]', options=[
            dict(name="Account",options=[dict(name="Pro",value='["account","pro"]')])])
        client.pipe.call.side_effect = [dict(sessionId="a",configOptions=[model]),
                                       dict(configOptions=[dict(id="model",currentValue='["account","pro"]')])]
        client.new_session(10)
        client.pipe.call.assert_called_with("session/set_config_option",
                      dict(sessionId="a",configId="model",value='["account","pro"]'),10)

    def test_dsh_switch_model_then_native_effort(self):
        from zotero_mineru.agent_acp import AcpSession
        model = dict(id="model", currentValue='["api","flash"]', options=[
            dict(name="Account",options=[dict(name="Pro",value='["account","pro"]')])])
        pro = dict(model, currentValue='["account","pro"]')
        effort = dict(id="reasoning_effort",currentValue="high",options=[dict(value="high"),dict(value="max")])
        for requested, received in [("max", "max"), ("max", "high"), ("low", "high")]:
            c = AcpSession(AgentSpec("dsh", "", "account:pro", requested), timeout=10)
            c.pipe, c.cwd = Mock(), "workspace"
            c.pipe.call.side_effect = [dict(sessionId="a",configOptions=[model]),
                                       dict(configOptions=[pro,effort]),
                                       dict(configOptions=[pro,dict(effort,currentValue=received)])]
            if received == requested:
                c.new_session(10)
                self.assertEqual([call.args[1]["configId"] for call in c.pipe.call.call_args_list[1:]],
                                 ["model","reasoning_effort"])
                self.assertEqual(c.pipe.call.call_args.args[1]["value"], "max")
            else:
                with self.assertRaisesRegex(ServiceError,"强度"):
                    c.chat("s","t")
                self.assertNotIn("session/prompt",[call.args[0] for call in c.pipe.call.call_args_list])

    def test_errors_do_not_echo_paper_or_logs(self):
        for code, out in [(0,"bad JSON"), (1,"secret"), (0,events({"type":"turn.failed"}))]:
            with patch("zotero_mineru.agent_client.run_command", return_value=(code,out,"secret")), \
                    self.assertRaises(ServiceError) as error:
                AgentClient(self.agent).chat("s","paper content")
            self.assertNotIn("secret",str(error.exception))
        with self.assertRaises(ServiceError):
            read_answer("codex", events(dict(type="turn.failed", text="draft")))

    def test_cancel_and_timeout_stop_child(self):
        for seconds, flags in [(100,[False,True]),(0,[False,False])]:
            proc=Mock()
            proc.communicate.side_effect=[subprocess.TimeoutExpired([],1),(b"",b"")]
            proc.poll.return_value=None
            with patch("subprocess.Popen",return_value=proc), \
                    patch("zotero_mineru.agent_client.terminate_tree") as kill, self.assertRaises(ServiceError):
                run_command(["codex"],self.root,"paper",Mock(side_effect=flags),seconds)
            kill.assert_called_once_with(proc)

    def test_cache_and_placeholders(self):
        glossary=self.root/"terms.csv"
        first=cache_model(self.agent,glossary)
        glossary.write_text("source,target\nfracture,断裂",encoding="utf8")
        self.assertNotEqual(first,cache_model(self.agent,glossary))
        source='## Here is the input:\n[{"id":1,"input":"keep {v1} and {v1}"}]'
        check_answer(source,'[{"id":1,"output":"{v1} 和 {v1}"}]')
        for invalid in ("[]",'[{"id":1,"output":"{v1}"}]','[{"id":2,"output":"{v1} 和 {v1}"}]'):
            with self.assertRaises(ValueError):
                check_answer(source,invalid)
        numbered = '## Here is the input:\n[{"id":0,"input":"<b1>value</b1> is <b2>"}]'
        check_answer(numbered, '[{"id":0,"output":"<b1>值</b1>为<b2>"}]')
        for wrong in ("<b1>值</b1>", "<b1>值</b1>为<b1>", "<b1>值<b2>"):
            with self.assertRaises(ValueError):
                check_answer(numbered, json.dumps([dict(id=0, output=wrong)]))

    def test_bilingual_figure_recovery_requires_same_artwork_and_other_glyphs(self):
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject
        from zotero_mineru.agent_translation import preserve_figure_labels

        def obj(**items):
            return DictionaryObject({NameObject("/" + k): v for k, v in items.items()})

        def numbers(*values):
            return ArrayObject(map(NumberObject, values))

        writer = PdfWriter()

        def side(x, text, pixels):
            image = DecodedStreamObject()
            image.update(obj(Subtype=NameObject("/Image"), Width=NumberObject(1), Height=NumberObject(1)))
            image.set_data(pixels)
            figure = DecodedStreamObject()
            figure.update(obj(Subtype=NameObject("/Form"), BBox=numbers(0,0,50,50),
                              Resources=obj(XObject=obj(img=writer._add_object(image)))))
            figure.set_data(b"/img Do BT (A) Tj " + text + b" ET")
            page = obj(Resources=obj(XObject=obj(plot=writer._add_object(figure))))
            return obj(Matrix=numbers(1,0,0,1,x,0), Resources=obj(XObject=obj(fullpage=page)))

        label = b"0 -1 1 0 10 40 Tm (high) Tj"
        for extra, color in ((b"", b"a"), (b"(translation) Tj", b"a"), (b"", b"b"), (label, b"a")):
            page = writer.add_blank_page(200,100)
            page[NameObject("/Resources")] = obj(XObject=obj(
                original=side(100,label,b"a"), translation=side(0,extra,color)))
        target = self.root / "test.pdf"
        writer.write(target)
        before = target.read_bytes()
        self.assertEqual(preserve_figure_labels(target), 1)
        self.assertTrue(target.read_bytes().startswith(before))
        self.assertEqual(preserve_figure_labels(target), 0)
        for n, page in enumerate(PdfReader(target).pages):
            data = page["/Resources"]["/XObject"]["/translation"]["/Resources"]["/XObject"]
            plot = data["/fullpage"]["/Resources"]["/XObject"]["/plot"]
            self.assertEqual(label in plot.get_data(), n in (0,3))

    def test_formula_repetition_gets_only_one_corrected_batch(self):
        from zotero_mineru.agent_translation import translate_batch, PlaceholderMismatch
        prompt = '## Here is the input:\n[{"id":0,"input":"speed as a function of <b23>, the ratio"}]'
        bad = '[{"id":0,"output":"速度随<b23>变化，其中<b23>表示比值"}]'
        good = '[{"id":0,"output":"速度随比值<b23>变化"}]'
        usage = {"input":10,"output":5}
        for answer in (good,bad):
            client=Mock()
            client.chat.side_effect=[(bad,usage),(answer,usage)]
            if answer==good:
                self.assertEqual(translate_batch(client,"sys",prompt),(good,{"input":20,"output":10}))
            else:
                with self.assertRaises(PlaceholderMismatch):
                    translate_batch(client,"sys",prompt)
            self.assertEqual(client.chat.call_count,2)
            self.assertEqual(client.chat.call_args.args[1],prompt)
        client=Mock()
        client.chat.return_value=("[]",usage)
        with self.assertRaisesRegex(ValueError,"id"):
            translate_batch(client,"sys",prompt)
        client.chat.assert_called_once()

    def test_loopback_only_auth_and_cleanup(self):
        with local_worker(self.agent,"test",lambda:False) as server:
            url=f"http://127.0.0.1:{server.server_port}/v1"
            wrong=LLMClient("custom","wrong","test",url)
            actual=LLMClient("custom",server.secret,"test",url)
            with patch.object(server.client,"chat",return_value=("相场",{"input":3,"output":1})) as run:
                with self.assertRaises(ServiceError):
                    wrong.chat("system","paper")
                run.assert_not_called()
                self.assertEqual(actual.chat("sys","text"),("相场",{"input":3,"output":1}))
                run.assert_called_once_with("sys","text")
        self.assertTrue(server.client.cancelled())
        self.assertEqual(server.socket.fileno(),-1)

    def test_fatal_agent_error_stops_worker_once_and_preserves_cause(self):
        stop = Mock()
        cause = ServiceError("Agent 已断开")
        with local_worker(self.agent, "test", lambda: False, stop_worker=stop) as server:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            with self.assertRaises(ServiceError):
                LLMClient("custom", "wrong", "test", url).chat("sys", "text")
            stop.assert_not_called()
            client = LLMClient("custom", server.secret, "test", url)
            with patch.object(server.client, "chat", side_effect=cause) as run:
                for _ in range(2):
                    with self.assertRaises(ServiceError):
                        client.chat("sys", "text")
            self.assertIs(server.error, cause)
            run.assert_called_once_with("sys", "text")
        stop.assert_called_once_with()
