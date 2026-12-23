from __future__ import annotations

import copy
import queue
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from .clients import TRANSLATION, MinerUClient, ServiceError, ZoteroClient, is_markdown_attachment, safe_message
from .config import BRIDGE_MIN_PROTOCOL, BRIDGE_PROTOCOL, BRIDGE_TRANSLATION_PROTOCOL, BRIDGE_TRASH_PROTOCOL
from .markdown import (check_pdf, fallback_base, join_parts, markdown_filename, markdown_from_zip, page_count,
                       page_ranges, fingerprint, publish_file, write_text)
from .store import ACTIVE, CLOUD, STATES, Store

MAX_CLOUD_JOBS = 3


def translation_label(job: dict) -> str:
    """What the 双语 PDF column says: the real state, not one label for queued, running and waiting."""
    progress = job["progress"] or ""
    if job["stage"] == "failed":
        return "失败，待重试"
    if "插件需要更新" in progress:
        return "待更新插件"
    if job["stage"] == "attach":
        return "添加到 Zotero"
    running = re.match(r"翻译中 (\d+)%", progress)
    if running:
        return f"翻译中 {running[1]}%"
    if progress.startswith(("启动翻译引擎", "测试")):
        return "翻译中"
    return "等待中" if progress.startswith("等待") or job["error"] else "排队中"


def summary_label(job: dict) -> str:
    """The AI 总结 column for an unfinished card; the window turns the paper being read into a progress bar."""
    progress = job["progress"] or ""
    if job["stage"] == "failed":
        return "失败，待重试"
    if job["stage"] == "attach":
        return "添加到 Zotero"
    if job["stage"] == "export":
        return "保存副本和索引"
    if "插件需要更新" in progress:
        return "待更新插件"
    if job["error"]:
        return "等待重试"
    return "等待中" if progress.startswith("等待") else "排队中"


def choose_pdf(paper: dict) -> dict | None:
    def rank(pdf):
        translated = any(TRANSLATION.search(pdf.get(field) or "") for field in ("filename", "title"))
        return (translated, not (paper.get("url") and pdf.get("url") == paper["url"]),
                pdf.get("date_added") or "")
    return min((p for p in paper["pdfs"] if not rank(p)[0]), key=rank, default=None)


