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


def snapshot(row):
    """Capture the reviewed attachment identity before dispatch, including for cards from another PC."""
    if len(row["summaries"]) != 1 or len(row["markdowns"]) != 1:
        raise ServiceError("需一份可读的原文 Markdown 和一份已有总结。")
    old = row["summaries"][0]
    path = attachment_path(old)
    if not path.is_file() or not path.name.upper().startswith("SUM_"):
        raise ServiceError("旧总结在本机不可读，请同步附件后重新扫描。")
    return {"key": old["key"], "sha256": digest(path), "markdown_key": row["markdowns"][0]["key"],
            "pdf_key": row.get("pdf_key") or ""}


def verify_old(children, refresh):
    cards = [c for c in children if is_summary_attachment(c["data"])]
    if len(cards) != 1 or cards[0]["key"] != refresh["key"]:
        raise ServiceError("旧总结不存在、已更换或有多份，未替换。请重新扫描。")
    path = attachment_path(cards[0])
    if not path.is_file() or digest(path) != refresh["sha256"]:
        raise ServiceError("旧总结已经更改或无法读取，未替换。请重新扫描。")
    return path, "link" if cards[0]["data"].get("linkMode") == "linked_file" else "import"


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
