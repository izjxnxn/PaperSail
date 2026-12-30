"""Background queue that turns a paper's PDF into a layout-preserving bilingual PDF and attaches it to the paper.

The BabelDOC engine runs as a separate program (BabelDocWorker, see translate_worker/worker.py): it keeps formulas,
figures and graphics of the original page and re-typesets only the paragraphs, translated by the user's own model.
Each page of the result holds the translation on the left and the original on the right (双语_作者_论文名称.pdf).
"""
from __future__ import annotations

import copy
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from .clients import (BILINGUAL_PREFIX, MONO_PREFIX, ServiceError, ZoteroClient, is_bilingual_attachment,
                      is_markdown_attachment, is_translated_pdf, safe_message)
from . import offpeak
from .config import BRIDGE_TRANSLATION_PROTOCOL
from .llm import PROVIDERS, TRANSLATE_EFFORTS, kimi_flash, translation_effort, translation_effort_key
from .agent_discovery import spec
from .agent_translation import local_worker, cache_model, preserve_figure_labels
from .markdown import fallback_base, page_count, publish_file, valid_filename, fingerprint
from .resources import installed_worker

GLOSSARY = "翻译术语表.csv"
OLD_PLUGIN = "Zotero 中的插件需要更新到 2.3（设置页 → 安装/更新 Zotero 插件），更新后自动继续"
NO_ENGINE = "未找到 BabelDocWorker，请在设置 → 关于与更新中启用随包引擎。"
# Input + output per page including term extraction, for the cost hint (measured: DeepSeek, Ambati 2022, 25 pages).
TOKENS_PER_PAGE = 8000


def pdf_filename(base: str, prefix: str = BILINGUAL_PREFIX) -> str:
    """双语_作者_论文名称.pdf — base is Zotero's '{firstCreator}_{title}' rendering, as for MD_ and SUM_ files."""
    stem = valid_filename(prefix + base.strip().strip("_"))[:180].rstrip(" .")
    return stem + ".pdf"


def engine_command() -> list[str] | None:
    """How to start the engine: BabelDocWorker beside this program, else a development build or environment."""
    override = os.environ.get("MINERU_ZOTERO_TRANSLATOR")
    if override:
        return json.loads(override)
    root = Path(__file__).resolve().parents[1]
    candidates = [[installed_worker()]]
    if getattr(sys, "frozen", False):
        candidates.append([Path(sys.executable).parent / "BabelDocWorker" / "BabelDocWorker.exe"])
    candidates += [[root / "dist" / "BabelDocWorker" / "BabelDocWorker.exe"],
                   [root / ".venv-translate" / "Scripts" / "python.exe", root / "translate_worker" / "worker.py"]]
    for command in candidates:
        if all(part.is_file() for part in command):
            return [str(part) for part in command]
    return None


def translation_model(settings: dict) -> tuple[str, str, str]:
    """(provider, model, base URL) for translating: its own choice, or the AI-summary model."""
    provider = settings.get("translate_provider") or settings["llm_provider"]
    if provider not in PROVIDERS:
        provider = settings["llm_provider"]
    models = PROVIDERS[provider][3]
    model = (settings.get("translate_model") if settings.get("translate_provider") else "") \
        or settings["llm_models"].get(provider) or (models[0] if models else "")
    return provider, model, settings["llm_bases"].get(provider, "")


def translation_destination(settings):
    agent = spec(settings, "translate")
    if agent:
        return agent.destination
    destination = list(translation_model(settings))
    provider, model, _ = destination
    effort = translation_effort(settings, provider, model)
    # Keep pre-upgrade jobs valid only when their effective choice is unchanged.
    if kimi_flash(provider, model) or effort != translation_effort({}, provider, model):
        destination.append(effort)
    return destination


def translation_display(settings, *, api_only=False):
    agent = None if api_only else spec(settings, "translate")
    if agent:
        return agent.display
    provider, model, _ = translation_model(settings)
    label = f"{PROVIDERS[provider][0]} · {model}"
    if key := translation_effort_key(provider, model):
        effort = translation_effort(settings, provider, model)
        label += " · " + TRANSLATE_EFFORTS[key][effort]
        if effort:
            label += f" ({effort})"
    return label


