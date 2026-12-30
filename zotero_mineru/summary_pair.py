"""Write and attach the two SUM files as one operation."""
from __future__ import annotations

from contextlib import suppress
import shutil
from pathlib import Path

from .clients import ServiceError
from .markdown import fallback_base, markdown_filename, publish_file, write_text
from .summary_refresh import digest, verify_sources


def _sources(worker, key, meta):
    children = [c for c in worker.zotero.children(key)
                if c["data"].get("itemType") == "attachment" and not c["data"].get("deleted")]
    verify_sources(children, meta)
    return children


def _check(files):
    for entry in files:
        path = Path(entry["file"])
        if not path.is_file() or digest(path) != entry["sha256"]:
            raise ServiceError("中英文总结有文件缺失或内容变化，已停止写入。")


def save_pair(worker, key, settings, model, meta, markdown, card, usage, *, created):
    _sources(worker, key, meta)
    run = worker.work_dir / key / ("read-" + str(created))
    stem = markdown.stem
    base = stem[3:] if stem.upper().startswith("MD_") else fallback_base(meta["creator"], meta["title"], markdown.name)
    files = []
    for lang in ("zh", "en"):
        path = run / markdown_filename(base, prefix=f"SUM_{lang.upper()}_")
        write_text(path, card["articles"][lang])
        files.append({"file": str(path), "sha256": digest(path)})
    meta.update(summary_pair=files, usage=usage,
                mode=meta.get("mode", settings["storage_mode"]), format_version=3)
    worker.store.update_summary(key, stage="attach", resume_stage="attach",
                                file=files[0]["file"], card=card, meta=meta, model=model, attempts=0,
                                error="", next_try=0, progress="中英文总结已生成，正在添加到 Zotero")
    worker.log(f"中英文全文总结已生成 · {meta['title']} · {usage['calls']} 次调用")


def _publish(worker, key, meta, folder):
    for entry in meta["summary_pair"]:
        if not entry.get("exported"):
            path = Path(entry["file"])
            entry["exported"] = str(publish_file(folder, path.name, key, source=path))
            worker.store.update_summary(key, meta=meta)
        if digest(entry["exported"]) != entry["sha256"]:
            raise ServiceError("输出副本已变化，请核对。")


def finish_pair(worker, job):
    meta, key = job["meta"], job["key"]
    files = meta["summary_pair"]
    folder = Path(worker.settings["output_root"])
    if job["stage"] == "attach":
        if meta.get("refresh"):
            raise ServiceError("旧版替换任务已停止，原附件和本地文件已保留。")
        if not worker._plugin_ready(key):
            return
        _check(files)
        _sources(worker, key, meta)
        if meta["mode"] == "link":
            _publish(worker, key, meta, folder)
        uploads = [dict(file=f.get("exported", f["file"]), sha256=f["sha256"]) for f in files]
        result = worker.zotero.bridge("attach", kind="summary", parent_key=key, mode=meta["mode"],
                                      source_key=meta.get("pdf_key", ""), markdown_key=meta["markdown_key"],
                                      summary_pair=uploads, previous=[])
        attached = result.get("summaries", [])
        if len(attached) != 2 or not all(a.get("key") for a in attached) or attached[0]["key"] == attached[1]["key"]:
            raise ServiceError("未确认两份总结附件，请核对桥接插件。")
        for a, f, prefix in zip(attached, files, ("SUM_ZH_", "SUM_EN_")):
            path = Path(a.get("path", ""))
            if not path.name.startswith(prefix) or not path.is_file() or digest(path) != f["sha256"]:
                raise ServiceError("总结附件回读校验失败。")
        meta.update(summary_path=attached[0]["path"], english_path=attached[1]["path"],
                    english_key=attached[1]["key"], export=meta["mode"]=="import" and worker.settings["export_copy"])
        worker.store.update_summary(key, stage="export", resume_stage="export", result_key=attached[0]["key"],
                                    meta=meta, attempts=0, error="", progress="中英文总结已加入 Zotero")
    if meta["export"]:
        _publish(worker, key, meta, folder)
    worker.store.update_summary(key, stage="done", resume_stage="done", error="", progress="中英文总结已完成")
    # Old drafts can live beside the current run. Never remove the whole paper tree.
    parent = worker.work_dir / key
    shutil.rmtree(parent / ("read-" + str(job["created"])), ignore_errors=True)
    with suppress(OSError):
        parent.rmdir()
    worker.store.set_selected(key, False)
    worker.emit("summary_attached", key)
