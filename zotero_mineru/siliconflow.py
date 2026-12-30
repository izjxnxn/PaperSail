"""SiliconFlow text chat presets. The account's /models response is authoritative.

https://api-docs.siliconflow.cn/docs/api/models-get
https://api-docs.siliconflow.cn/docs/api/chat-completions-post
"""
import re


BASE = "https://api.siliconflow.cn/v1"
MODELS = [
    "deepseek-ai/DeepSeek-V3.2", "Qwen/Qwen3-235B-A22B-Instruct-2507",
    "deepseek-ai/DeepSeek-V4.1-Flash", "deepseek-ai/DeepSeek-V4-Flash", "deepseek-ai/DeepSeek-V4-Pro",
    "Pro/deepseek-ai/DeepSeek-V3.2", "Qwen/Qwen3.8-27B", "Qwen/Qwen3.6-27B", "Qwen/Qwen3.6-35B-A3B",
    "Qwen/Qwen3.5-35B-A3B", "zai-org/GLM-5.3-Flash", "zai-org/GLM-5.3", "zai-org/GLM-5.2",
    "Pro/zai-org/GLM-5.1", "moonshotai/Kimi-K2.7-Code", "Pro/moonshotai/Kimi-K2.6",
    "tencent/Hy4.1-flash", "meituan-longcat/LongCat-2.0", "XingChenAGI/Xing4.1-Preview",
]
EFFORTS = {
    "sf_level": {"": "服务默认", "none": "关闭思考", "high": "高", "max": "最高"},
    "sf_switch": {"": "服务默认", "none": "关闭思考", "enabled": "开启思考"},
}
# The API reference lists specific IDs for reasoning_effort. Pro/ is significant.
LEVEL = {"Pro/deepseek-ai/DeepSeek-V4", "deepseek-ai/DeepSeek-V4-Flash", "Pro/zai-org/GLM-5.2"}
SWITCH = {
    "deepseek-ai/DeepSeek-V3.2", "Pro/deepseek-ai/DeepSeek-V3.2",
    "deepseek-ai/DeepSeek-V4.1-Flash", "deepseek-ai/DeepSeek-V4-Pro",
    "Qwen/Qwen3.8-27B", "Qwen/Qwen3.6-27B", "Qwen/Qwen3.6-35B-A3B", "Qwen/Qwen3.5-35B-A3B",
}
TEXT_ONLY = {"deepseek-ai/DeepSeek-V3.2", "Pro/deepseek-ai/DeepSeek-V3.2",
             "deepseek-ai/DeepSeek-V4-Pro", "deepseek-ai/DeepSeek-V4-Flash",
             "Qwen/Qwen3-235B-A22B-Instruct-2507"}
NON_CHAT = re.compile(r"(?:^|[-/_.])(?:omni|vl|vlm|vision|ocr|image|video|audio|asr|tts|embedding|reranker)(?:[-/_.]|$)", re.I)


def text_chat(row):
    # The standard list response only includes an ID. Honor type metadata if present.
    return (row.get("id") and row.get("type", "text") == "text" and row.get("sub_type", "chat") == "chat"
            and not NON_CHAT.search(row["id"]))


def group(model):
    name = (model or "").strip() or MODELS[0]
    if name in LEVEL:
        return "sf_level"
    return "sf_switch" if name in SWITCH else ""


def parameters(effort):
    if not effort:
        return {}
    if effort in ("enabled", "none"):
        return {"enable_thinking": effort == "enabled"}
    return {"enable_thinking": True, "reasoning_effort": effort}
