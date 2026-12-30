"""Qianwen Beijing Chat Completions presets, shared by the app and BabelDocWorker.

Sources: https://platform.qianwenai.com/docs/models/model-list
https://platform.qianwenai.com/docs/api-reference/chat/openai-chat
https://platform.qianwenai.com/docs/developer-guides/text-generation/thinking
"""
from dataclasses import dataclass


BEIJING = "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1"
EFFORTS = {
    "qwen4": {"": "服务默认", "none": "关闭思考", "low": "低", "high": "高", "xhigh": "特高"},
    "qwen38": {"": "服务默认", "none": "关闭思考", "low": "低", "medium": "中", "xhigh": "特高"},
    "qwen_thinking": {"": "服务默认", "low": "低", "medium": "中", "xhigh": "特高"},
    "qwen_switch": {"": "服务默认", "none": "关闭思考", "enabled": "开启思考"},
}


@dataclass(frozen=True)
class Model:
    output: int
    vision: bool
    group: str = ""
    completion_tokens: bool = False

    def limit(self, effort):
        return 131072 if self.group == "qwen4" and effort == "none" else self.output


# Ordering also determines the first selection on a new account.
MODELS = {
    "qwen3.8-flash": Model(131072, True, "qwen38", True),
    "qwen3.8-max": Model(131072, True, "qwen38", True),
    "qwen4-max": Model(262144, True, "qwen4", True),
    "qwen3.7-max": Model(131072, False, "qwen_switch", True),
    "qwen3.7-plus": Model(131072, True, "qwen_switch", True),
    "qwen3.7-flash": Model(131072, True, "qwen_switch", True),
    "qwen3.6-plus": Model(65536, True, "qwen_switch", True),
    "qwen3.6-flash": Model(65536, True, "qwen38", True),
    "qwen3.5-plus": Model(65536, True, "qwen_switch", True),
    "qwen3.5-flash": Model(65536, True, "qwen_switch", True),
    "qwen-plus": Model(32768, False, "qwen_switch"),
    "qwen-flash": Model(32768, False, "qwen_switch"),
    "qwen-max": Model(8192, False),
    "qwen-long": Model(8192, False),
    "qwen-doc-turbo": Model(8192, False),
    "qwen3-coder-flash": Model(65536, False),
    "qwen4-35b-a3b": Model(262144, True, "qwen4"),
    "qwen3.8-2.4t-a95b": Model(131072, False, "qwen_thinking"),
    "qwen3.8-27b": Model(131072, True, "qwen38"),
    "qwen3.6-27b": Model(65536, True, "qwen_switch"),
    "qwen3.6-35b-a3b": Model(65536, True, "qwen_switch"),
    "qwen3.5-397b-a17b": Model(65536, True, "qwen_switch"),
    "qwen3.5-122b-a10b": Model(65536, True, "qwen_switch"),
    "qwen3.5-35b-a3b": Model(65536, True, "qwen_switch"),
    "qwen3.5-27b": Model(65536, True, "qwen_switch"),
    "qwen-plus-character": Model(4096, False),
    "qwen-flash-character": Model(4096, False),
    "qwen-flash-character-2026-02-26": Model(32768, False),
}

# Only documented equivalent snapshots inherit a preset. Preserve the requested ID on the wire.
SNAPSHOTS = {
    "qwen3.8-max-0902": "qwen3.8-max",
    "qwen3.7-max-2026-06-08": "qwen3.7-max",
    "qwen3.7-max-2026-05-20": "qwen3.7-max",
    "qwen3.7-plus-2026-05-26": "qwen3.7-plus",
    "qwen3.7-flash-2026-07-15": "qwen3.7-flash",
    "qwen3.6-plus-2026-04-02": "qwen3.6-plus",
    "qwen3.6-flash-2026-04-16": "qwen3.6-flash",
    "qwen3.5-plus-2026-02-15": "qwen3.5-plus",
    "qwen3.5-flash-2026-02-23": "qwen3.5-flash",
    "qwen-plus-latest": "qwen-plus",
}


def profile(provider, model):
    if provider != "qianwen":
        return None
    name = (model or "").strip() or next(iter(MODELS))
    return MODELS.get(SNAPSHOTS.get(name, name))


def group(provider, model):
    info = profile(provider, model)
    return info.group if info else ""


def translation_default(key):
    return "none" if "none" in EFFORTS[key] else ""


def parameters(effort):
    if not effort:
        return {}
    if effort in ("none", "enabled"):
        return {"enable_thinking": effort == "enabled"}
    return {"reasoning_effort": effort}
