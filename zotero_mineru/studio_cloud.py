"""Interactive MinerU analysis. Use the same upload limits and signed URL checks as the queue."""

from .clients import BATCH_LIMIT, MinerUClient, ServiceError
from .markdown import fingerprint
from .pdf_splitter import prepare_pdf, upload_path


def retrieve(path, directory, token, settings, cancel, progress):
    if not token:
        raise ServiceError("请先在设置中填写 MinerU Token，或导入已有解析结果。")
    sha = fingerprint(path)
    parts = prepare_pdf(path, directory, "paper", sha)
    client = MinerUClient(token)
    for i in range(0, len(parts), BATCH_LIMIT):
        batch = parts[i : i + BATCH_LIMIT]
        if cancel.is_set():
            raise InterruptedError()
        batch_id, urls = client.submit(batch, settings)
        for part, url in zip(batch, urls, strict=True):
            if cancel.is_set():
                raise InterruptedError()
            progress(f"上传第 {part['first']}–{part['last']} 页")
            client.upload(url, upload_path(path, directory, part))
        while True:
            if cancel.wait(4):
                raise InterruptedError()
            rows = client.results(batch_id)
            for part in batch:
                row = rows.get(part["data_id"], {})
                if row.get("state") == "failed":
                    raise ServiceError(f"MinerU 解析失败，起始页 {part['first']}。请检查文件和识别选项。")
                if not part["zip"] and row.get("state") == "done" and row.get("full_zip_url"):
                    dest = directory / f"{part['first']}.zip"
                    client.download(row["full_zip_url"], dest, cancel.is_set)
                    part["zip"] = str(dest)
            progress(f"MinerU 解析完成 {sum(bool(p['zip']) for p in parts)}/{len(parts)} 份")
            if all(p["zip"] for p in batch):
                break
    if sha != fingerprint(path):
        raise ServiceError("解析期间原文发生变化，请重新打开。")
    return parts
