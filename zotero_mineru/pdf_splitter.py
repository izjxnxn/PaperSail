"""Physical PDFs for MinerU v4. Page numbers in the manifest are inclusive and 1-based."""
from __future__ import annotations

import uuid
from pathlib import Path
from pypdf import PdfReader, PdfWriter

from .clients import ServiceError
from .markdown import fingerprint

MAX_PAGES = 200
SPLIT_PAGES = MAX_PAGES * 4 // 5
MAX_BYTES = 200_000_000


def pages_in(reader):
    if reader.is_encrypted:
        raise ServiceError("PDF 已加密，未上传。请先提供可以直接读取的 PDF。")
    total = len(reader.pages)
    if not total:
        raise ServiceError("PDF 没有可解析的页面，未上传。")
    return total


def validate_manifest(parts):
    if not parts:
        raise ServiceError("缺少分段记录，无法合并。")
    if "first" not in parts[0]:  # Existing V2.8.14 batches reference page ranges in the original.
        return
    expected = 1
    total = parts[0]["total"]
    for part in parts:
        if (part["total"] != total or part["first"] != expected or part["last"] < expected
                or part["last"] - expected + 1 > (SPLIT_PAGES if part["local"] else MAX_PAGES)):
            raise ServiceError("PDF 分段页码有缺失、重复或错序，已停止合并。")
        expected = part["last"] + 1
    if expected != total + 1:
        raise ServiceError("PDF 分段未覆盖全部页面，已停止合并。")


def prepare_pdf(path: Path, directory: Path, key: str, source_sha: str, *, previous=None):
    stamp = uuid.uuid4().hex
    parts = []

    def add(first, last, local, digest):
        number = len(parts) + 1
        parts.append(dict(name=f"{key}_{number}.pdf", data_id=f"{stamp}_{number}",
                          first=first, last=last, total=total, local=local, sha=digest,
                          page_ranges=f"{first}-{last}" if local else "", uploaded=False,
                          batch_id="", upload_url="", zip_url="", zip=""))

    def split(first, last):
        writer = PdfWriter()
        for index in range(first - 1, last):
            writer.add_page(reader.pages[index], ("/B",))
        name = f"{stamp}_{first}-{last}.pdf"
        target = directory / name
        with target.open("xb") as out:
            writer.write(out)
        del writer
        if target.stat().st_size > MAX_BYTES:
            target.unlink()
            if first == last:
                raise ServiceError(f"原文第 {first} 页单页超过 200 MB，无法无损拆分。")
            mid = (first + last) // 2
            split(first, mid)
            split(mid + 1, last)
            return
        with target.open("rb") as check:
            if pages_in(PdfReader(check)) != last - first + 1:
                raise ServiceError("生成的 PDF 页数与原文范围不一致，已停止上传。")
        add(first, last, name, fingerprint(target))

    try:
        with path.open("rb") as stream:
            reader = PdfReader(stream)
            total = pages_in(reader)
            if previous:
                # V2.8.14 used ranges within a whole-file upload. Keep accepted ranges, split only gaps.
                directory.mkdir(parents=True, exist_ok=True)
                for old in previous:
                    interval = old.get("page_ranges")
                    first, last = map(int, interval.split("-")) if interval else (1, total)
                    if old.get("uploaded"):
                        parts.append(dict(old, first=first, last=last, total=total, local="", sha=source_sha,
                                          legacy=True, upload_url=""))
                    else:
                        for start in range(first, last+1, SPLIT_PAGES):
                            split(start, min(last, start + SPLIT_PAGES - 1))
            elif total <= MAX_PAGES and path.stat().st_size <= MAX_BYTES:
                add(1, total, "", source_sha)
            else:
                directory.mkdir(parents=True, exist_ok=True)
                for first in range(1, total + 1, SPLIT_PAGES):
                    split(first, min(total, first + SPLIT_PAGES - 1))
        validate_manifest(parts)
        if fingerprint(path) != source_sha:
            raise ServiceError("拆分期间原 PDF 已变化，请重新提交。")
        return parts
    except Exception as error:
        for file in directory.glob(f"{stamp}_*.pdf"):
            file.unlink(missing_ok=True)
        if isinstance(error, (ServiceError, OSError)):
            raise
        raise ServiceError("无法可靠读取或拆分 PDF，未上传。请检查文件。") from error


def upload_path(source: Path, directory: Path, part: dict) -> Path:
    if "first" not in part or part.get("legacy"):
        raise ServiceError("旧版分段不能直接上传原件，请核对解析进度。")
    name = part["local"]
    if name and Path(name).name != name:
        raise ServiceError("分段路径无效。")
    path = directory / name if name else source
    if not path.is_file() or path.stat().st_size > MAX_BYTES or fingerprint(path) != part["sha"]:
        raise ServiceError("待上传 PDF 缺失、超限或已变化。请核对原文件。")
    return path
