"""Offline checks for Volcengine Ark's Chat Completions API."""
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from zotero_mineru.clients import ServiceError
from zotero_mineru.config import DEFAULTS
from zotero_mineru.llm import LLMClient, effort_args, translation_client
from zotero_mineru.studio_translate import client_for
from zotero_mineru.summarizer import request_meta
from zotero_mineru.translation import effort_requires_upgrade, translation_destination


class ArkTests(unittest.TestCase):
    def setUp(self):
        self.settings = dict(DEFAULTS, llm_provider="ark", llm_models={"ark": "ep-test"}, llm_bases={})

    def test_vision_request_usage_and_private_reasoning(self):
        client = LLMClient("ark", "test", "", reasoning_effort="high")
        image = {"label": "[图 1]", "mime": "image/png", "data": "AA=="}
        with patch.object(client.session, "post") as post:
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": "正文", "reasoning_content": "private"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 9, "completion_tokens_details": {"reasoning_tokens": 7}}}
            self.assertEqual(client.chat("系统", "论文", images=[image]), ("正文", {"input": 20, "output": 9}))
        self.assertEqual(post.call_args.args[0], "https://ark.cn-beijing.volces.com/api/v3/chat/completions")
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["model"], "doubao-seed-2-2-turbo-261215")
        self.assertEqual(body["messages"][-1]["content"][-1]["image_url"]["url"], "data:image/png;base64,AA==")
        self.assertEqual(body["reasoning_effort"], "high")
        self.assertNotIn("thinking", body)
        self.assertEqual(client.reasoning_tokens, 7)

    def test_summary_research_and_studio_do_not_share_effort(self):
        s = dict(self.settings, summary_ark_effort="max", research_ark_effort="low", translate_ark_effort="none")
        self.assertEqual(effort_args(s, "ark"), {"reasoning_effort": "max"})
        self.assertEqual(effort_args(s, "ark", "research"), {"reasoning_effort": "low"})
        self.assertEqual(effort_args({}, "ark"), {})
        self.assertEqual(request_meta(s), request_meta(dict(s, translate_ark_effort="high")))
        self.assertNotEqual(request_meta(s), request_meta(dict(s, summary_ark_effort="high")))
        self.assertNotEqual(translation_destination(s), translation_destination(self.settings))
        client = client_for(SimpleNamespace(data=s, llm_keys={"ark": "test"}), threading.Event())
        with patch.object(client, "_post", return_value={"choices": [{"message": {"content": "译文"}}]}) as post:
            client.chat("translate", "paper")
        body = post.call_args.args[1]
        self.assertEqual(body["model"], "ep-test")
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertNotIn("reasoning_effort", body)

    def test_models_exclude_non_chat_domains(self):
        client = LLMClient("ark", "test", "ep-test")
        with patch.object(client.session, "get") as get:
            get.return_value.json.return_value = {"data": [
                {"id": "embed", "domain": "Embedding"}, {"id": "video", "domain": "VideoGeneration"},
                {"id": "image", "modalities": {"output_modalities": ["image"]}},
                {"id": "vision", "domain": "VLM"}, {"id": "llm", "domain": "LLM"}, {"id": "other"}]}
            self.assertEqual(client.models(), ["llm", "other", "vision"])
            self.assertEqual(get.call_args.args[0], "https://ark.cn-beijing.volces.com/api/v3/models")

    def test_explicit_errors_do_not_retry_or_leak_secrets(self):
        with self.assertRaises(ServiceError):
            LLMClient("ark", "", "ep-test")
        with self.assertRaises(ServiceError):
            translation_client({"translate_ark_effort": "invalid"}, "ark", "test", "ep-test", "")
        client = LLMClient("ark", "private-test-token", "ep-test", reasoning_effort="max")
        for status in (400, 401, 403, 404):
            with patch.object(client.session, "post") as post:
                post.return_value.ok = False
                post.return_value.status_code = status
                post.return_value.json.return_value = {"error": {"message": "reasoning_effort private-test-token"}}
                with self.assertRaises(ServiceError) as error:
                    client.chat("system", "user")
                self.assertNotIn("private-test-token", str(error.exception))
                self.assertEqual(error.exception.auth, status in (401, 403))
                self.assertEqual(post.call_count, 1)
        filtered = {"choices": [{"message": {"content": "partial"}, "finish_reason": "content_filter"}]}
        with patch.object(client, "_post", return_value=filtered):
            with self.assertRaisesRegex(ServiceError, "审核"):
                client.chat("system", "user")

    def test_worker_version_check_applies_even_with_default_effort(self):
        for version, required in (("2.10.3", True), ("2.10.4", False)):
            exe = Path("engines") / version / "BabelDocWorker" / "BabelDocWorker.exe"
            with patch("zotero_mineru.translation.installed_worker", return_value=exe):
                self.assertEqual(effort_requires_upgrade([str(exe)], self.settings), required)
                self.assertFalse(effort_requires_upgrade([str(exe)], dict(self.settings, translate_agent="codex")))
