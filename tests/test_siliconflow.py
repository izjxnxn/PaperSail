"""SiliconFlow text chat, model discovery and translation options."""
from pathlib import Path
import unittest
from unittest.mock import patch

from zotero_mineru import siliconflow
from zotero_mineru.clients import ServiceError
from zotero_mineru.config import DEFAULTS
from zotero_mineru.llm import LLMClient, effort_args, translation_client
from zotero_mineru.translation import effort_requires_upgrade, translation_destination


class SiliconFlowTests(unittest.TestCase):
    def test_model_listing_sends_both_filters_and_preserves_ids(self):
        c = LLMClient("siliconflow", "test", "", "https://api.siliconflow.cn/v1/chat/completions/")
        with patch.object(c.session, "get") as get:
            get.return_value.json.return_value = {"data": [
                {"id": "Pro/zai-org/GLM-5.2"}, {"id": "zai-org/GLM-5.2"}, {"id": "zai-org/GLM-5.2"},
                {"id": "Qwen/Qwen3-VL-32B-Instruct"}, {"id": "Qwen/Qwen3.5-Omni-Plus"},
                {"id": "Qwen/Qwen-Image"}, {"id": "a", "type": "video"}, {"id": "b", "type": "audio"},
                {"id": "c", "type": "text", "sub_type": "reranker"},
                {"id": "d", "type": "text", "sub_type": "embedding"}]}
            self.assertEqual(c.models(), ["Pro/zai-org/GLM-5.2", "zai-org/GLM-5.2"])
            self.assertEqual(get.call_args.args[0], "https://api.siliconflow.cn/v1/models?type=text&sub_type=chat")
            self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer test")
        self.assertTrue(all(siliconflow.text_chat({"id": name}) for name in siliconflow.MODELS))

    def test_chat_contract_and_usage(self):
        model = "deepseek-ai/DeepSeek-V4-Flash"
        c = LLMClient("siliconflow", "test", model, reasoning_effort="max")
        with patch.object(c.session, "post") as post:
            post.return_value.json.return_value = {"choices": [{"finish_reason": "stop",
                "message": {"content": "正文", "reasoning_content": "private"}}], "usage": {
                "prompt_tokens": 35, "completion_tokens": 19, "completion_tokens_details": {"reasoning_tokens": 10}}}
            self.assertEqual(c.chat("系统", "摘要"), ("正文", {"input": 35, "output": 19}))
            self.assertEqual(c.reasoning_tokens, 10)
            self.assertEqual(post.call_args.args[0], "https://api.siliconflow.cn/v1/chat/completions")
            self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test")
            body = post.call_args.kwargs["json"]
            self.assertEqual(body["model"], model)
            self.assertIs(body["enable_thinking"], True)
            self.assertEqual(body["reasoning_effort"], "max")
            self.assertFalse(body.keys() & {"max_tokens", "max_completion_tokens", "thinking", "thinking_budget"})
            c.chat("系统", "摘要", max_tokens=16384)
            self.assertEqual(post.call_args.kwargs["json"]["max_tokens"], 16384)

    def test_model_specific_efforts_and_translation_worker(self):
        p, model = "siliconflow", "deepseek-ai/DeepSeek-V4-Flash"
        settings = dict(DEFAULTS, llm_provider=p, llm_models={p: model}, llm_bases={}, summary_sf_level_effort="max",
                        research_provider=p, research_model="Qwen/Qwen3.6-35B-A3B", research_sf_switch_effort="enabled")
        self.assertEqual(effort_args(settings, p), {"reasoning_effort": "max"})
        self.assertEqual(effort_args(settings, p, "research"), {"reasoning_effort": "enabled"})
        self.assertNotEqual(translation_destination(settings),
                            translation_destination(dict(settings, translate_sf_level_effort="high")))
        for name, expected in [(model, False), ("Qwen/Qwen3.6-35B-A3B", False),
                               ("Qwen/Qwen3-235B-A22B-Instruct-2507", None), ("vendor/new-text", None)]:
            c = translation_client(settings, p, "test", name, "")
            with patch.object(c, "_post", return_value={"choices": [{"message": {"content": "ok"}}]}) as post:
                c.chat("s", "u", max_tokens=8192)
            body = post.call_args.args[1]
            self.assertEqual(body.get("enable_thinking"), expected)
            self.assertNotIn("reasoning_effort", body)
            self.assertEqual(body["model"], name)
        for version, required in (("2.10.4", True), ("2.10.5", False)):
            exe = Path("engines") / version / "BabelDocWorker" / "BabelDocWorker.exe"
            with patch("zotero_mineru.translation.installed_worker", return_value=exe):
                self.assertEqual(effort_requires_upgrade([str(exe)], settings), required)

    def test_no_rewriting_model_or_silently_dropping_user_effort(self):
        with self.assertRaises(ServiceError):
            LLMClient("siliconflow", "test", "zai-org/GLM-5.2", reasoning_effort="max")
        c = LLMClient("siliconflow", "private-key", "Pro/zai-org/GLM-5.2", reasoning_effort="high")
        for status in (400, 401, 403, 404):
            with patch.object(c.session, "post") as post:
                post.return_value.ok, post.return_value.status_code = False, status
                post.return_value.json.return_value = {"code": 20012, "message": "reasoning_effort private-key"}
                with self.assertRaises(ServiceError) as error:
                    c.chat("s", "u")
                self.assertEqual(post.call_count, 1)
                self.assertEqual(post.call_args.kwargs["json"]["model"], "Pro/zai-org/GLM-5.2")
                self.assertNotIn("private-key", str(error.exception))
                if status == 403:
                    self.assertIn("实名认证", str(error.exception))
