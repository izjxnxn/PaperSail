"""Inspect only publishable files; report locations, never credential values."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.package_release import source_files, digest, bridge_manifest  # noqa: E402
from zotero_mineru import __version__  # noqa: E402
from zotero_mineru.resources import WORKER_ARCHIVE, WORKER_SHA256  # noqa: E402

TOKEN = re.compile(rb"(?<![A-Za-z0-9_])(?:sk-(?!test|fake|dummy)[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9]{30,}|"
                   rb"github_pat_[A-Za-z0-9_]{40,}|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,})")
PRIVATE_NAMES = {"settings.json", "bridge.json", "job.json", "application.log", "验收报告.md"}


def private_path(name):
    path = Path(name.replace("\\", "/"))
    return (path.name in PRIVATE_NAMES or path.name.startswith(".env")
            or path.suffix.lower() in (".sqlite", ".sqlite3", ".db", ".log", ".key")
            or any(p in (".git", ".venv", ".venv-translate", "__pycache__", "qa", "work") for p in path.parts))


class Audit:
    def __init__(self, secrets=()):
        self.needles = set()
        for secret in secrets:
            if len(secret) >= 8:
                self.needles.update((secret.encode(), secret.encode("utf-16le"), base64.b64encode(secret.encode())))
        self.findings = []
        self.files = 0

    def scan(self, name, data):
        self.files += 1
        if private_path(name):
            self.findings.append({"path": name, "reason": "private file"})
        if any(needle in data for needle in self.needles):
            self.findings.append({"path": name, "reason": "saved local credential found"})
        if re.search(rb"-----BEGIN ([A-Z ]*PRIVATE KEY)-----\r?\n[A-Za-z0-9+/=\r\n]{32,}-----END \1-----", data):
            self.findings.append({"path": name, "reason": "private key found"})
        for match in TOKEN.finditer(data):
            if match.group().startswith(b"sk-") and not re.search(rb"[A-Z0-9]", match.group()):
                continue  # SPDX identifiers contain lowercase sk- license names.
            self.findings.append({"path": name, "reason": "credential-shaped string",
                                  "line": data[:match.start()].count(b"\n") + 1})

    def zip(self, name, data):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            bad = zf.testzip()
            if bad:
                raise ValueError("ZIP CRC failed: " + name)
            for info in zf.infolist():
                if info.is_dir():
                    continue
                payload = zf.read(info)
                label = name + "/" + info.filename
                self.scan(label, payload)
                if info.filename.endswith((".zip", ".xpi")):
                    self.zip(label, payload)

    def executable(self, path):
        from PyInstaller.archive.readers import CArchiveReader
        reader = CArchiveReader(str(path))
        for name in reader.toc:
            label = path.name + "!/" + name
            self.scan(label, reader.extract(name))
            if name.endswith(".pyz"):
                pyz = reader.open_embedded_archive(name)
                for module in pyz.toc:
                    data = pyz.extract(module, raw=True)
                    if data:
                        self.scan(label + "/" + module.replace(".", "/") + ".pyc", data)


def local_credentials():
    from zotero_mineru.config import Config
    config = Config()
    if config.load_error:
        raise RuntimeError("无法完整读取本机密钥进行比对：" + config.load_error)
    secrets = [config.token, config.pairing.get("token", ""), *config.llm_keys.values(), *config.scholar_keys.values()]
    if config.path.is_file():
        saved = json.loads(config.path.read_text(encoding="utf-8"))
        secrets.append(saved.get("token_dpapi", ""))
        for key in ("llm_keys_dpapi", "scholar_keys_dpapi"):
            secrets.extend((saved.get(key) or {}).values())
    return [secret for secret in secrets if secret]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-local-config", action="store_true", help="在内存中比对本机已保存密钥，不输出密钥")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sources-only", action="store_true")
    mode.add_argument("--with-worker", action="store_true", help="要求同时存在固定版本翻译引擎")
    args = parser.parse_args()
    secrets = local_credentials() if args.check_local_config else []
    audit = Audit(secrets)
    sources = source_files()
    for path in sources:
        audit.scan(path.relative_to(ROOT).as_posix(), path.read_bytes())
    if not args.sources_only:
        dist = ROOT / "dist"
        portable = dist / f"PaperSail-{__version__}-Portable-x64.zip"
        archive = dist / f"PaperSail-{__version__}-source.zip"
        installer = dist / f"PaperSail-{__version__}-Setup-x64.exe"
        manifest = dist / "updates.json"
        if json.loads(manifest.read_bytes()) != bridge_manifest(dist):
            raise ValueError("插件更新清单不一致")
        assets = [portable, archive, dist / "mineru-zotero-bridge.xpi", manifest, installer, dist / "engine.json"]
        engine = dist / WORKER_ARCHIVE
        from zotero_mineru.engine_updates import release_manifest
        if json.loads((dist / "engine.json").read_bytes()) != release_manifest(engine):
            raise ValueError("引擎清单不匹配")
        if args.with_worker or engine.exists():
            if not engine.is_file() or digest(engine) != WORKER_SHA256:
                raise ValueError("翻译引擎缺失或版本校验失败。")
            assets.append(engine)
        sums = (dist / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
        if sorted(sums) != sorted(f"{digest(p)}  {p.name}" for p in assets):
            raise ValueError("发布文件校验失败。")
        code = {p.relative_to(ROOT).as_posix(): digest(p) for p in sources}
        with zipfile.ZipFile(archive) as zf:
            if sorted(zf.namelist()) != sorted(code) or any(
                    hashlib.sha256(zf.read(k)).hexdigest() != v for k, v in code.items()):
                raise ValueError("源码压缩包与当前源码不一致。")
        expected = {name: digest(dist / name) for name in ("PaperSail.exe", "mineru-zotero-bridge.xpi",
                    "LICENSE", "使用说明.md", "THIRD_PARTY_NOTICES.md", "RELEASE_NOTES.md")}
        expected[WORKER_ARCHIVE] = digest(engine)
        expected["engine.json"] = digest(dist / "engine.json")
        expected.update({"source/" + name: v for name, v in code.items()})
        expected.update({p.relative_to(dist).as_posix(): digest(p) for p in (dist / "licenses").rglob("*") if p.is_file()})
        with zipfile.ZipFile(portable) as zf:
            if sorted(zf.namelist()) != sorted([*expected, "SHA256.json"]) or json.loads(zf.read("SHA256.json")) != expected:
                raise ValueError("主程序 ZIP 清单与构建目录不一致。")
            for name, sha in expected.items():
                if hashlib.sha256(zf.read(name)).hexdigest() != sha:
                    raise ValueError("文件校验失败 " + name)
        for path in assets:
            if path.suffix in (".zip", ".xpi"):
                audit.zip(path.name, path.read_bytes())
            else:
                audit.scan(path.name, path.read_bytes())
        audit.executable(dist / "PaperSail.exe")
        worker = dist / "BabelDocWorker" / "BabelDocWorker.exe"
        if worker.is_file():
            audit.executable(worker)
    result = {"ok": not audit.findings, "source_files": len(sources), "scanned_entries": audit.files,
              "local_credentials_compared": bool(secrets), "findings": audit.findings}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(audit.findings))


if __name__ == "__main__":
    raise SystemExit(main())
