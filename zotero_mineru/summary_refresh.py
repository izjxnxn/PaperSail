"""Bind an explicit re-read to a single SUM attachment. Keep old bytes recoverable."""
from __future__ import annotations

import hashlib
from pathlib import Path

from .clients import ServiceError, file_url_to_path, is_markdown_attachment, is_summary_attachment


def digest(path):
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def attachment_path(child):
    data = child.get("data", child)
    url = child.get("links", {}).get("enclosure", {}).get("href") or child.get("href", "")
    return file_url_to_path(url) or Path(data.get("path") or "")


def summary_set(items):
    if len(items) == 1:
        return True
    return len(items) == 2 and {i.get("filename", "")[:7].upper() for i in items} == {"SUM_ZH_", "SUM_EN_"}


def snapshot(row):
    """Capture the reviewed attachment identity before dispatch, including for cards from another PC."""
    if not summary_set(row["summaries"]) or len(row["markdowns"]) != 1:
        raise ServiceError("需一份可读的原文 Markdown 和一份旧总结或一对中英文总结。")
    previous = []
    for old in row["summaries"]:
        path = attachment_path(old)
        if not path.is_file() or not path.name.upper().startswith("SUM_"):
            raise ServiceError("旧总结在本机不可读，请同步附件后重新扫描。")
        previous.append({"key": old["key"], "sha256": digest(path)})
    return {**previous[0], "previous": previous, "markdown_key": row["markdowns"][0]["key"],
            "pdf_key": row.get("pdf_key") or ""}


def verify_set(children, refresh):
    cards = [c for c in children if is_summary_attachment(c["data"])]
    previous = refresh.get("previous", [refresh])
    if len(cards) != len(previous) or {c["key"] for c in cards} != {o["key"] for o in previous}:
        raise ServiceError("旧总结不存在、已更换或有多份，未替换。请重新扫描。")
    paths = []
    for old in previous:
        path = attachment_path(next(c for c in cards if c["key"] == old["key"]))
        if not path.is_file() or digest(path) != old["sha256"]:
            raise ServiceError("旧总结已经更改或无法读取，未替换。请重新扫描。")
        paths.append(path)
    modes = {"link" if c["data"].get("linkMode") == "linked_file" else "import" for c in cards}
    if len(modes) != 1:
        raise ServiceError("中英文旧稿的存储方式不同，请先核对。")
    return paths, modes.pop()


def verify_old(children, refresh):
    paths, mode = verify_set(children, refresh)
    return paths[0], mode


def verify_sources(children, meta):
    originals = [c for c in children if is_markdown_attachment(c["data"])]
    if len(originals) != 1 or originals[0]["key"] != meta["markdown_key"] \
            or digest(attachment_path(originals[0])) != meta["markdown_sha256"]:
        raise ServiceError("原文 Markdown 已变化，未替换旧总结。")
    if meta.get("pdf_sha256"):
        pdf = next((c for c in children if c["key"] == meta["pdf_key"]), None)
        if not pdf or digest(attachment_path(pdf)) != meta["pdf_sha256"]:
            raise ServiceError("原 PDF 已变化，未替换旧总结。")


def check_owner(path, key):
    # Old cards without a header are identified by the selected Zotero child.
    with path.open("r", encoding="utf-8-sig") as file:
        if file.readline().strip() != "---":
            return
        for line in file:
            if line.strip() == "---" or line.startswith("ps_records:"):
                return
            if line.startswith("zotero_key:"):
                raw = line.partition(":")[2].strip()
                if raw.strip("'\"") != key:
                    raise ServiceError("旧总结记录的论文条目键与当前条目不一致，未替换。")
                return


def verified_result(children, meta):
    """Reconcile a lost bridge reply without adding another copy or repeating a model call."""
    cards = [c for c in children if is_summary_attachment(c["data"])]
    if len(cards) == 1 and cards[0]["key"] != meta["refresh"]["key"]:
        path = attachment_path(cards[0])
        if path.is_file() and digest(path) == meta["candidate_sha256"]:
            return {"key": cards[0]["key"], "path": str(path), "replaced": meta["refresh"]["key"]}
    return None
