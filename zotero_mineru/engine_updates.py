"""Independently versioned worker packages. Commit the active choice only after validation."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from . import __version__, updates
from .config import atomic_json
from . import resources as r

INDEX = f"https://api.github.com/repos/{r.REPOSITORY}/releases?per_page=30"
MANIFEST = "engine.json"


@dataclass(frozen=True)
class Package:
    worker: str
    babel: str
    sha: str
    size: int
    url: str = ""
    local: Path | None = None

    @property
    def name(self):
        return f"BabelDocWorker-{self.worker}-Windows-x64.zip"


def bundled(folder=None):
    directory = folder or (Path(sys.executable).parent if getattr(sys, "frozen", False)
                           else Path(__file__).resolve().parents[1] / "dist")
    file = directory / r.WORKER_ARCHIVE
    return Package(r.WORKER_VERSION, r.BABEL_VERSION, r.WORKER_SHA256, file.stat().st_size if file.is_file() else 0,
                   r.WORKER_URL, file if file.is_file() else None)


def state_path(home):
    return home / "engines" / "active.json"


def state(home):
    path = state_path(home)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_bytes())
        for key in ("active", "previous", "hold"):
            if data.get(key):
                updates.version(data[key])
        return data
    except (AttributeError, ValueError, OSError):
        raise ValueError("引擎选择记录损坏，请检查 engines/active.json。") from None


def current(home):
    try:
        selection = state(home)
    except ValueError:
        return ""
    if "active" in selection:
        return selection["active"]
    for ver in (r.LEGACY_VERSION, r.WORKER_VERSION):
        if r.worker_path(home, ver).is_file():
            return ver
    return ""


def babel_version(home, ver):
    root = r.worker_path(home, ver).parent / "_internal"
    for meta in root.glob("babeldoc-*.dist-info/METADATA"):
        return meta.parent.name.split("-", 1)[1].removesuffix(".dist-info")
    return "未知"


def release_manifest(path):
    return dict(worker=r.WORKER_VERSION, babeldoc=r.BABEL_VERSION, protocol=1, min_app="2.8.8",
                name=r.WORKER_ARCHIVE, sha256=r.WORKER_SHA256, size=path.stat().st_size)


def check():
    """A worker release can be newer than its host app and need not be GitHub's latest app release."""
    best = bundled()
    releases = json.loads(updates.fetch(INDEX))
    if not isinstance(releases, list):
        raise ValueError("引擎发布列表无效")
    for release in releases:
        tag = release.get("tag_name", "")
        if release.get("draft") or release.get("prerelease") or not re.fullmatch(r"(?:worker-)?v\d+\.\d+\.\d+", tag):
            continue
        files = {a["name"]: a for a in release["assets"]}
        if MANIFEST not in files:
            continue
        base = f"{updates.PROJECT}/releases/download/{tag}/"
        raw = updates.fetch(base + MANIFEST)
        if files[MANIFEST].get("digest") != "sha256:" + hashlib.sha256(raw).hexdigest():
            raise ValueError("引擎清单与 GitHub 校验值不一致")
        info = json.loads(raw)
        ver, babel = info["worker"], info["babeldoc"]
        updates.version(babel)
        if (info["protocol"] != 1 or updates.newer(info["min_app"], __version__)
                or not updates.newer(ver, best.worker)):
            continue
        name = f"BabelDocWorker-{ver}-Windows-x64.zip"
        asset = files.get(name, {})
        if (info["name"] != name or asset.get("size") != info["size"] or not 0 < info["size"] <= r.MAX_DOWNLOAD
                or not re.fullmatch("[a-f0-9]{64}", info["sha256"])
                or asset.get("digest") != "sha256:" + info["sha256"]):
            raise ValueError("引擎版本、大小或 SHA-256 与发布记录不符")
        best = Package(ver, babel, info["sha256"], info["size"], base + name)
    return best


