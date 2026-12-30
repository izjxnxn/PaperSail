"""Offline checks for both Kimi K3.2 Flash API entry points."""
from pathlib import Path
import unittest
from unittest.mock import patch

from zotero_mineru.clients import ServiceError
from zotero_mineru.config import DEFAULTS
from zotero_mineru.llm import LLMClient, effort_args, translation_client, KIMI_EFFORTS
from zotero_mineru.summarizer import request_meta
from zotero_mineru.translation import translation_destination, translation_display, effort_requires_upgrade


MODEL = "kimi-k3.2-flash"


def response(text, finish="stop"):
    message = {"role": "assistant", "content": text, "reasoning_content": "private"}
    return {"choices": [{"message": message, "finish_reason": finish}],
            "usage": {"completion_tokens_details": {"reasoning_tokens": 3}}}


class KimiTests(unittest.TestCase):
    def setUp(self):
        self.settings = dict(DEFAULTS, llm_provider="moonshot", llm_models={"moonshot": MODEL}, llm_bases={})

    def check_request(self, client, expected):
        with patch.object(client, "_post", return_value=response("paper")) as post:
            self.assertEqual(client.chat("system", "source", max_tokens=8192, temperature=0)[0], "paper")
        self.assertEqual(client.base, "https://api.moonshot.cn/v1")
        path, body = post.call_args.args
        self.assertEqual(path, "/chat/completions")
        self.assertEqual(body["model"], MODEL)
        self.assertEqual(body["reasoning_effort"], expected)
        self.assertEqual(body["max_completion_tokens"], 8192)
        self.assertFalse(set(body) & {"temperature", "top_p", "n", "presence_penalty",
                                      "frequency_penalty", "thinking", "max_tokens"})
        self.assertEqual(client.reasoning_tokens, 3)

    def test_default_and_upgraded_config(self):
        for settings in (self.settings, {}):
            self.check_request(translation_client(settings, "moonshot", "test", "", ""), "low")
            self.check_request(LLMClient("moonshot", "test", "", **effort_args(settings, "moonshot")), "high")

    def test_all_levels_with_native_or_compatible_api(self):
        levels = ["low", "medium", "high", "xhigh", "max"]
        self.assertEqual(list(KIMI_EFFORTS["moonshot"]), levels)
        for provider in ("moonshot", "custom"):
            for i, level in enumerate(levels):
                other = levels[i-1]
                settings = dict(self.settings, llm_provider=provider, llm_models={provider: MODEL},
                                translate_moonshot_effort=level, summary_moonshot_effort=other)
                base = "https://api.moonshot.cn/v1"
                self.check_request(translation_client(settings, provider, "test", MODEL, base), level)
                self.check_request(LLMClient(provider, "test", MODEL, base, **effort_args(settings, provider)), other)

    def test_membership_route_and_errors(self):
        provider, model = "kimi_code", "k3.2-flash"
        s = dict(self.settings, llm_provider=provider, llm_models={provider:model})
        for client, effort in ((translation_client(s, provider, "member-key", model, ""), "low"),
                               (LLMClient(provider, "member-key", model, **effort_args(s, provider)), "high")):
            with patch.object(client.session, "post") as post:
                post.return_value.json.return_value = response("paper")
                client.chat("system", "paper")
                args, kwargs = post.call_args
                self.assertEqual(args[0], "https://api.kimi.com/coding/v1/chat/completions")
                self.assertTrue(kwargs["headers"]["User-Agent"].startswith("PaperSail/"))
                self.assertEqual(kwargs["headers"]["Authorization"], "Bearer member-key")
                self.assertEqual(kwargs["json"]["model"], model)
                self.assertEqual(kwargs["json"]["reasoning_effort"], effort)
                self.assertNotIn("temperature", kwargs["json"])
                post.return_value.ok = False
                post.return_value.status_code = 429
                post.return_value.json.return_value = {"error":{"message":"quota"}}
                with self.assertRaises(ServiceError) as error:
                    client.chat("system", "paper")
                self.assertEqual(error.exception.code, "kimi_code_limit")
                self.assertEqual(post.call_count, 2)
        with self.assertRaises(ServiceError):
            LLMClient(provider, "test", model, reasoning_effort="medium")
        with self.assertRaises(ServiceError):
            LLMClient(provider, "test", MODEL)
        with self.assertRaises(ServiceError):
            LLMClient(provider, "test", model, "https://api.moonshot.cn/v1")

    def test_task_identity_is_independent(self):
        base = self.settings
        self.assertIn("low", translation_display(base))
        other = dict(base, summary_moonshot_effort="medium")
        self.assertNotEqual(request_meta(base), request_meta(other))
        self.assertEqual(translation_destination(base), translation_destination(other))
        other = dict(base, translate_moonshot_effort="max")
        self.assertEqual(request_meta(base), request_meta(other))
        self.assertNotEqual(translation_destination(base), translation_destination(other))

    def test_continuation_keeps_full_turn_and_only_returns_paper(self):
        client = LLMClient("moonshot", "test", MODEL, reasoning_effort="high")
        replies = [response("part1", "length"), response("part2", "length"), response("part3")]
        with patch.object(client, "_post", side_effect=replies) as post:
            self.assertEqual(client.chat("system", "paper")[0], "part1part2part3")
        final = post.call_args.args[1]
        self.assertEqual(final["reasoning_effort"], "high")
        self.assertEqual(final["messages"][2::2], [r["choices"][0]["message"] for r in replies[:-1]])

    def test_invalid_or_rejected_effort_is_not_silently_ignored(self):
        with self.assertRaises(ServiceError):
            translation_client({"translate_moonshot_effort":"none"}, "moonshot", "test", MODEL, "")
        client = LLMClient("moonshot", "test", MODEL, reasoning_effort="xhigh")
        with patch.object(client, "_post", side_effect=ServiceError("HTTP 400 reasoning_effort")) as post:
            with self.assertRaises(ServiceError):
                client.chat("system", "paper")
        self.assertEqual(post.call_count, 1)

    def test_older_model_and_managed_worker(self):
        old = dict(self.settings, llm_models={"moonshot":"kimi-latest"})
        self.assertEqual(effort_args(old, "moonshot"), {})
        client = translation_client(old, "moonshot", "test", "kimi-latest", "")
        with patch.object(client, "_post", return_value=response("paper")) as post:
            client.chat("system", "paper")
        self.assertNotIn("reasoning_effort", post.call_args.args[1])
        for version, required in (("2.10.0", True), ("2.10.1", False)):
            exe = Path("engines") / version / "BabelDocWorker" / "BabelDocWorker.exe"
            with patch("zotero_mineru.translation.installed_worker", return_value=exe):
                self.assertEqual(effort_requires_upgrade([str(exe)], self.settings), required)
                self.assertFalse(effort_requires_upgrade([str(exe)], old))
