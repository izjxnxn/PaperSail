"""Background worker that turns a paper's Markdown into an AI summary card attached beside it in Zotero."""
from __future__ import annotations

import copy
import json
import math
import os
import queue
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from .clients import ServiceError, ZoteroClient, file_url_to_path, is_markdown_attachment, is_summary_attachment, safe_message
from .config import BRIDGE_MIN_PROTOCOL, summary_limit
from .agent_discovery import spec
from .agent_client import AgentClient
from .llm import LLMClient
from .markdown import fallback_base, markdown_filename, publish_file, write_text
from .summary import Cancelled, SECTIONS, card_words, note_html, render_card, summarize

AUTHOR_TYPES = {"author", "inventor", "programmer", "artist", "presenter", "director", "interviewee", "cartographer"}
INDEX_MD, INDEX_JSONL = "AI总结索引.md", "ai_summaries.jsonl"
OLD_PLUGIN = "Zotero 中的插件需要更新（设置页 → 安装/更新 Zotero 插件），更新后自动继续"


def request_meta(settings, *, auto=False):
    agent = spec(settings, "summary")
    provider = settings.get("llm_provider", "")
    destination = agent.destination if agent else [
        provider, settings.get("llm_bases", {}).get(provider, ""), settings.get("llm_models", {}).get(provider, "")]
    if settings.get("summary_depth") == "files":
        destination += ["files", settings.get("summary_vision_max", 30)]
    return {"auto": auto, "destination": destination, "approved": not auto or settings.get("summary_ready", False)}


def paper_meta(item: dict, markdown: Path) -> dict:
    data = item.get("data", {})
    creators = data.get("creators", [])
    authors = [c.get("name") or f"{c.get('firstName', '')} {c.get('lastName', '')}".strip()
               for c in creators if c.get("creatorType") in AUTHOR_TYPES] or \
              [c.get("name") or f"{c.get('firstName', '')} {c.get('lastName', '')}".strip() for c in creators]
    date = item.get("meta", {}).get("parsedDate") or data.get("date", "")
    journal = next((data.get(f) for f in ("publicationTitle", "proceedingsTitle", "bookTitle", "university",
                                           "institution", "publisher", "websiteTitle") if data.get(f)), "")
    return {"key": item.get("key", ""), "title": data.get("title", ""), "authors": [a for a in authors if a],
            "creator": item.get("meta", {}).get("creatorSummary", ""), "year": str(date)[:4], "journal": journal,
            "doi": data.get("DOI", ""), "url": data.get("url", ""),
            "markdown_name": markdown.name, "markdown_path": str(markdown)}


def attachment_links(children: list[dict], item: dict, preferred="") -> dict:
    """Keys and paths of the paper's PDF and full-text Markdown, so the card can point back to both."""
    from .engine import choose_pdf
    info = {}
    pdfs, markdown = [], None
    for child in children:
        data = child["data"]
        path = file_url_to_path(child.get("links", {}).get("enclosure", {}).get("href", "")) \
            or (Path(data["path"]) if data.get("path") else None)
        if data.get("contentType") == "application/pdf" and data.get("linkMode") != "linked_url":
            pdfs.append({"key": child["key"], "filename": data.get("filename") or (path.name if path else ""),
                         "title": data.get("title", ""), "url": data.get("url", ""), "date_added": data.get("dateAdded", ""),
                         "path": str(path or "")})
        elif markdown is None and is_markdown_attachment(data) and path and path.is_file():
            markdown = (child["key"], path)
    if preferred:
        pdfs = [p for p in pdfs if p["key"] == preferred]
    pdf = choose_pdf({"url": item.get("data", {}).get("url", ""), "pdfs": pdfs})
    if preferred and not pdf:
        raise ServiceError("指定原文已移除或不是有效原文，请在论文列表重新指定。")
    if pdf:
        info.update(pdf_key=pdf["key"], pdf_name=pdf["filename"], pdf_path=pdf["path"])
    if markdown:
        info.update(markdown_key=markdown[0], markdown_name=markdown[1].name, markdown_path=str(markdown[1]))
    return info


def relative_markdown(meta: dict, card_folder: Path | None) -> str:
    """Path from the card to the full-text Markdown (both sit in Zotero's storage folder, or both in the output folder)."""
    target = Path(meta.get("markdown_path") or "")
    if not target.name:
        return ""
    if card_folder is None:  # imported: the card will live in storage/<new key>/
        return f"../{target.parent.name}/{target.name}" if target.parent.parent.name.lower() == "storage" else target.as_uri()
    try:
        return os.path.relpath(target, card_folder).replace("\\", "/")
    except ValueError:  # different drive
        return target.as_uri()


