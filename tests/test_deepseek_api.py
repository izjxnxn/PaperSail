"""Chat Completions contract for the two official DeepSeek models."""
import unittest
from unittest.mock import patch

from zotero_mineru.clients import ServiceError
from zotero_mineru.llm import LLMClient, PROVIDERS, effort_args, translation_client


class DeepSeekContractTests(unittest.TestCase):
    def test_endpoint_model_list_bearer_and_output_usage(self):
        self.assertEqual(PROVIDERS["deepseek"][3], ["deepseek-flash", "deepseek-v4-pro"])
        client = LLMClient("deepseek", "test", "", "https://api.deepseek.com/chat/completions/",
                           deepseek_effort="max")
        with patch.object(client.session, "get") as get:
            get.return_value.json.return_value = {"data": [
                {"id": "deepseek-v4-pro", "input_modalities": ["text"]},
                {"id": "deepseek-flash", "input_modalities": ["text", "image"]}]}
            self.assertEqual(client.models(), ["deepseek-flash", "deepseek-v4-pro"])
            self.assertEqual(get.call_args.args[0], "https://api.deepseek.com/models")
        with patch.object(client.session, "post") as post:
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": "回答", "reasoning_content": "private"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 25, "completion_tokens": 12, "prompt_cache_hit_tokens": 9,
                          "prompt_cache_miss_tokens": 16, "completion_tokens_details": {"reasoning_tokens": 6}}}
            self.assertEqual(client.chat("s", "u"), ("回答", {"input": 25, "output": 12}))
            self.assertEqual(post.call_args.args[0], "https://api.deepseek.com/chat/completions")
            self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test")
            body = post.call_args.kwargs["json"]
            self.assertEqual(body["max_tokens"], 131072)
            self.assertNotIn("temperature", body)
            self.assertNotIn("max_completion_tokens", body)
            self.assertEqual((client.cached_tokens, client.reasoning_tokens), (9, 6))
            client.chat("s", "u", max_tokens=500000)
            self.assertEqual(post.call_args.kwargs["json"]["max_tokens"], 393216)

    def test_tasks_and_modes(self):
        s = dict(summary_deepseek_effort="high", research_deepseek_effort="low", translate_deepseek_effort="none")
        for model in ("deepseek-flash", "deepseek-v4-pro"):
            for task, level in (("summary", "high"), ("research", "low"), ("translate", "none"),
                                ("summary", "max"), ("summary", "")):
                settings = dict(s, **{f"{task}_deepseek_effort": level})
                if task == "translate":
                    client = translation_client(settings, "deepseek", "test", model, "")
                else:
                    client = LLMClient("deepseek", "test", model, **effort_args(settings, "deepseek", task))
                self.assertEqual(client.sees_images, model == "deepseek-flash")
                with patch.object(client, "_post", return_value={"choices": [
                        {"finish_reason": "stop", "message": {"content": "ok"}}]}) as post:
                    client.chat("s", "u", max_tokens=8192)
                body = post.call_args.args[1]
                self.assertEqual(body["model"], model)
                self.assertEqual(body["max_tokens"], 8192)
                if level == "none":
                    self.assertEqual(body["thinking"], {"type": "disabled"})
                    self.assertNotIn("reasoning_effort", body)
                    self.assertIn("temperature", body)
                elif level:
                    self.assertEqual(body["thinking"], {"type": "enabled"})
                    self.assertEqual(body["reasoning_effort"], level)
                else:
                    self.assertFalse({"thinking", "reasoning_effort"} & body.keys())

    def test_interrupted_and_refused_completions_discard_partial_answer(self):
        client = LLMClient("deepseek", "test", "deepseek-flash")
        for reason in ("aborted", "insufficient_system_resource", "content_filter", "tool_calls", "stop"):
            message = {"content": "partial"}
            if reason == "stop":
                message["refusal"] = "refused"
            with patch.object(client, "_post", return_value={"choices": [
                    {"message": message, "finish_reason": reason}]}) as post:
                with self.assertRaises(ServiceError):
                    client.chat("s", "u")
                self.assertEqual(post.call_count, 1)

    def test_length_continuation_contains_answer_only(self):
        client = LLMClient("deepseek", "test", "deepseek-v4-pro")
        with patch.object(client, "_post", side_effect=[
                {"choices": [{"message": {"content": "first", "reasoning_content": "private"}, "finish_reason": "length"}]},
                {"choices": [{"message": {"content": "last"}, "finish_reason": "stop"}]}]) as post:
            self.assertEqual(client.chat("s", "u")[0], "firstlast")
        self.assertEqual(post.call_args.args[1]["messages"][-2], {"role": "assistant", "content": "first"})