def _required_worker(settings):
    provider, model, _ = translation_model(settings)
    if provider in ("qianwen", "siliconflow"):
        return "2.10.5"
    if provider == "ark":
        return "2.10.4"
    if kimi_flash(provider, model):
        return "2.10.1"
    if translation_effort(settings, provider, model) != translation_effort({}, provider, model):
        return "2.9.2"


def effort_upgrade_message(settings):
    minimum = _required_worker(settings)
    return f"所选模型和推理强度需要 BabelDocWorker {minimum} 或更高版本。请在设置 → 关于与更新中升级引擎。"


def effort_requires_upgrade(command, settings):
    """Reject managed workers that cannot send the selected model parameters."""
    if not command or settings.get("translate_agent") or Path(command[0]) != installed_worker():
        return False
    from .updates import newer
    minimum = _required_worker(settings)
    version = Path(command[0]).parent.parent.name
    return bool(minimum and newer(minimum, version))


def selected_pages(value: str, total: int) -> list[int]:
    """Physical PDF pages, one-based, in source order."""
    import re
    selected = set()
    for part in value.replace("，", ",").split(","):
        match = re.fullmatch(r"\s*([1-9][0-9]{0,6})(?:\s*[-–]\s*([1-9][0-9]{0,6}))?\s*", part)
        if not match:
            raise ServiceError("请输入页码或连续范围，如 1,3-5。")
        start, end = int(match[1]), int(match[2] or match[1])
        if not 1 <= start <= end <= total:
            raise ServiceError(f"页码必须在 1 至 {total} 之间，起始页不能大于结束页。")
        selected.update(range(start, end+1))
    return sorted(selected)


def excerpt(source, output, numbers):
    from pypdf import PdfReader, PdfWriter
    def count_links(page):
        return sum(1 for a in (page.annotations or []) if a.get_object().get("/Subtype") == "/Link")
    writer = PdfWriter()
    with source.open("rb") as stream:
        reader = PdfReader(stream)
        original = sum(count_links(reader.pages[n-1]) for n in numbers)
        writer.append(reader, pages=[n-1 for n in numbers], import_outline=False)
        with output.open("xb") as target:
            writer.write(target)
        return max(0, original - sum(count_links(page) for page in writer.pages))


def outcome(result: dict) -> tuple[str, list[str]]:
    """Summary line and the warnings the user should look at, from the engine's report."""
    usage, paragraphs = result.get("usage", {}), result.get("paragraphs", {})
    minutes = max(1, round(result.get("seconds", 0) / 60))
    line = (f"{result.get('pages', 0)} 页，{usage.get('calls', 0)} 次调用，输入约 {usage.get('input', 0)} / "
            f"输出 {usage.get('output', 0)} tokens，用时约 {minutes} 分钟")
    warnings = list(result.get("quality", {}).get("warnings", []))
    context = result.get("context")
    if context and context.get("rows"):
        line += (f"，定位 {context.get('matched', 0)}/{context['rows']} 个文本块，"
                 f"{context.get('context_rows', 0)} 个参考相邻正文")
    if result.get("missing_glyphs"):
        warnings.append("字体缺字：" + "".join(result["missing_glyphs"][:10]))
    if result.get("broken_chars"):
        warnings.append(f"{result['broken_chars']} 个无法识别的字符")
    if result.get("untranslated_pages"):
        warnings.append("第 " + "、".join(map(str, result["untranslated_pages"][:12])) + " 页疑似没有翻译")
    if result.get("glossary_error"):
        warnings.append(result["glossary_error"])
    if usage.get("failed"):
        warnings.append(f"{usage['failed']} 次大模型调用失败（{result.get('last_error', '')[:80]}），失败的段落保留原文")
    total, fallback = paragraphs.get("total", 0), paragraphs.get("fallback", 0)
    if total and fallback / total > 0.1:
        warnings.append(f"{fallback}/{total} 段经过单段重译")
    return line, warnings


