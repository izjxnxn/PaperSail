"""Offline contract checks for Qianwen Chat Completions in Beijing."""
import json
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from zotero_mineru import qwen
from zotero_mineru.clients import ServiceError
from zotero_mineru.config import DEFAULTS
from zotero_mineru.llm import PROVIDERS, LLMClient, effort_args, translation_effort
from zotero_mineru.studio_translate import client_for
from zotero_mineru.summarizer import request_meta
from zotero_mineru.translation import effort_requires_upgrade, translation_destination


def event(**data):
    return b"data: " + json.dumps(data, ensure_ascii=False).encode()


def stream(answer="回答", finish="stop"):
    return [b": keepalive", b"", event(choices=[{"delta": {"reasoning_content": "private"}}]),
            event(choices=[{"delta": {"content": answer[:1]}}]),
            event(choices=[{"delta": {"content": answer[1:]}, "finish_reason": finish}]),
            event(choices=[], usage={"prompt_tokens": 18, "completion_tokens": 10,
                                    "completion_tokens_details": {"reasoning_tokens": 8}}), b"data: [DONE]"]


class QwenTests(unittest.TestCase):
    def test_beijing_wire_format_streaming_and_continuation(self):
        c = LLMClient("qianwen", "test", "", qwen.BEIJING + "/chat/completions/", reasoning_effort="medium")
        with patch.object(c.session, "post") as send:
            response = send.return_value.__enter__.return_value
            response.iter_lines.side_effect = [stream("前一段", "length"), stream("后一段")]
            self.assertEqual(c.chat("系统", "论文"), ("前一段后一段", {"input": 36, "output": 20}))
        self.assertEqual(c.reasoning_tokens, 16)
        self.assertEqual(send.call_args.args[0], "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions")
        self.assertEqual(send.call_args.kwargs["headers"]["Authorization"], "Bearer test")
        self.assertTrue(send.call_args.kwargs["stream"])
        body = send.call_args.kwargs["json"]
        self.assertTrue(body["stream"] and body["stream_options"]["include_usage"])
        self.assertEqual(body["model"], "qwen3.8-flash")
        self.assertEqual(body["max_completion_tokens"], 131072)
        self.assertEqual(body["reasoning_effort"], "medium")
        self.assertFalse({"max_tokens", "temperature", "enable_thinking", "thinking_budget"} & body.keys())
        self.assertEqual(body["messages"][-2], {"role": "assistant", "content": "前一段"})
        self.assertNotIn("private", str(body))

    def test_each_text_preset_and_snapshot(self):
        models = PROVIDERS["qianwen"][3]
        self.assertGreaterEqual(len(models), 25)
        for name in [*models, *qwen.SNAPSHOTS]:
            self.assertNotRegex(name, "omni|image|video|ocr|-vl-|audio|qwen-mt")
            info = qwen.profile("qianwen", name)
            for effort in qwen.EFFORTS.get(info.group, {"": ""}):
                with self.subTest(model=name, effort=effort):
                    c = LLMClient("qianwen", "test", name, reasoning_effort=effort)
                    self.assertIn(name, c.display)
                    with patch.object(c, "_post", return_value={"choices": [{"message": {"content": "ok"}}]}) as send:
                        c.chat("s", "u", max_tokens=999999)
                    body = send.call_args.args[1]
                    self.assertEqual(body["model"], name)
                    self.assertEqual(body.get("max_tokens", body.get("max_completion_tokens")), info.limit(effort))
                    self.assertNotIn("thinking_budget", body)
                    self.assertNotIn("thinking", body)
                    if effort in ("enabled", "none"):
                        self.assertIs(body["enable_thinking"], effort == "enabled")
                        self.assertNotIn("reasoning_effort", body)
                    else:
                        self.assertNotIn("enable_thinking", body)
                        self.assertEqual(body.get("reasoning_effort"), effort or None)
        self.assertFalse(LLMClient("qianwen", "test", "qwen3.7-max").sees_images)
        self.assertIsNone(qwen.profile("qwen", "qwen-plus"))
        self.assertIsNone(qwen.profile("qianwen", "qwen-unlisted"))
        self.assertEqual(translation_effort({}, "qianwen", "qwen3.8-2.4t-a95b"), "")

    def test_invalid_settings_and_stream_errors_are_not_accepted(self):
        for model, effort in [("qwen3.8-flash", "high"), ("qwen4-max", "medium"),
                              ("qwen3.8-2.4t-a95b", "none"), ("qwen-long", "low"), ("qwen-mt-flash", "")]:
            with self.assertRaises(ServiceError):
                LLMClient("qianwen", "test", model, reasoning_effort=effort)
        with self.assertRaisesRegex(ServiceError, "Token Plan"):
            LLMClient("qianwen", "sk-sp-test", "")
        c = LLMClient("qianwen", "test-key", "")
        for lines in [stream()[:-1], stream(finish="content_filter"), stream(finish=None),
                      [b"data: malformed"], [event(error={"message": "test-key"})]]:
            with patch.object(c.session, "post") as send:
                send.return_value.__enter__.return_value.iter_lines.return_value = lines
                with self.assertRaises(ServiceError) as error:
                    c.chat("s", "u")
                self.assertNotIn("test-key", str(error.exception))
                self.assertEqual(send.call_count, 1)
        with patch.object(c.session, "post") as send:
            response = send.return_value.__enter__.return_value
            response.ok, response.status_code = False, 401
            response.json.return_value = {"error": {"message": "test-key"}}
            with self.assertRaisesRegex(ServiceError, "北京区") as error:
                c.chat("s", "u")
            self.assertTrue(error.exception.auth)
            self.assertNotIn("test-key", str(error.exception))

    def test_summary_review_translation_and_managed_worker(self):
        s = dict(DEFAULTS, llm_provider="qianwen", llm_models={"qianwen": "qwen3.8-flash"}, llm_bases={},
                 summary_qwen38_effort="medium", research_provider="qianwen", research_model="qwen4-max",
                 research_qwen4_effort="high")
        self.assertEqual(effort_args(s, "qianwen"), {"reasoning_effort": "medium"})
        self.assertEqual(effort_args(s, "qianwen", "research"), {"reasoning_effort": "high"})
        changed = dict(s, translate_qwen38_effort="low")
        self.assertEqual(request_meta(s), request_meta(changed))
        self.assertNotEqual(translation_destination(s), translation_destination(changed))
        c = client_for(SimpleNamespace(data=s, llm_keys={"qianwen": "test"}), threading.Event())
        with patch.object(c, "_post", return_value={"choices": [{"message": {"content": "译文"}}]}) as send:
            c.chat("s", "u", max_tokens=8192)
        self.assertIs(send.call_args.args[1]["enable_thinking"], False)
        self.assertEqual(send.call_args.args[1]["max_completion_tokens"], 8192)
        for version, required in (("2.10.4", True), ("2.10.5", False)):
            exe = Path("engines") / version / "BabelDocWorker" / "BabelDocWorker.exe"
            with patch("zotero_mineru.translation.installed_worker", return_value=exe):
                self.assertEqual(effort_requires_upgrade([str(exe)], s), required)