def write_index(store, output_root: Path, *, include="") -> None:
    """A compact library-wide index an AI agent can scan first, before opening single cards or full texts."""
    with store.index_lock:
        _write_index(store, output_root, include)


def _write_index(store, output_root, include):
    entries = []
    for job in store.summaries().values():
        if job["stage"] != "done" and not (job["stage"] == "export" and job["key"] == include):
            continue
        if not job["card"] or not Path(job["meta"].get("summary_path", "")).name.upper().startswith("SUM_"):
            continue
        meta, card = job["meta"], job["card"]
        entries.append({"zotero_key": job["key"], "title": meta.get("title", ""), "authors": meta.get("authors", []),
                        "year": meta.get("year", ""), "journal": meta.get("journal", ""), "doi": meta.get("doi", ""),
                        "summary": card.get("one_line", ""), "keywords": card.get("keywords", []),
                        "summary_file": meta.get("summary_path", ""), "fulltext_markdown": meta.get("markdown_path", ""),
                        "pdf_file": meta.get("pdf_path", ""), "word_count": card_words(card),
                        "zotero_link": f"zotero://select/library/items/{job['key']}",
                        "pdf_link": f"zotero://open-pdf/library/items/{meta['pdf_key']}" if meta.get("pdf_key") else ""})
    entries.sort(key=lambda e: (e["year"] or "0000", e["title"]), reverse=True)
    output_root.mkdir(parents=True, exist_ok=True)
    lines = ["# Zotero 文献 AI 总结索引", "",
             "供 AI 助手检索：先在本索引中按关键词和一句话总结筛选相关论文，再打开对应的总结文件；需要细节时再读 Markdown 全文。",
             f"共 {len(entries)} 篇，更新于 {datetime.now():%Y-%m-%d %H:%M}。", ""]
    for e in entries:
        lines += [f"## {e['title']}",
                  f"- 作者：{'; '.join(e['authors'][:6])} ｜ 年份：{e['year']} ｜ 来源：{e['journal']}",
                  f"- 一句话总结：{e['summary']}", f"- 关键词：{'；'.join(e['keywords'])}",
                  f"- 总结文件：{e['summary_file']}", f"- 全文 Markdown：{e['fulltext_markdown']}",
                  f"- 论文 PDF：{e['pdf_file']}", f"- Zotero：{e['zotero_link']}", ""]
    for name, content in ((INDEX_MD, "\n".join(lines)),
                          (INDEX_JSONL, "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries))):
        temporary = output_root / ("." + name + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, output_root / name)


class Reading:
    """Progress and cancellation belong to a single generation of one paper."""

    def __init__(self, job):
        self.job = job
        self.cancelled = False
        self.steps = (0, 1, time.monotonic())
        self.call_seconds = 60.0

    def percent(self):
        done, total, started = self.steps
        current = min(0.95, 1 - math.exp(-1.5 * (time.monotonic() - started) / max(self.call_seconds, 1)))
        return max(1, min(99, int(100 * (done + current) / max(total, 1))))

    def step(self, done, total):
        finished, _, started = self.steps
        now = time.monotonic()
        if done > finished:
            self.call_seconds = 0.6 * self.call_seconds + 0.4 * (now - started) / (done - finished)
        self.steps = (done, total, now)


class Summarizer(threading.Thread):
    def __init__(self, store, settings: dict, keys: dict, bridge_token: str, work_dir: Path, emit,
                 *, zotero_factory=ZoteroClient, llm_factory=LLMClient):
        super().__init__(name="zotero-mineru-summarizer", daemon=True)
        self.store, self.emit = store, emit
        self.settings, self.keys = copy.deepcopy(settings), dict(keys)
        self.bridge_token = bridge_token
        self.work_dir = Path(work_dir) / "summaries"
        self.zotero_factory, self.llm_factory = zotero_factory, llm_factory
        self.zotero = zotero_factory(self.settings["zotero_port"], bridge_token)
        self.commands = queue.Queue()
        self.stopping = threading.Event()
        # One dispatcher owns the Zotero client, publishing and index. Only model work runs in parallel.
        self.readings: dict[str, Reading] = {}
        self._lock = threading.RLock()

    def command(self, action: str, data=None):
        self.commands.put((action, data))

    def progress(self):
        with self._lock:
            return {k: r.percent() for k, r in self.readings.items() if not r.cancelled}

    @property
    def reading(self):
        return next(iter(self.progress()), "")

    @property
    def reading_steps(self):
        with self._lock:
            return next((r.steps for r in self.readings.values() if not r.cancelled), (0, 1, time.monotonic()))

    def reading_percent(self):
        return next(iter(self.progress().values()), None)

    def cancel(self, *, current: bool = False) -> int:
        """Stop further calls immediately. Already sent requests retain a slot until they return."""
        with self._lock:
            live = {k: r for k, r in self.readings.items() if not r.cancelled
                    and self.store.summary_active(k, r.job["created"])}
            dropped = self.store.cancel_summaries(keep=() if current else live)
            if current:
                for read in live.values():
                    read.cancelled = True
        queued = dropped - (len(live) if current else 0)
        message = f"已取消 {queued} 篇排队中的 AI 总结。"
        if live:
            message += f"正在阅读的 {len(live)} 篇" + ("不再继续调用大模型。" if current else "会写完并加入 Zotero。")
        self.log(message)
        self.emit("summaries", None)
        return queued

    def close(self):
        with self._lock:
            self.stopping.set()
        self.commands.put(("stop", None))

    def log(self, value):
        self.emit("log", safe_message(value, self.keys.get(self.settings["llm_provider"], "")))

    def client(self, *, api_only=False):
        agent = spec(self.settings, "summary")
        if agent and not api_only:
            agent.check()
            return AgentClient(agent)
        provider = self.settings["llm_provider"]
        return self.llm_factory(provider, self.keys.get(provider, ""), self.settings["llm_models"].get(provider, ""),
                                self.settings["llm_bases"].get(provider, ""))

    def repair(self):
        """Re-attach cards that an outdated Zotero plugin silently refused (2.1–2.3 marked them done)."""
        for job in self.store.summaries().values():
            path = job["meta"].get("summary_path", "")
            if job["stage"] == "done" and job["card"] and path and not Path(path).name.upper().startswith("SUM_"):
                self.store.update_summary(job["key"], stage="attach", resume_stage="attach", file="", next_try=0,
                                          progress="总结已生成但尚未加入 Zotero，正在补加（不再调用大模型）")
            elif (job["stage"] == "done" and job["card"] and job["result_key"]
                  and not job["meta"].get("format_version") and "pdf_key" not in job["meta"]):
                # Cards from 2.1–2.3.1 lack the PDF/full-text links: rebuild from the saved text and replace the file.
                self.store.update_summary(job["key"], stage="attach", resume_stage="attach", file="", next_try=0,
                                          meta=dict(job["meta"], replace_key=job["result_key"]),
                                          progress="更新总结卡片：加入与条目、PDF、全文 Markdown 的关联（不再调用大模型）")

    def _plugin_ready(self, key: str) -> bool:
        """Summary cards need the 2.1 plugin; an older one would drop them. Wait instead of spending model tokens."""
        try:
            ready = self.zotero.bridge("status").get("protocol", 0) >= BRIDGE_MIN_PROTOCOL
        except ServiceError as error:
            self.store.update_summary(key, progress="等待连接 Zotero：" + str(error), next_try=time.time() + 30)
            return False
        if not ready:
            self.store.update_summary(key, progress=OLD_PLUGIN, next_try=time.time() + 30)
        return ready

    def run(self):
        try:
            self.repair()
        except Exception as error:
            self.log("检查 AI 总结记录失败：" + str(error))
        dispatched = False
        while not self.stopping.is_set():
            try:
                action, data = self.commands.get(timeout=0 if dispatched else 0.5)
                if action == "stop":
                    break
                if action == "complete":
                    self._complete(*data)
                else:
                    self.handle(action, data)
            except queue.Empty:
                pass
            except Exception as error:
                self.emit("llm_probe", safe_message(str(error)))
            try:
                dispatched = self.process_one(background=True)
            except Exception as error:
                dispatched = False
                self.log("AI 总结队列错误：" + str(error))

    def handle(self, action: str, data):
        if action == "configure":
            self.settings, self.keys = copy.deepcopy(data[0]), dict(data[1])
            self.zotero = self.zotero_factory(self.settings["zotero_port"], self.bridge_token)
        elif action == "enqueue":
            # The window only offers papers without a card, so an earlier finished summary was deleted: redo it.
            count = sum(self.store.enqueue_summary(key, title, again=True, meta=request_meta(self.settings))
                        for key, title in data)
            agent = spec(self.settings, "summary")
            mode = {"quick": "快速通读", "files": "文件精读"}.get(self.settings["summary_depth"], "精读全文")
            self.log(f"已将 {count} 篇论文加入 AI 总结队列（{agent.display if agent else self.settings['llm_provider']}，{mode}）。")
            self.emit("summaries", None)
        elif action == "probe":
            self.emit("llm_probe", self.client().probe())
        elif action == "models":
            models = self.client(api_only=True).models()
            self.emit("llm_models", models)
            self.emit("llm_probe", f"已获取 {len(models)} 个模型。")

    def process_one(self, *, background=False):
        """Reserve a distinct paper or advance a saved card, even when all read slots are busy."""
        if self.stopping.is_set():
            return False
        limit = 1 if self.settings.get("summary_agent") else summary_limit(self.settings.get("summary_concurrency"))
        with self._lock:
            job = self.store.next_task("summaries", exclude=self.readings, allow_queued=len(self.readings) < limit)
            if not job:
                return False
            read = Reading(job) if job["stage"] == "queued" else None
            if read:
                self.readings[job["key"]] = read
        try:
            prepared = self.advance(job)
            if prepared:
                args = (read, self.settings, *prepared)
                if background:
                    # The dispatcher bounds live threads. Exiting must not wait for long HTTP timeouts.
                    threading.Thread(target=self._read, args=args, kwargs={"background": True},
                                     name="summary-" + job["key"], daemon=True).start()
                else:
                    self._read(*args, background=False)
                return True
        except Exception as error:
            if read:
                self._complete(read, None, error)
            else:
                self._failed(job, error)
                self.emit("summaries", None)
            return True
        if read:
            self._complete(read, None, None)
        else:
            self.emit("summaries", None)
        return True

    def _failed(self, job, error):
        current = self.store.statuses("summaries", [job["key"]]).get(job["key"])
        if not current or current["stage"] not in ("queued", "attach", "export"):
            return
        attempt = job["attempts"] + 1
        message = safe_message(str(error) or type(error).__name__, self.keys.get(self.settings["llm_provider"], ""))
        if isinstance(error, ServiceError) and error.retryable and attempt <= 3:
            self.store.update_summary(job["key"], attempts=attempt, error=message, next_try=time.time() + 60 * attempt)
        else:
            self.store.update_summary(job["key"], stage="failed", resume_stage=current["stage"], error=message, attempts=attempt)
        self.log(f"AI 总结失败：{job['title']}：{message}")

    def _read(self, read, settings, client, meta, markdown, *, background):
        # Settings are replaced as a whole on configure. Keep the same snapshot and client for every turn.
        key = read.job["key"]

        def cancelled():
            with self._lock:
                return (self.stopping.is_set() or read.cancelled
                        or not self.store.summary_active(key, read.job["created"]))

        def progress(text):
            with self._lock:
                if cancelled():
                    raise Cancelled()
                self.store.update_summary(key, progress=text)
            self.emit("summaries", None)

        result = error = None
        try:
            if cancelled():
                raise Cancelled()
            files = settings["summary_depth"] == "files"
            vision = settings.get("summary_vision", True) and settings.get("summary_agent", "") in ("", "codex")
            card, usage = summarize(client, meta, markdown.read_text(encoding="utf-8", errors="strict" if files else "replace"),
                                    lang=settings["summary_language"], depth=settings["summary_depth"],
                                    budget=settings["summary_budget"], part_tokens=settings["summary_part_tokens"],
                                    max_output=settings["summary_max_output"] or None,
                                    max_words=settings.get("summary_max_words", 3000), vision=vision,
                                    vision_max=settings.get("summary_vision_max", 30), base_dir=markdown.parent,
                                    log=progress, step=read.step, cancelled=cancelled)
            result = (settings, client.display, meta, markdown, card, usage)
        except Cancelled:
            pass
        except Exception as exc:
            error = exc.with_traceback(None)
        finally:
            if isinstance(client, LLMClient):
                client.session.close()
        if background:
            self.command("complete", (read, result, error))
        else:
            self._complete(read, result, error)

    def _complete(self, read, result, error):
        job = read.job
        key = job["key"]
        # Do not let a late response or failure touch a cancelled and re-enqueued generation.
        with self._lock:
            try:
                if read.cancelled or self.stopping.is_set() or not self.store.summary_active(key, job["created"]):
                    return
                if error:
                    self._failed(job, error)
                elif result:
                    try:
                        self._save(key, *result)
                    except Exception as exc:
                        self._failed(job, exc)
            finally:
                del self.readings[key]
                self.emit("summaries", None)

    def _save(self, key, settings, model, meta, markdown, card, usage):
        meta["figures_viewed"] = usage.get("images", 0)
        meta["usage"] = usage
        seen = f"，实际请求 {usage['requests']} 次"
        if "available" in usage:
            seen += f"，图片可用 {usage['available']} 张，模型看图 {meta['figures_viewed']} 张，忽略 {usage['ignored']} 张"
        stem = markdown.stem
        base = stem[3:] if stem.upper().startswith("MD_") else fallback_base(meta["creator"], meta["title"], markdown.name)
        name = markdown_filename(base, prefix="SUM_")
        output_root = Path(settings["output_root"])
        if settings["storage_mode"] == "link":
            meta["markdown_rel"] = relative_markdown(meta, output_root)
            target = publish_file(output_root, name, key, text=render_card(meta, card, meta["language"], model))
        else:
            target = self.work_dir / key / name
            meta["markdown_rel"] = relative_markdown(meta, None)
            write_text(target, render_card(meta, card, meta["language"], model))
        meta["mode"] = settings["storage_mode"]
        self.store.update_summary(key, stage="attach", resume_stage="attach", file=str(target), card=card, meta=meta,
                                  model=model, attempts=0, error="", next_try=0,
                                  progress=f"已生成（{usage['calls']} 次调用{seen}，输入约 {usage['input']} / 输出 {usage['output']} tokens）")
        self.log(f"AI 总结已生成：{meta['title']}（{model}，{usage['calls']} 次调用{seen}，"
                 f"输入 {usage['input']} / 输出 {usage['output']} tokens）")

    def advance(self, job: dict):
        key = job["key"]
        if job["stage"] == "queued":
            provider = self.settings["llm_provider"]
            approval = job["meta"]
            if (approval.get("destination") != request_meta(self.settings)["destination"]
                    or not approval.get("approved")
                    or (approval.get("auto") and not self.settings.get("summary_auto"))):
                raise ServiceError("历史任务、服务商变化或自动总结未获授权，请勾选论文后确认重试总结。")
            if not spec(self.settings, "summary") and not self.keys.get(provider) and provider != "ollama":
                self.store.update_summary(key, progress="等待在设置中填写大模型 API Key", next_try=time.time() + 30,
                                          meta=dict(approval, approved=False))
                return
            if not self._plugin_ready(key):
                return
            item = self.zotero.item(key)
            children = [c for c in self.zotero.children(key)
                        if c["data"].get("itemType") == "attachment" and not c["data"].get("deleted")]
            if any(is_summary_attachment(c["data"]) for c in children):
                self.store.update_summary(key, stage="done", progress="条目已有 AI 总结，跳过")
                self.store.set_selected(key, False)
                self.emit("summary_attached", key)  # the list may not know this card yet
                return
            markdown = None
            for child in children:
                if is_markdown_attachment(child["data"]):
                    path = file_url_to_path(child.get("links", {}).get("enclosure", {}).get("href", "")) \
                        or (Path(child["data"]["path"]) if child["data"].get("path") else None)
                    if path and path.is_file():
                        markdown = path
                        break
            if markdown is None:
                raise ServiceError("条目还没有可读取的 Markdown 全文，请先转换。")
            links = attachment_links(children, item, self.store.get_value("pdf:" + key))
            source_job = self.store.statuses("jobs", [key]).get(key)
            if (source_job and source_job["result_key"] and source_job["result_key"] == links.get("markdown_key")
                    and links.get("pdf_key") and source_job["pdf_key"] != links["pdf_key"]):
                raise ServiceError("已有 Markdown 与选中的原文不同，请先核对原文及全文附件。")
            meta = dict(paper_meta(item, markdown), **links,
                        format_version=2, language=self.settings["summary_language"])
            if not self.store.summary_active(key, job["created"]):
                return
            client = self.client()
            self.store.update_summary(key, progress=f"正在阅读（{client.display}）…")
            self.emit("summaries", None)
            file_reading = self.settings["summary_depth"] == "files"
            if file_reading and not isinstance(client, AgentClient):
                raise ServiceError("文件精读需要选择支持的本地 Agent。")
            return client, meta, markdown
        elif job["stage"] == "attach":
            if not self._plugin_ready(key):
                return
            output_root = Path(self.settings["output_root"])
            target = Path(job["file"]) if job["file"] else None
            if not (target and target.is_file()):
                if not job["card"]:
                    self.store.update_summary(key, stage="queued", resume_stage="queued", file="")
                    return
                # The card text is kept in the task database, so the file can be rebuilt without calling the model.
                if "pdf_key" not in job["meta"]:
                    children = [c for c in self.zotero.children(key)
                                if c["data"].get("itemType") == "attachment" and not c["data"].get("deleted")]
                    job["meta"].update(attachment_links(children, self.zotero.item(key),
                                                       job["meta"].get("pdf_key") or self.store.get_value("pdf:" + key)))
                # Migration never edits the text or calls a provider.
                job["meta"].setdefault("language", "en" if set(job["card"]["sections"]) & set(SECTIONS["en"]) else "zh")
                job["meta"]["format_version"] = 2
                markdown = job["meta"].get("markdown_name", "")
                stem = Path(markdown).stem
                base = stem[3:] if stem.upper().startswith("MD_") else \
                    fallback_base(job["meta"].get("creator", ""), job["meta"].get("title", ""), markdown)
                name = markdown_filename(base, prefix="SUM_")
                job["meta"]["mode"] = mode = self.settings["storage_mode"]
                job["meta"]["markdown_rel"] = relative_markdown(job["meta"], output_root if mode == "link" else None)
                text = render_card(job["meta"], job["card"], job["meta"]["language"], job["model"])
                if mode == "link":
                    target = publish_file(output_root, name, key, text=text)
                else:
                    target = self.work_dir / key / name
                    write_text(target, text)
                self.store.update_summary(key, meta=job["meta"], file=str(target))
            mode = job["meta"].get("mode") or ("import" if target.is_relative_to(self.work_dir) else "link")
            lang = job["meta"].get("language", self.settings["summary_language"])
            replace = job["meta"].get("replace_key", "")
            # When refreshing an existing card the earlier note stays; do not add a second one.
            note = note_html(job["meta"], job["card"], lang) if self.settings["summary_note"] and not replace else ""
            result = self.zotero.bridge("attach", kind="summary", parent_key=key, file=str(target), mode=mode,
                                        source_key=job["meta"].get("pdf_key", ""),
                                        markdown_key=job["meta"].get("markdown_key", ""),
                                        title=target.stem, replace_key=replace, note_html=note)
            if not result.get("path") or not Path(result["path"]).is_file():
                raise ServiceError("未能确认总结附件路径，已保留卡片，请检查后重试。")
            final = Path(result["path"])
            if not final.name.upper().startswith("SUM_"):
                # Only an outdated plugin answers a summary request with the paper's Markdown.
                self.store.update_summary(key, file=str(target), progress=OLD_PLUGIN, next_try=time.time() + 30)
                return
            meta = dict(job["meta"], summary_path=str(final))
            meta.pop("replace_key", None)
            progress = "条目已有 AI 总结，未重复添加" if result.get("skipped") else "已添加到 Zotero：" + final.name
            meta.update(mode=mode, language=lang, format_version=2,
                        export=not result.get("skipped") and mode == "import" and self.settings["export_copy"])
            self.store.update_summary(key, stage="export", resume_stage="export", result_key=result.get("key", ""),
                                      note_key=result.get("note_key", "") or job["note_key"],
                                      meta=meta, progress=progress, error="", attempts=0)
            job.update(stage="export", meta=meta)
        if job["stage"] == "export":
            meta = job["meta"]
            final = Path(meta["summary_path"])
            output_root = Path(self.settings["output_root"])
            if meta["export"] and not meta.get("exported"):
                conversion = self.store.statuses("jobs", [key]).get(key, {})
                copy_path = conversion.get("exported")
                exported_meta = dict(meta, markdown_rel="")
                if (copy_path and Path(copy_path).is_file()
                        and meta.get("markdown_key") == conversion.get("result_key")):
                    exported_meta["markdown_rel"] = relative_markdown({"markdown_path": copy_path}, output_root)
                content = render_card(exported_meta, job["card"], meta["language"], job["model"])
                meta["exported"] = str(publish_file(output_root, final.name, key, text=content))
                self.store.update_summary(key, meta=meta)
            write_index(self.store, output_root, include=key)
            self.store.update_summary(key, stage="done", resume_stage="done", error="")
            if meta["mode"] == "import":
                shutil.rmtree(self.work_dir / key, ignore_errors=True)
            self.store.set_selected(key, False)
            self.log("AI 总结已添加到 Zotero：" + final.name)
            self.emit("summary_attached", key)