class Engine(threading.Thread):
    def __init__(self, store: Store, settings: dict, token: str, bridge_token: str, work_dir: Path, emit,
                 *, zotero_factory=ZoteroClient, mineru_factory=MinerUClient, stable_seconds: float = 3):
        super().__init__(name="zotero-mineru-worker", daemon=True)
        self.store, self.emit = store, emit
        self.settings = copy.deepcopy(settings)
        self.token, self.bridge_token = token, bridge_token
        self.work_dir = Path(work_dir)
        self.zotero_factory, self.mineru_factory = zotero_factory, mineru_factory
        self.stable_seconds = stable_seconds
        self.commands = queue.Queue()
        self.stopping = threading.Event()
        self.pause_requested = threading.Event()
        self.watching = False
        self.bridge_info: dict = {}
        self.papers: list[dict] = []
        self.paper_scope = frozenset()
        # When the last scan started reading Zotero: cards and PDFs attached after that are not in self.papers yet.
        self.scanned_at = 0.0
        self.collections: list[dict] = []
        self.allowed: set[str] = set()
        self.manual: set[str] = set()
        self.requested = None
        self.summary_after = {}
        self.observed: dict[str, tuple] = {}
        # Papers queued since the switch was turned on; the switch turns itself off once they have all finished.
        self.batch: set[str] = set()
        self.next_scan = self.next_events = 0.0
        self.event_marker = None
        self.outdated_warned = False
        self._new_clients()

    def _new_clients(self):
        self.zotero = self.zotero_factory(self.settings["zotero_port"], self.bridge_token)
        self.mineru = self.mineru_factory(self.token)

    def command(self, action: str, data=None):
        if action == "pause":
            self.pause_requested.set()
        self.commands.put((action, data))

    def close(self):
        self.stopping.set()
        self.commands.put(("stop", None))

    def log(self, value):
        self.emit("log", safe_message(value, self.token))

    def options(self) -> dict:
        return {key: self.settings[key] for key in ("model", "language", "ocr", "formula", "table")}

    # ------------------------------------------------------------------ main loop
    def run(self):
        self.command("scan")
        while not self.stopping.is_set():
            try:
                action, data = self.commands.get(timeout=0.5)
                if action == "stop":
                    break
                self.handle(action, data)
            except queue.Empty:
                pass
            except Exception as error:
                self.emit("error", safe_message(str(error), self.token))
                self.log(str(error))
            if self.stopping.is_set() or not (self.watching or self.manual):
                continue
            now = time.monotonic()
            if self.watching and now >= self.next_events:
                self.next_events = now + 3
                try:
                    info = self.zotero.bridge("status")
                    marker = (info.get("boot"), info.get("revision"))
                    if marker != self.event_marker:
                        # Items arrive in bursts (parent first, PDF a few seconds later); let them settle briefly.
                        self.next_scan = min(self.next_scan, now + 2)
                        self.event_marker = marker
                except ServiceError:
                    self.emit("connection", "Zotero 暂时离线，等待恢复…")
            if self.watching and now >= self.next_scan:
                try:
                    self.scan(enqueue=True)
                except Exception as error:
                    self.next_scan = time.monotonic() + 15
                    self.log("扫描暂未完成：" + str(error))
            try:
                self.process_one()
                self._maybe_finish()
            except Exception as error:
                self.log("队列处理错误：" + str(error))
        self.emit("finished", None)

    def handle(self, action: str, data):
        if action == "configure":
            self.settings, self.token = copy.deepcopy(data[0]), data[1]
            self._new_clients()
            self.next_scan = 0
        elif action == "scan":
            self.scan(enqueue=self.watching)
        elif action == "review":
            try:
                self.scan(enqueue=self.watching, review=data)
            except Exception as error:
                self.emit("review_error", (data, safe_message(str(error), self.token)))
        elif action == "bridge-check":
            self._connect_bridge(required=False)
        elif action == "probe":
            self.emit("probe", self.mineru.probe())
        elif action in ("start", "start_review"):
            if action == "start_review" and self.watching:
                raise ServiceError("已有转换批次正在运行，请在完成后重新扫描。")
            if not self.token:
                raise ServiceError("请先在“设置”页填写并保存 MinerU API Token。")
            if not self.settings["collections"]:
                raise ServiceError("请先在左侧勾选分类，并在右侧勾选要转换的论文。")
            self._connect_bridge(required=True)
            self.summary_after.clear()
            if action == "start_review":
                data, summarize = data
                if summarize:
                    from .summarizer import request_meta
                    approval = request_meta(self.settings)
                    self.summary_after = dict.fromkeys(data, approval)
                self.store.set_choices(data, True)
            self.requested = set(data) if data is not None else None
            self.watching = True
            self.batch = set()
            self.emit("watching", True)
            self.log("转换开关已打开：开始转换勾选的论文，全部完成后开关自动关闭。")
            self.scan(enqueue=True)
        elif action == "pause":
            self.summary_after.clear()
            self.watching = False
            self.manual.clear()
            self.pause_requested.clear()
            self.emit("watching", False)
            self.log("转换开关已关闭。已提交到云端的任务会保留，再次打开后从原阶段继续。")
        elif action == "source":
            key, pdf_key = data
            job = self.store.statuses("jobs", [key]).get(key, {})
            if job.get("stage") in ACTIVE and job["stage"] != "queued":
                self.log("已提交的任务不能更换原 PDF。")
                return
            self.store.set_value("pdf:" + key, pdf_key)
            self.scan(enqueue=self.watching)
        elif action == "choice":
            keys, enabled = data
            if enabled and self.watching and self.requested is not None:
                self.requested.update(keys)
            self.store.set_choices(keys, enabled)
            if not enabled:
                self.allowed.difference_update(keys)
                self.manual.difference_update(keys)
            self.scan(enqueue=self.watching)
        elif action == "retry":
            table, requested = data
            self.scan(enqueue=self.watching)
            visible = {p["key"] for p in self.papers if p["selected"]}
            keys = set(requested) & visible
            from .summarizer import request_meta
            if table == "translations" and self.settings.get("llm_provider"):
                from .translation import translation_model
                approval = {"destination": list(translation_model(self.settings))}
            else:
                approval = request_meta(self.settings)
            restored = self.store.retry_failed(table, keys, approval=approval)
            if table == "jobs":
                self.manual.update(restored)
                for paper in self.papers:
                    if paper["key"] in restored:
                        self.store.refresh(paper)
            self.log(f"已按选择恢复 {len(restored)} 个失败任务。")
            self.publish()
        elif action == "publish":
            self.publish()
        elif action == "trash":
            self.trash(*data)

    # ------------------------------------------------------------------ Zotero scan
    def _connect_bridge(self, *, required: bool) -> bool:
        try:
            info = self.zotero.bridge("status")
        except ServiceError as error:
            self.bridge_info = {}
            text = str(error)
            if "认证" in text or "配对" in text:
                text = "桥接插件配对失败：请在本软件点击“保存设置”，若仍失败请重启 Zotero。"
            elif "找不到" in text or "尚未安装" in text:
                text = "Zotero 已连接，但未安装 MinerU 桥接插件（设置页 → 安装/更新 Zotero 插件）。"
            self.emit("connection", text)
            if required:
                raise ServiceError(text) from None
            return False
        if info.get("protocol", 0) < BRIDGE_MIN_PROTOCOL:
            self.bridge_info = {}
            text = "Zotero 中的桥接插件版本过旧，请在设置页点击“安装/更新 Zotero 插件”重新安装。"
            self.emit("connection", text)
            if not self.outdated_warned:
                self.outdated_warned = True
                self.emit("bridge_outdated", info.get("version") or "旧")
            if required:
                raise ServiceError(text)
            return False
        self.bridge_info = info
        from .updates import bridge_state
        self.emit("bridge_info", dict(info))
        self.emit("connection", f"Zotero {info.get('zotero_version', '')} · 插件已连接"
                  + ("（建议更新插件）" if info.get("protocol", 0) >= BRIDGE_PROTOCOL and bridge_state(info)[1] else "")
                  + ("" if info.get("protocol", 0) >= BRIDGE_PROTOCOL else "（建议更新插件以复核原文）"
                     if info.get("protocol", 0) >= BRIDGE_TRANSLATION_PROTOCOL else "（双语 PDF 需更新插件）"
                     if info.get("protocol", 0) >= BRIDGE_TRASH_PROTOCOL else "（双语 PDF、删除附件需更新插件）"))
        return True

    def _names(self, keys: list[str]) -> dict[str, str]:
        names = {}
        try:
            for start in range(0, len(keys), 300):
                names.update(self.zotero.bridge("names", keys=keys[start:start + 300]).get("names", {}))
        except ServiceError as error:
            self.log("读取 Zotero 命名规则失败，改用作者与标题生成文件名：" + str(error))
        return names

    def scan(self, *, enqueue: bool = False, review=None):
        self.emit("busy", "正在读取 Zotero 文献…")
        self.next_scan = time.monotonic() + max(15, self.settings["interval"])
        try:
            bridge = self._connect_bridge(required=enqueue)
            self.collections = self.zotero.collections()
            self.emit("collections", self.collections)
            selected, include_sub = self.settings["collections"], self.settings["include_subcollections"]
            if review and set(selected) - {"__all__"} - {c["key"] for c in self.collections}:
                raise ServiceError("有勾选的分类已不存在，请核对分类后重新扫描。")
            fetched = time.time()
            # Use the standard full API for task reconciliation. The compact catalog is display-only.
            papers = self.zotero.papers(selected, include_sub, self.collections)
            if review and bridge and self.bridge_info.get("boot"):
                current = self.zotero.bridge("status")
                if any(current.get(k) != self.bridge_info.get(k) for k in ("boot", "revision")):
                    raise ServiceError("扫描期间 Zotero 文库发生了变化，请重新扫描以获取完整清单。")
            names = self._names([p["key"] for p in papers]) if bridge and papers else {}
            keys = [p["key"] for p in papers]
            jobs = self.store.statuses("jobs", keys)
            previous = self.store.statuses("summaries", keys)
            checked, sources = self.store.paper_choices(keys)
            index_changed = False
            allowed = set()
            for paper in papers:
                if self.stopping.is_set():
                    return
                key = paper["key"]
                preferred = sources.get(key)
                pdf = choose_pdf(paper if not preferred else
                                 {"pdfs": [p for p in paper["pdfs"] if p["key"] == preferred]})
                paper.update(pdf_key=pdf["key"] if pdf else "", pdf_name=pdf["filename"] if pdf else "",
                             pdf_href=pdf["href"] if pdf else "", selected=key in checked,
                             status="", detail="")
                base = names.get(key) or fallback_base(paper["creator"], paper["title"], paper["pdf_name"])
                paper["md_name"] = markdown_filename(base)
                job = jobs.get(key)
                self._local_result(paper, job)
                if job:
                    self.store.refresh(paper)
                card = previous.get(key)
                if card and card["stage"] == "done" and card["result_key"] and card["updated"] < fetched:
                    attached = {c["key"] for c in paper.get("summaries", [])}
                    if card["result_key"] not in attached:
                        # Only reconcile a positively scanned parent. Do not discard off-scope or undownloaded cards.
                        if self.store.mark_card_removed(key, card["result_key"], fetched):
                            index_changed = True
                if enqueue and self.requested is not None and key not in self.requested:
                    paper.update(status="未加入本批", detail="仅处理本次确认的论文")
                    continue
                if job and job["resume_stage"] in ("attach", "export") and job["stage"] != "done":
                    if paper["selected"] and job["stage"] in ACTIVE:
                        allowed.add(key)
                    continue
                if paper["markdowns"]:
                    # A Markdown was attached some other way: never convert this paper again.
                    if job and job["stage"] != "done":
                        self.store.remove(key)
                    paper.update(status="已有 Markdown", detail="条目已关联 Markdown，跳过转换")
                    continue
                if not pdf:
                    paper.update(status="暂无 PDF", detail="指定原文已移除，请右键重新指定" if preferred else
                                 "只有译文，未选择原文" if paper["pdfs"] else "条目下还没有原文 PDF 附件")
                    continue
                if not paper["selected"]:
                    paper.update(status="未勾选", detail="勾选后打开“开始转换”开关才会转换")
                    continue
                if job and job["stage"] == "done":
                    # Its Markdown was removed in Zotero and the user ticked it again: convert afresh.
                    self.store.remove(key)
                    job = None
                if job:
                    if job["stage"] in ACTIVE:
                        allowed.add(key)
                    continue
                paper.update(status="已勾选", detail="打开“开始转换”开关后开始转换" if not enqueue else "")
                if enqueue and self._stable(paper):
                    self.store.enqueue(paper, self.options())
                    allowed.add(key)
            if index_changed:
                from .summarizer import write_index
                write_index(self.store, Path(self.settings["output_root"]))
            self.allowed = allowed
            self.manual.intersection_update(p["key"] for p in papers if p["selected"])
            if enqueue:
                self.batch |= allowed
            self.papers, self.scanned_at = papers, fetched
            self.paper_scope = frozenset(ZoteroClient.scope_keys(selected, include_sub, self.collections))
            self.publish(scanned=True, review=review)
        finally:
            self.emit("busy", "")

    def _maybe_finish(self):
        """Turn the switch off once every ticked paper of this batch has finished or failed."""
        if not self.watching:
            return
        jobs = self.store.statuses("jobs", self.batch | self.allowed)
        if any(j["stage"] in ACTIVE and key in self.allowed for key, j in jobs.items()):
            return
        if any(p.get("settling") for p in self.papers):
            return  # a ticked PDF is still being written by Zotero; it will be queued on the next scan
        done = sum(jobs.get(key, {}).get("stage") == "done" for key in self.batch)
        failed = sum(jobs.get(key, {}).get("stage") == "failed" for key in self.batch)
        unavailable = sum(1 for p in self.papers if p.get("selected") and p.get("pdf_key") and not p["markdowns"]
                          and p["key"] not in jobs)
        parts = [f"成功 {done} 篇"]
        if failed:
            parts.append(f"失败 {failed} 篇（可点“重试失败”）")
        if unavailable:
            parts.append(f"{unavailable} 篇的 PDF 不在本机或不可用")
        message = ("本批转换已结束：" + "，".join(parts) if self.batch or unavailable else "没有需要转换的勾选论文") \
            + "。转换开关已自动关闭。"
        self.watching = False
        self.summary_after.clear()
        self.batch = set()
        self.emit("watching", False)
        self.log(message)
        self.emit("batch_done", {"done": done, "failed": failed, "message": message})
        self.publish()

    def _stable(self, paper: dict) -> bool:
        """Only submit PDFs that exist locally and have stopped changing (Zotero may still be downloading)."""
        try:
            path = self.zotero.file_path(paper["pdf_key"], paper["pdf_href"])
            if not path.is_file():
                raise ServiceError("等待 PDF 下载到本机（可在 Zotero 中双击条目下载）。", retryable=True)
            signature = check_pdf(path)
        except (ServiceError, OSError) as error:
            paper.update(status="等待 PDF" if getattr(error, "retryable", False) else "PDF 不可用", detail=str(error))
            return False
        observation = self.observed.get(paper["pdf_key"])
        if not observation or observation[:2] != signature:
            self.observed[paper["pdf_key"]] = observation = (*signature, time.monotonic())
        if time.monotonic() - observation[2] < self.stable_seconds:
            self.next_scan = min(self.next_scan, time.monotonic() + self.stable_seconds + 0.5)
            paper.update(status="等待 PDF", detail="PDF 刚刚加入，确认写入完成后自动转换", settling=True)
            return False
        return True

    def publish(self, scanned: bool = False, *, review=None):
        # The scope must describe these rows even after a new configuration has arrived.
        self.emit("rows", {"rows": self._display_rows(self.papers, self.scanned_at), "scope": self.paper_scope,
                           "watching": self.watching, "scanned": scanned, "review": review})

    @staticmethod
    def _local_result(paper, job):
        if (paper.get("standalone") and not paper["markdowns"] and job and job["stage"] == "done"
                and not job["result_key"] and job["markdown"]):
            path = Path(job["markdown"])
            if path.is_file():
                paper["markdowns"] = [{"key": "", "filename": path.name, "path": str(path)}]

    def preview_rows(self, papers, fetched):
        """Read-only display for a collection outside the batch. Never reconcile jobs or enqueue work."""
        for paper in papers:
            pdf = choose_pdf(paper)
            paper.update(preview=True, selected=False, pdf_key=pdf["key"] if pdf else "",
                         pdf_name=pdf["filename"] if pdf else "", md_name="—",
                         status="已有 Markdown" if paper["markdowns"] else "未勾选" if pdf else "暂无 PDF",
                         detail="仅浏览。勾选左侧分类后可选择论文。")
        return self._display_rows(papers, fetched)

    def _display_rows(self, papers, fetched):
        keys = [p["key"] for p in papers]
        jobs = self.store.statuses("jobs", keys)
        summaries = self.store.statuses("summaries", keys)
        translations = self.store.statuses("translations", keys)
        rows = []
        for paper in papers:
            row = dict(paper)
            if paper.get("standalone"):
                self._local_result(row, jobs.get(paper["key"]))
            row["md_display"] = "、".join(m["filename"] or m["title"] for m in paper["markdowns"]) or paper["md_name"]
            summary = summaries.get(paper["key"])
            row["summary_stage"] = (summary or {}).get("stage", "")
            row["summaries"] = paper.get("summaries") or self._attached_since_scan(
                summary, (summary or {}).get("summary_path"), fetched)
            row["failed_tasks"] = {kind: j["resume_stage"] for kind, j in
                                   (("jobs", jobs.get(paper["key"])), ("summaries", summary),
                                    ("translations", translations.get(paper["key"]))) if j and j["stage"] == "failed"}
            row["conversion_stage"] = jobs.get(paper["key"], {}).get("stage", "")
            if row["summaries"]:
                row.update(summary_status="已有总结", summary_detail="、".join(s["filename"] for s in row["summaries"]))
            elif summary and summary["stage"] in ("done", "removed"):
                row.update(summary_status="未总结", summary_detail="上次生成的总结卡片已被删除，可重新生成")
            elif summary:
                row.update(summary_status=summary_label(summary), summary_detail=summary["error"] or summary["progress"])
            else:
                row.update(summary_status="—" if not paper["markdowns"] else "未总结", summary_detail="")
            translation = translations.get(paper["key"])
            row["translation_stage"] = (translation or {}).get("stage", "")
            row["original_pdf"] = any(not any(TRANSLATION.search(pdf.get(field) or "") for field in ("filename", "title"))
                                      for pdf in paper["pdfs"])
            row["translations"] = paper.get("translations") or self._attached_since_scan(
                translation, (translation or {}).get("file"), fetched)
            if row["translations"]:
                warnings = (translation or {}).get("warnings") or []
                row.update(translation_status="已有双语" + ("（需检查）" if warnings else ""),
                           translation_detail="、".join(t["filename"] for t in row["translations"])
                           + ("；需检查：" + "；".join(warnings) if warnings else ""))
            elif translation and translation["stage"] != "done":
                row.update(translation_status=translation_label(translation),
                           translation_detail=translation["error"] or translation["progress"])
            elif translation:
                row.update(translation_status="未翻译", translation_detail="上次生成的双语 PDF 已被删除，可重新翻译")
            else:
                row.update(translation_status="未翻译" if row["original_pdf"] else "—",
                           translation_detail="" if row["original_pdf"] or not paper["pdfs"] else "只有译文 PDF，没有原文")
            job = jobs.get(paper["key"])
            if job:
                stage = job["stage"]
                if stage == "done":
                    present = bool(paper["markdowns"])
                    row.update(status="已完成" if present else "已完成（MD 附件已移除）",
                               detail=job["progress"] if present else "如需重新生成，勾选后打开“开始转换”开关",
                               markdown=job["markdown"])
                elif not paper["selected"] and not paper.get("preview"):
                    row.update(status="未勾选", detail="已取消勾选，任务暂停")
                elif stage in STATES:
                    row.update(status=STATES[stage], detail=job["error"] or job["progress"])
                    if stage in ACTIVE and not (self.watching or paper["key"] in self.manual):
                        row["detail"] = (row["detail"] + " · " if row["detail"] else "") + "打开“开始转换”开关后继续"
            if paper.get("standalone"):
                row.update(original_pdf=False, summary_status="—", translation_status="—",
                           summary_detail="独立 PDF 仅支持格式转换", translation_detail="独立 PDF 仅支持格式转换")
                if not job:
                    row["detail"] = "独立 PDF · " + ("结果保存为同分类的独立 Markdown" if self.bridge_info.get("standalone")
                                                  else "当前插件下，Markdown 仅保存到输出目录")
            if "summaries" in row["failed_tasks"]:
                row.update(summary_status="失败，待重试", summary_detail=summary["error"])
            if "translations" in row["failed_tasks"]:
                row.update(translation_status="失败，待重试", translation_detail=translation["error"])
            row["search_text"] = "\n".join([row.get(field) or "" for field in
                ("title", "creator", "collections", "pdf_name", "md_display")] +
                [c.get("filename") or "" for c in row.get("children", ())]).casefold()
            rows.append(row)
        return rows

    @staticmethod
    def _attached_since_scan(job: dict | None, path: str | None, fetched: float) -> list[dict]:
        """A card or PDF the summary/translation worker attached after the last scan read Zotero.

        Without this the finished paper looked as if its file had been deleted ("未总结") until the next scan."""
        if not job or job["stage"] != "done" or not path or job["updated"] < fetched:
            return []
        return [{"key": job["result_key"], "filename": Path(path).name, "path": path}]

    # ------------------------------------------------------------------ manual actions
    def trash(self, paper_key: str, children: list[dict]):
        """Move a paper's attachments/notes to the Zotero trash; clear records so the work can be redone."""
        try:
            info = self.zotero.bridge("status")
        except ServiceError as error:
            self.emit("trash_done", {"paper": paper_key, "error": str(error)})
            return
        if info.get("protocol", 0) < BRIDGE_TRASH_PROTOCOL:
            self.emit("trash_done", {"paper": paper_key, "outdated": info.get("version") or "旧"})
            return
        result = self.zotero.bridge("trash", parent_key=paper_key, keys=[c["key"] for c in children])
        gone = set(result.get("trashed", []))
        kinds = {c["kind"] for c in children if c["key"] in gone}
        if "markdown" in kinds:
            # Without its Markdown the paper counts as unconverted again; ticking it and switching on converts it.
            self.store.remove(paper_key)
        if "translation" in kinds:
            self.store.remove_translation(paper_key)
        if "summary" in kinds:
            self.store.remove_summary(paper_key)
            try:
                from .summarizer import write_index
                write_index(self.store, Path(self.settings["output_root"]))
            except OSError as error:
                self.log("更新 AI 总结索引失败：" + str(error))
        names = "、".join(c["name"] for c in children if c["key"] in gone)
        self.log(f"已移入 Zotero 回收站：{names}" if names else "所选项目已不在 Zotero 中。")
        self.emit("trash_done", {"paper": paper_key, "kinds": sorted(kinds)})
        self.scan(enqueue=self.watching)

    # ------------------------------------------------------------------ job pipeline
    def process_one(self):
        if self.stopping.is_set() or self.pause_requested.is_set():
            return
        permitted = (self.allowed if self.watching else set()) | self.manual
        jobs = self.store.runnable(permitted)
        cloud = sum(j["stage"] in CLOUD for j in jobs)
        now = time.time()
        ready = [j for j in jobs if j["next_try"] <= now and (j["stage"] != "queued" or cloud < MAX_CLOUD_JOBS)]
        if not ready:
            return
        ready.sort(key=lambda j: (j["stage"] == "queued", j["next_try"], j["created"]))
        job = self.store.job(ready[0]["key"])
        if not self.store.selected(job["key"]):
            self.allowed.discard(job["key"])
            self.manual.discard(job["key"])
            return
        try:
            self.advance(job)
        except Exception as error:
            current = self.store.job(job["key"])
            if current is None or current["stage"] not in ACTIVE:
                return
            job = current
            attempt = job["attempts"] + 1
            message = safe_message(str(error) or type(error).__name__, self.token)
            if isinstance(error, ServiceError) and error.retryable and attempt <= 6:
                resume = error.resume_stage or job["stage"]
                self.store.update(job["key"], stage=resume, resume_stage=resume, attempts=attempt,
                                  error=message + f"（第 {attempt} 次自动重试）",
                                  next_try=time.time() + min(300, 5 * 2 ** (attempt - 1)))
            else:
                self.store.update(job["key"], stage="failed", resume_stage=getattr(error, "resume_stage", None) or job["stage"],
                                  error=message, attempts=attempt)
                self.manual.discard(job["key"])
            self.log(f"{job['title']}：{message}")
            if isinstance(error, ServiceError) and error.auth:
                self.watching = False
                self.manual.clear()
                self.emit("watching", False)
                self.emit("error", message)
        finally:
            self.publish()

    def _advance_to(self, job: dict, stage: str, **values):
        self.store.update(job["key"], stage=stage, resume_stage=stage, attempts=0, error="", next_try=0, **values)

    def _pdf_path(self, job: dict) -> Path:
        try:
            item = self.zotero.item(job["pdf_key"])
        except ServiceError as error:
            if not error.retryable:
                error.resume_stage = "queued"
            raise
        data = item.get("data", {})
        standalone = job["key"] == job["pdf_key"]
        wrong_source = (bool(data.get("parentItem")) or item.get("key") != job["key"]
                        or data.get("itemType") != "attachment" or data.get("linkMode") == "linked_url"
                        if standalone else data.get("parentItem") != job["key"])
        if (data.get("deleted") or wrong_source or data.get("contentType") != "application/pdf"
                or any(TRANSLATION.search(data.get(field) or "") for field in ("filename", "title"))):
            raise ServiceError("原 PDF 已删除或移到其他条目，重试时将重新选择 PDF。", resume_stage="queued")
        path = self.zotero.file_path(job["pdf_key"], item.get("links", {}).get("enclosure", {}).get("href", ""))
        if not path.is_file():
            raise ServiceError("PDF 暂不在本机，等待文件恢复。", retryable=True)
        check_pdf(path)
        if job["stage"] != "queued" and (not job["source_sha"] or job["source_sha"] != fingerprint(path)):
            raise ServiceError("原 PDF 已变化或旧任务缺少来源指纹，已保留结果。请核对原文后选择重新提交。", resume_stage="queued")
        return path

    def advance(self, job: dict):
        stage, key = job["stage"], job["key"]
        if stage == "queued":
            children = ([self.zotero.item(key)] if key == job["pdf_key"] else
                        [c for c in self.zotero.children(key) if not c["data"].get("deleted")])
            attachments = [c for c in children if c["data"].get("itemType") == "attachment"]
            if any(is_markdown_attachment(c["data"]) for c in attachments):
                self.store.remove(key)
                self.manual.discard(key)
                self.log(f"《{job['title']}》已关联 Markdown，跳过转换。")
                return
            pdfs = [c for c in attachments if c["data"].get("contentType") == "application/pdf"
                    and c["data"].get("linkMode") != "linked_url"]
            if not any(c["key"] == job["pdf_key"] for c in pdfs):
                raise ServiceError("所选原 PDF 已移除，请重新扫描并确认原文。")
            path = self._pdf_path(job)
            source_sha = fingerprint(path)
            pages = page_count(path)
            ranges = page_ranges(pages)
            stamp = uuid.uuid4().hex[:12]
            parts = [{"name": f"{key}.pdf", "data_id": f"{key}_{stamp}_{n + 1}", "page_ranges": r,
                      "uploaded": False, "zip_url": "", "zip": ""} for n, r in enumerate(ranges)]
            batch, urls = self.mineru.submit(parts, job["options"] or self.options())
            for part, url in zip(parts, urls):
                part["upload_url"] = url
            note = f"（共 {pages} 页，分 {len(parts)} 段解析）" if len(parts) > 1 else ""
            self._advance_to(job, "upload", batch_id=batch, parts=parts, source_sha=source_sha, waits=0,
                             markdown="", result_key="", exported="", progress="已创建云端任务" + note)
            self.log(f"已提交 MinerU：{job['title']}{note}")
        elif stage == "upload":
            parts = job["parts"]
            rows = self.mineru.results(job["batch_id"])
            for part in parts:
                if self.pause_requested.is_set() or self.stopping.is_set():
                    return
                if part["uploaded"]:
                    continue
                row = rows.get(part["data_id"], {})
                if row.get("state") == "failed":
                    raise ServiceError("MinerU 任务失败：" + safe_message(row.get("err_msg", ""), self.token), resume_stage="queued")
                if row.get("state", "waiting-file") == "waiting-file":
                    path = self._pdf_path(job)
                    if self.pause_requested.is_set() or self.stopping.is_set():
                        return
                    self.mineru.upload(part["upload_url"], path)
                part["uploaded"] = True
                self.store.update(key, parts=parts)
            self._advance_to(job, "parsing", parts=parts, progress="PDF 已上传，等待云端解析")
        elif stage == "parsing":
            parts = job["parts"]
            rows = self.mineru.results(job["batch_id"])
            states, done_pages, total_pages = [], 0, 0
            for part in parts:
                row = rows.get(part["data_id"]) or (next(iter(rows.values())) if len(rows) == 1 and len(parts) == 1 else {})
                state = row.get("state", "waiting-file")
                if state == "failed":
                    raise ServiceError("MinerU 解析失败：" + safe_message(row.get("err_msg", "未知原因"), self.token), resume_stage="queued")
                if state == "done":
                    if not row.get("full_zip_url"):
                        raise ServiceError("MinerU 已完成但未返回结果下载地址。", retryable=True)
                    part["zip_url"] = row["full_zip_url"]
                progress = row.get("extract_progress") or {}
                done_pages += int(progress.get("extracted_pages") or 0)
                total_pages += int(progress.get("total_pages") or 0)
                states.append(state)
            if all(s == "done" for s in states):
                self._advance_to(job, "download", parts=parts, progress="云端解析完成，准备下载")
            elif "waiting-file" in states:
                # A successful PUT may precede MinerU's background upload scan.
                if job["waits"] >= 24:
                    for part, state in zip(parts, states):
                        if state == "waiting-file":
                            part["uploaded"] = False
                    self.store.update(key, parts=parts, waits=0)
                    raise ServiceError("PDF 已上传但服务端迟迟未接收，点击“重试失败”将重新上传。", resume_stage="upload")
                self.store.update(key, attempts=0, waits=job["waits"] + 1, error="", next_try=time.time() + 5,
                                  progress="PDF 已上传，等待服务端接收")
            else:
                labels = {"pending": "云端排队中", "running": "云端解析中", "converting": "云端格式转换"}
                text = labels.get(next((s for s in states if s != "done"), ""), "云端处理中")
                if total_pages:
                    text += f" · {done_pages}/{total_pages} 页"
                self.store.update(key, progress=text, error="", attempts=0, waits=0, next_try=time.time() + 5)
        elif stage == "download":
            parts = job["parts"]
            for n, part in enumerate(parts):
                if self.pause_requested.is_set() or self.stopping.is_set():
                    return
                target = self.work_dir / key / f"part{n + 1}.zip"
                if part.get("zip") and Path(part["zip"]).is_file():
                    continue
                self.mineru.download(part["zip_url"], target, self.stopping.is_set)
                part["zip"] = str(target)
                self.store.update(key, parts=parts, progress=f"已下载结果 {n + 1}/{len(parts)}")
            self.store.update(key, stage="build", resume_stage="build", next_try=0, parts=parts, progress="结果已下载")
        elif stage == "build":
            pieces, embedded, missing = [], 0, 0
            for part in job["parts"]:
                archive = Path(part.get("zip") or "")
                if not archive.is_file():
                    self._advance_to(job, "download")
                    return
                try:
                    piece, e, m = markdown_from_zip(archive)
                except ServiceError as error:
                    if error.resume_stage == "download":
                        part["zip"] = ""
                        self.store.update(key, parts=job["parts"])
                    raise
                pieces.append((part.get("page_ranges") or "全部", piece))
                embedded, missing = embedded + e, missing + m
            text = join_parts(pieces)
            name = job["md_name"] or markdown_filename(fallback_base(job["creator"], job["title"], job["pdf_name"]))
            output_root = Path(self.settings["output_root"])
            if self.settings["storage_mode"] == "link":
                target = publish_file(output_root, name, key, text=text)
            else:
                target = self.work_dir / key / name
                write_text(target, text)
            note = f"内嵌 {embedded} 张图片" + (f"，{missing} 张图片缺失" if missing else "")
            if missing:
                self.log(f"{job['title']}：结果中有 {missing} 张图片未找到，保留原链接。")
            self._advance_to(job, "attach", markdown=str(target), attach_mode=self.settings["storage_mode"],
                             progress="Markdown 已生成（" + note + "）")
        elif stage == "attach":
            markdown = Path(job["markdown"])
            if not markdown.is_file():
                self._advance_to(job, "build", markdown="")
                return
            self._pdf_path(job)
            mode = job["attach_mode"] or ("import" if markdown.is_relative_to(self.work_dir) else "link")
            if key == job["pdf_key"] and not self.zotero.bridge("status").get("standalone"):
                final = (publish_file(Path(self.settings["output_root"]), markdown.name, key, source=markdown)
                         if mode == "import" else markdown)
                result = {"path": str(final), "key": ""}
            else:
                result = self.zotero.bridge("attach", parent_key=key, source_key=job["pdf_key"], file=str(markdown),
                                            mode=mode, title=markdown.stem)
            if not result.get("path"):
                raise ServiceError("附件位置尚未确认，保留本地结果，请核对后再试。")
            final = Path(result["path"])
            same = final.resolve() == markdown.resolve()
            if not final.is_file():
                raise ServiceError("无法确认附件文件，保留本地结果，请核对后再试。")
            # An imported file has a new path even if our first request committed and only its response was lost.
            confirmed_import = (mode == "import" and result.get("skipped") and not same
                                and fingerprint(final) == fingerprint(markdown))
            if result.get("skipped") and not (same or confirmed_import):
                progress = "条目中已有 Markdown，保留新结果供核对"
                self._advance_to(job, "done", result_key=result["key"], markdown=str(final), progress=progress)
                self.store.set_selected(key, False)
                self.manual.discard(key)
                self.log(f"{job['title']}：{progress}，{markdown}")
                return
            self._advance_to(job, "export", result_key=result["key"], markdown=str(final), attach_mode=mode,
                             progress="已添加到 Zotero：" + final.name)
            job = self.store.job(key)
            stage = "export"
        if stage == "export":
            final = Path(job["markdown"])
            mode = job["attach_mode"]
            local_only = key == job["pdf_key"] and not job["result_key"]
            progress = ("独立 PDF 已保存到输出目录：" if local_only else "已添加到 Zotero：") + final.name
            exported = ""
            if local_only:
                exported = str(final)
            elif mode == "import" and self.settings["export_copy"]:
                exported = str(publish_file(Path(self.settings["output_root"]), final.name, key, source=final))
                progress += "（副本已保存到输出目录）"
            self._advance_to(job, "done", exported=exported, progress=progress)
            if mode == "import":
                shutil.rmtree(self.work_dir / key, ignore_errors=True)
            # Untick finished papers so deleting the Markdown later never triggers a silent re-conversion.
            self.store.set_selected(key, False)
            for paper in self.papers:
                if paper["key"] == key:
                    # Reflect the new attachment in the list until the next Zotero scan.
                    if any(m["key"] == job["result_key"] for m in paper["markdowns"]):
                        break
                    paper["markdowns"].append({"key": job["result_key"], "filename": final.name, "title": final.stem,
                                               "path": str(final), "href": final.as_uri(), "link_mode": mode})
            self.manual.discard(key)
            self.log("转换完成：" + job["title"] + " → " + final.name)
            approval = self.summary_after.pop(key, None)
            if (approval or self.settings.get("summary_auto")) and key != job["pdf_key"]:
                from .summarizer import request_meta
                if self.store.enqueue_summary(key, job["title"], again=True,
                                              meta=approval or request_meta(self.settings, auto=True)):
                    self.emit("summaries", None)