def probe(exe, worker, babel):
    # No API calls or model downloads during activation.
    if worker == r.LEGACY_VERSION:
        if not exe.is_file() or not (exe.parent / "_internal/python312.dll").is_file():
            raise ValueError("旧引擎不完整")
        return
    result = subprocess.run([str(exe), "--version-json"], cwd=exe.parent, timeout=60,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"), capture_output=True)
    if result.returncode or not result.stdout.strip():
        raise ValueError("新版引擎启动自检失败，原引擎已保留")
    data = json.loads(result.stdout.strip().splitlines()[-1])
    if (data.get("worker"), data.get("babeldoc"), data.get("protocol")) != (worker, babel, 1):
        raise ValueError("翻译引擎自检版本或协议不匹配")


def fingerprint(exe):
    if os.name == "nt" and exe.resolve().drive.endswith(":"):
        exe = Path("\\\\?\\" + str(exe.resolve()))
    h = hashlib.sha256()
    for p in sorted(exe.parent.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(p.relative_to(exe.parent).as_posix().encode("utf8") + b"\0")
            with p.open("rb") as f:
                h.update(hashlib.file_digest(f,"sha256").digest())
    return h.hexdigest()


def install(home, pkg, cancel, progress, *, busy=lambda: False):
    if busy():
        raise ValueError("翻译进行中，请在任务结束后切换")
    record = state(home)
    previous = current(home)
    if previous and not updates.newer(pkg.worker, previous):
        raise ValueError("已在使用相同或更高版本。降级请使用回退功能。")
    archive = pkg.local
    if archive is None:
        if not pkg.size:
            raise ValueError("未找到随包引擎，请从完整安装包或便携版重新获取")
        asset = updates.Asset(pkg.name, pkg.url, pkg.sha, pkg.size, pkg.worker)
        archive = updates.download(asset, home, cancel, lambda n: progress(
            {"phase":"download","text":f"正在下载引擎 {pkg.worker}","percent":n}))
    if archive.stat().st_size != pkg.size or not 0 < pkg.size <= r.MAX_DOWNLOAD:
        raise ValueError("引擎文件长度不符")
    progress({"phase":"verify","text":"校验翻译引擎与运行库…","percent":None})
    fingerprints = {}
    if previous:
        prior = r.worker_path(home, previous)
        if prior.is_file():
            fingerprints[previous] = fingerprint(prior)
            known = record.get("hashes", {}).get(previous)
            if known and known != fingerprints[previous]:
                raise ValueError("当前引擎文件变化，无法保证回退，请检查文件")
        else:
            previous = ""
    def inspect(exe):
        probe(exe, pkg.worker, pkg.babel)
        fingerprints[pkg.worker] = fingerprint(exe)
        if busy():
            raise ValueError("任务已开始，未切换引擎")
    if not previous and not record:
        atomic_json(state_path(home), dict(active="", previous="", hold="", hashes={}))
    path = r.unpack_worker(archive, home, pkg.sha, cancel, progress, version=pkg.worker, inspect=inspect)
    if cancel.is_set() or busy():
        raise InterruptedError("未切换引擎")
    atomic_json(state_path(home), dict(active=pkg.worker, previous=previous, hold="", hashes=fingerprints))
    return path


def rollback(home, cancel, busy=lambda: False):
    record = state(home)
    prev = record.get("previous")
    if not prev or busy():
        raise ValueError("无可回退版本或正在翻译")
    target = r.worker_path(home, prev)
    if not target.is_file() or fingerprint(target) != record["hashes"][prev]:
        raise ValueError("回退版本缺失或文件被修改，当前引擎保持不变")
    probe(target, prev, babel_version(home, prev))
    if cancel.is_set() or busy():
        raise InterruptedError("已取消切换")
    atomic_json(state_path(home), dict(active=prev, previous="", hold=record["active"], hashes=record["hashes"]))
    return target