class Translator(threading.Thread):
    def __init__(self, store, settings: dict, keys: dict, bridge_token: str, work_dir: Path, home: Path, emit,
                 *, zotero_factory=ZoteroClient, command=engine_command):
        super().__init__(name="zotero-mineru-translator", daemon=True)
        self.store, self.emit = store, emit
        self.settings, self.keys = copy.deepcopy(settings), dict(keys)
        self.bridge_token = bridge_token
        self.work_dir = Path(work_dir) / "translations"
        self.glossary = Path(home) / GLOSSARY
        self.zotero_factory, self.command_factory = zotero_factory, command
        self.zotero = zotero_factory(self.settings["zotero_port"], bridge_token)
        self.commands = queue.Queue()
        self.stopping = threading.Event()
        self.cancelled = threading.Event()
        self.process: subprocess.Popen | None = None
        self.outdated_warned = False
        self.low_price_only = settings.get("deepseek_offpeak", False)
        self.active_key = ""

    def command(self, action: str, data=None, *, sources=None):
        if action == "configure":
            self.low_price_only = data[0].get("deepseek_offpeak", False)
        if action == "enqueue":
            if sources is None:
                _, sources = self.store.paper_choices([key for key, _ in data])
            data = [(key, title, sources.get(key, "")) for key, title in data]
        if action == "cancel":
            self.cancelled.set()  # stop the running engine at once; the queue itself is cleared by the thread
            self._kill()
        self.commands.put((action, data))

    def close(self):
        self.stopping.set()
        self._kill()
        self.commands.put(("stop", None))

    def _kill(self):
        process = self.process
        if process and process.poll() is None:
            process.kill()

    def _secret(self) -> str:
        return self.keys.get(translation_model(self.settings)[0], "")

    def log(self, value):
        self.emit("log", safe_message(value, self._secret()))

    def run(self):
        while not self.stopping.is_set():
            try:
                action, data = self.commands.get(timeout=0.5)
                if action == "stop":
                    break
                self.handle(action, data)
            except queue.Empty:
                pass
            except Exception as error:
                self.emit("translate_check", safe_message(str(error), self._secret()))
            try:
                self.process_one()
            except Exception as error:
                self.log("翻译队列错误：" + str(error))

    def handle(self, action: str, data):
        if action == "configure":
            self.settings, self.keys = copy.deepcopy(data[0]), dict(data[1])
            self.zotero = self.zotero_factory(self.settings["zotero_port"], self.bridge_token)
        elif action in ("enqueue", "pages"):
            self.cancelled.clear()
            count = 0
            for key, title, *options in data:
                meta = {"destination": translation_destination(self.settings),
                        "translate_tables": self.settings.get("translate_tables", False)}
                if options:
                    meta["confirmed_pdf"] = options[0]
                if action == "pages":
                    meta["page_range"] = options[1]
                count += self.store.enqueue_translation(key, title, meta=meta)
            self.log(f"已将 {count} 篇论文加入保留排版翻译队列（{translation_display(self.settings)}）。")
            self.emit("translations", None)
        elif action == "cancel":
            count = self.store.cancel_translations()
            self.cancelled.clear()
            self.log(f"已停止翻译，取消 {count} 篇（包括正在翻译的一篇）。")
            self.emit("translations", None)
        elif action == "check":
            self.emit("translate_check", self.check_engine())

    def check_engine(self) -> str:
        command = self.command_factory()
        if not command:
            return NO_ENGINE
        try:
            completed = subprocess.run([*command, "--check"], capture_output=True, timeout=1800,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as error:
            return "翻译引擎无法启动：" + str(error)
        for line in reversed(completed.stdout.decode("utf-8", "replace").splitlines()):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "ready":
                layout = event.get("layout_model") or "版面模型"
                return f"翻译引擎正常：BabelDOC {event.get('babeldoc', '')}，{layout} 和字体（{event.get('fonts', 0)} 个）已就绪。"
            if event.get("type") == "error":
                return "翻译引擎检查失败：" + event.get("message", "")
        return f"翻译引擎检查失败（退出代码 {completed.returncode}）。"

    def process_one(self):
        if self.stopping.is_set():
            return
        waiting = offpeak.blocked(self.low_price_only) and offpeak.applies(self.settings, "translate")
        job = self.store.next_task("translations", allow_queued=not waiting)
        if not job or self.cancelled.is_set():
            return
        # The job stays queued in SQLite until its PDF exists. Keep the live key
        # separate so a price change never labels a running worker as waiting.
        self.active_key = job["key"] if job["stage"] == "queued" else ""
        try:
            self.advance(job)
        except Exception as error:
            current = self.store.statuses("translations", [job["key"]]).get(job["key"])
            if self.cancelled.is_set() and job["stage"] == "queued":
                self.store.remove_translation(job["key"])
                return
            if not current or current["stage"] not in ("queued", "attach") or self.stopping.is_set():
                return  # cancelled (or the program is closing): nothing to report
            attempt = job["attempts"] + 1
            message = safe_message(str(error) or type(error).__name__, self._secret())
            if isinstance(error, ServiceError) and error.retryable and attempt <= 3:
                self.store.update_translation(job["key"], attempts=attempt, error=message, next_try=time.time() + 60 * attempt)
            else:
                self.store.update_translation(job["key"], stage="failed", resume_stage=getattr(error, "resume_stage", None)
                                              or current["stage"], error=message,
                                              attempts=attempt)
            self.log(f"保留排版翻译失败：{job['title']}：{message}")
            if getattr(error, "code", "") == "kimi_code_limit":
                count = self.store.pause_member_queue("translations", job["meta"]["destination"])
                self.log(f"Kimi Code 已暂停 {count} 篇待翻译论文。检查会员权限和额度后可勾选并点击“重试失败”。")
        finally:
            self.active_key = ""
            self.emit("translations", None)

    def _progress(self, key: str, text: str):
        self.store.update_translation(key, progress=text)
        self.emit("translations", None)

    def _plugin_ready(self, key: str, done: str = "") -> bool:
        """Only adding the PDF to Zotero needs plugin 2.3; translating never waits for it."""
        try:
            info = self.zotero.bridge("status")
        except ServiceError as error:
            self.store.update_translation(key, progress=done + "等待连接 Zotero：" + str(error), next_try=time.time() + 30)
            return False
        if info.get("protocol", 0) >= BRIDGE_TRANSLATION_PROTOCOL:
            return True
        self.store.update_translation(key, progress=done + OLD_PLUGIN, next_try=time.time() + 30)
        if not self.outdated_warned:
            self.outdated_warned = True
            self.log("双语 PDF 已生成，但 " + OLD_PLUGIN)
            self.emit("translation_plugin_outdated", info.get("version") or "旧")
        return False

    def _children(self, key: str) -> list[dict]:
        return [c for c in self.zotero.children(key)
                if c["data"].get("itemType") == "attachment" and not c["data"].get("deleted")]

    def _source_pdf(self, key: str, children: list[dict], confirmed="") -> tuple[Path, str, str]:
        """The paper's original PDF on this computer (never a translation) and its file name."""
        originals = [c for c in children if c["data"].get("contentType") == "application/pdf"
                     and c["data"].get("linkMode") != "linked_url" and not is_translated_pdf(c["data"])]
        if not originals:
            raise ServiceError("条目下没有原文 PDF（只有译文或没有 PDF）。")
        from .summarizer import attachment_links
        preferred = self.store.get_value("pdf:" + key)
        selected = attachment_links(originals, self.zotero.item(key), preferred).get("pdf_key")
        if not selected or confirmed and selected != confirmed:
            raise ServiceError("原文选择已变化，请核对要翻译的 PDF 并重新加入队列。")
        child = next(c for c in originals if c["key"] == selected)
        path = self.zotero.file_path(child["key"], child.get("links", {}).get("enclosure", {}).get("href", ""))
        if not path.is_file():
            raise ServiceError("PDF 暂不在本机（可在 Zotero 中双击条目下载）。", retryable=True)
        with path.open("rb") as stream:
            if b"%PDF-" not in stream.read(1024):
                raise ServiceError("附件内容不是有效的 PDF 文件。")
        return path, child["data"].get("filename") or path.name, child["key"]

    def advance(self, job: dict):
        if job["stage"] == "queued":
            self.translate(job)
        elif job["stage"] == "attach":
            self.attach(job)

    def translate(self, job: dict):
        key = job["key"]
        provider, model, base = translation_model(self.settings)
        secret = self.keys.get(provider, "")
        agent = spec(self.settings, "translate")
        if job["meta"].get("destination") != translation_destination(self.settings):
            raise ServiceError("旧翻译任务或模型、推理强度已改变，请核对服务商后确认重试。")
        if agent:
            agent.check()
            provider, model, base = "custom", cache_model(agent, self.glossary), ""
        elif not secret and provider != "ollama":
            self.store.update_translation(key, progress="等待在设置中填写大模型 API Key", next_try=time.time() + 30)
            return
        command = self.command_factory()
        if not command:
            raise ServiceError(NO_ENGINE)
        if effort_requires_upgrade(command, self.settings):
            raise ServiceError(effort_upgrade_message(self.settings))
        item = self.zotero.item(key)
        children = self._children(key)
        if any(is_bilingual_attachment(c["data"]) for c in children):
            self.store.update_translation(key, stage="done", progress="条目已有双语 PDF，跳过")
            self.emit("translation_attached", key)  # the list may not know this PDF yet
            return
        source, source_name, source_key = self._source_pdf(key, children, job["meta"].get("confirmed_pdf"))
        data = item.get("data", {})
        creator = item.get("meta", {}).get("creatorSummary", "")
        try:
            base_name = self.zotero.bridge("names", keys=[key]).get("names", {}).get(key) or ""
        except ServiceError:
            base_name = ""
        base_name = base_name or fallback_base(creator, data.get("title", ""), source_name)
        folder = self.work_dir / key
        shutil.rmtree(folder, ignore_errors=True)
        (folder / "out").mkdir(parents=True)
        page_range = job["meta"].get("page_range")
        numbers = None
        if page_range is not None:
            total = page_count(source)
            if not total:
                raise ServiceError("无法读取 PDF 页数，请检查原文是否完整或有打开密码。")
            numbers = selected_pages(page_range, total)
            removed_links = excerpt(source, folder / "source.pdf", numbers)
        else:
            shutil.copy2(source, folder / "source.pdf")  # Zotero's file stays untouched and unlocked
        source_sha = fingerprint(folder / "source.pdf")
        pages = page_count(folder / "source.pdf") or 0
        request = {"input": str(folder / "source.pdf"), "output_dir": str(folder / "out"), "work_dir": str(folder / "tmp"),
                   "name": pdf_filename(base_name), "mono_name": pdf_filename(base_name, MONO_PREFIX),
                   "mono": self.settings.get("translate_mono", False) and not numbers,
                   "translate_tables": job["meta"].get("translate_tables", False), "source_pages": numbers,
                   "translate_rich_text": self.settings.get("translate_rich_text", False),
                   "provider": provider, "model": model, "base": base,
                   "lang_in": "en", "lang_out": "zh", "qps": self.settings.get("translate_qps", 8),
                   "font": self.settings.get("translate_font", "serif"),
                   "keep_references": self.settings.get("translate_keep_refs", False),
                   "auto_terms": self.settings.get("translate_auto_terms", True),
                   "context": not agent and self.settings.get("translate_context", True),
                   "glossary": str(self.glossary) if self.glossary.is_file() else "", "page_count": pages}
        if not agent and (effort_key := translation_effort_key(provider, model)):
            request[f"translate_{effort_key}_effort"] = translation_effort(self.settings, provider, model)
        self._progress(key, f"启动翻译引擎（{translation_display(self.settings)}，{pages or '?'} 页）…")
        def run(token):
            (folder / "job.json").write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
            return self._run_engine(key, command, folder, token)

        if agent:
            from .agent_reading import PaperSources
            from .summarizer import attachment_links
            links = attachment_links(children, item, source_key)
            converted = self.store.statuses("jobs", [key]).get(key)
            mismatch = converted and converted.get("result_key") == links.get("markdown_key") and converted.get("pdf_key") != source_key
            md = None if numbers or mismatch else links.get("markdown_path")
            sources = PaperSources(Path(md).read_text(encoding="utf-8") if md else None,
                                   folder / "source.pdf", self.log, pdf_sha=source_sha)
            with local_worker(agent, model, lambda: self.cancelled.is_set() or self.stopping.is_set(),
                              stop_worker=self._kill, sources=sources) as bridge:
                request.update(base=f"http://127.0.0.1:{bridge.server_port}/v1", qps=1)
                try:
                    result = run(bridge.secret)
                except ServiceError:
                    if bridge.error:
                        raise bridge.error from None
                    raise
                if bridge.error:
                    raise bridge.error
                if result.get("usage", {}).get("failed"):
                    raise ServiceError("存在失败的 Agent 翻译请求，未发布 PDF。")
                result["model"] = agent.display
                if not bridge.client.usage_reported:
                    result["usage"].update(input="未知", output="未知")
        else:
            # Admission happens once per paper, never between paragraphs.
            result = run(secret)
        if self.cancelled.is_set() or self.stopping.is_set() or key not in self.store.statuses("translations", [key]):
            return  # stopped while the engine was working
        line, warnings = outcome(result)
        if request.get("context") and "context" not in result:
            warnings.append("当前引擎不支持相邻正文，请在“关于与更新”中启用 2.10.2 或更高版本。")
        dual, mono = Path(result["dual"]), Path(result["mono"]) if result.get("mono") else None
        if agent and not (result.get("labels_restored") or result.get("quality")):
            restored = preserve_figure_labels(dual)
            if restored:
                self.log(f"已从原文恢复 {restored} 个插图中缺失的旋转标签。")
        if numbers:
            if result.get("pages") != len(numbers):
                raise ServiceError("试译页数与所选页数不同，未导出。")
            if removed_links:
                self.log(f"选页时已移除 {removed_links} 个链接（如跳向选区外的引用）。")
            output = Path(self.settings["output_root"])
            output.mkdir(parents=True, exist_ok=True)
            target = publish_file(output, pdf_filename(base_name, f"试译_{numbers[0]}起共{len(numbers)}页_"), key, source=dual)
            meta = dict(job["meta"], preview=str(target), source_pages=numbers, source_key=source_key)
            self.store.update_translation(key, stage="done", file="", meta=meta,
                                          progress=f"指定页试译已导出至 {target}，可继续翻译全文。")
            self.log(f"试译完成：{target}")
            shutil.rmtree(folder, ignore_errors=True)
            self.emit("preview_ready", str(target))
            return
        if self.settings["storage_mode"] == "link":
            # Link mode keeps every file in the output folder, like the Markdown files.
            output_root = Path(self.settings["output_root"])
            output_root.mkdir(parents=True, exist_ok=True)
            dual = publish_file(output_root, dual.name, key, source=dual)
            if mono:
                mono = publish_file(output_root, mono.name, key, source=mono)
            shutil.rmtree(folder, ignore_errors=True)
        meta = {"source": str(source), "source_key": source_key, "source_sha": source_sha,
                "context": result.get("context"),
                "mode": self.settings["storage_mode"], "base_name": base_name,
                "model": result.get("model", ""),
                **{name: result.get(name) for name in ("pages", "usage", "paragraphs", "seconds", "untranslated_pages",
                                                       "missing_glyphs", "broken_chars", "preserved_reference_pages")}}
        self.store.update_translation(key, stage="attach", resume_stage="attach", file=str(dual),
                                      mono=str(mono or ""), meta=meta, attempts=0, error="", next_try=0,
                                      progress="已生成（" + line + "），正在添加到 Zotero")
        self.log(f"双语 PDF 已生成：{job['title']}（{result.get('model', '')}，{line}）"
                 + ("。引擎提示：" + "；".join(warnings) if warnings else ""))

    def _run_engine(self, key: str, command: list[str], folder: Path, secret: str) -> dict:
        environment = dict(os.environ, ZMT_LLM_KEY=secret, PYTHONIOENCODING="utf-8")
        if self.settings.get("translate_agent"):
            environment["NO_PROXY"] = "127.0.0.1,localhost"
        with (folder / "engine.log").open("wb") as log:
            process = self.process = subprocess.Popen(
                [*command, "--job", str(folder / "job.json")], stdout=subprocess.PIPE, stderr=log,
                stdin=subprocess.DEVNULL, env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            result, error = None, None
            try:
                for raw in process.stdout:
                    if self.cancelled.is_set() or self.stopping.is_set():
                        self._kill()
                        break
                    try:
                        event = json.loads(raw.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if event.get("type") == "progress":
                        self._progress(key, f"翻译中 {event.get('percent', 0):.0f}%：{event.get('stage', '')}")
                    elif event.get("type") == "done":
                        result = event
                    elif event.get("type") == "error":
                        error = event
                code = process.wait()
            finally:
                process.stdout.close()
                self.process = None
        if self.cancelled.is_set() or self.stopping.is_set():
            raise ServiceError("已停止翻译。")
        if error:
            raise ServiceError(error.get("message") or "翻译引擎出错。", retryable=bool(error.get("retryable")),
                               code=error.get("code", ""))
        if not result or not Path(result.get("dual", "")).is_file():
            raise ServiceError(f"翻译引擎异常退出（代码 {code}），详见 {folder / 'engine.log'}。", retryable=True)
        return result

    def attach(self, job: dict):
        key = job["key"]
        target = Path(job["file"]) if job["file"] else None
        if not self._plugin_ready(key, f"双语 PDF 已生成（{target}），" if target else ""):
            return
        if not (target and target.is_file()):
            raise ServiceError("双语 PDF 文件丢失，请确认后重新翻译。", resume_stage="queued")
        output_root = Path(self.settings["output_root"])
        meta = job["meta"]
        if meta.get("source_key"):
            item = self.zotero.item(meta["source_key"])
            if (item["data"].get("deleted") or item["data"].get("parentItem") != key or
                    fingerprint(self.zotero.file_path(meta["source_key"])) != meta["source_sha"]):
                raise ServiceError("原 PDF 已变化，双语文件已保留，请核对后重新翻译。", resume_stage="queued")
        link = meta.get("mode") == "link" if "mode" in meta else target.parent.resolve() == output_root.resolve()
        files = [target] + ([Path(job["mono"])] if job["mono"] and Path(job["mono"]).is_file() else [])
        attached = []
        for source in files:
            receipts = meta.setdefault("receipts", {})
            result = receipts.get(source.name)
            if not result:
                result = self.zotero.bridge("attach", kind="translation", parent_key=key, file=str(source),
                                            source_key=meta.get("source_key", ""),
                                            mode="link" if link else "import", title=source.stem)
                receipts[source.name] = result
                self.store.update_translation(key, meta=meta)
            attached.append((source, result))
            if not link and not result.get("skipped") and self.settings.get("export_copy") and not result.get("copy"):
                result["copy"] = str(publish_file(output_root, source.name, key, source=source))
                self.store.update_translation(key, meta=meta)
        final, result = attached[0]
        if not link:
            shutil.rmtree(self.work_dir / key, ignore_errors=True)
        if result.get("skipped"):
            progress = "条目已有双语 PDF，未重复添加"
        else:
            progress = "已添加到 Zotero：" + Path(result.get("path") or final).name
        self.store.update_translation(key, stage="done", result_key=result.get("key", ""), file=str(result.get("path") or final),
                                      progress=progress, error="")
        if any(is_markdown_attachment(c["data"]) for c in self._children(key)):
            self.store.set_selected(key, False)  # a paper still waiting for conversion stays ticked
        self.log(f"双语 PDF 已添加到 Zotero：{Path(result.get('path') or final).name}")
        self.emit("translation_attached", key)
