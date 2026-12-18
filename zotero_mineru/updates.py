"""Read-only release checks, bounded verified downloads and explicit installer hand-off."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.parse import urlparse
import zipfile

import requests

from . import __version__
from .resources import REPOSITORY

PROJECT = f"https://github.com/{REPOSITORY}"
LATEST = PROJECT + "/releases/latest"
API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
PLUGIN = "mineru-zotero-bridge.xpi"
PLUGIN_ID = "mineru-bridge@local.zotero"
PLUGIN_VERSION = "2.3.4"
UPDATE_URL = LATEST + "/download/updates.json"
LIMIT = 512 * 1024 * 1024


def version(v):
    match = re.fullmatch(r"v?([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})", str(v))
    if not match:
        raise ValueError("版本号格式无效")
    return tuple(map(int, match.groups()))


def newer(remote, local):
    return version(remote) > version(local)


def check_due(settings, last):
    return settings["check_updates"] and time.strftime("%Y-%m-%d") != last


def bridge_state(info):
    if not info or not info.get("version"):
        return "未检测到可用插件", False
    try:
        outdated = newer(PLUGIN_VERSION, info["version"])
    except ValueError:
        return "未识别插件版本，请在 Zotero 中核对", False
    from .config import BRIDGE_PROTOCOL
    protocol = info.get("protocol", 0)
    if newer(info["version"], PLUGIN_VERSION):
        return f"已安装 {info['version']} · 高于随包版本，保留现有插件", False
    need = outdated or protocol < BRIDGE_PROTOCOL
    return f"已安装 {info['version']} · " + (f"请更新至 {PLUGIN_VERSION}" if need else "已匹配"), need


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    sha: str
    size: int
    version: str


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    setup: Asset | None
    portable: Asset | None
    plugin: Asset | None


def stream(url, maximum):
    for _ in range(5):
        p = urlparse(url)
        if p.scheme != "https" or p.hostname not in ("api.github.com", "github.com",
                "release-assets.githubusercontent.com", "objects.githubusercontent.com") or p.port not in (443, None):
            raise ValueError("更新地址不受信任")
        with requests.get(url, stream=True, allow_redirects=False, timeout=(6, 20),
                          auth=lambda r: r, headers={"User-Agent": f"PaperSail/{__version__}"}) as response:
            if response.is_redirect:
                url = response.headers["Location"]
                continue
            if response.status_code != 200:
                raise ValueError(f"GitHub 暂不可用（HTTP {response.status_code}）")
            received = 0
            for block in response.iter_content(128 * 1024):
                received += len(block)
                if received > maximum:
                    raise ValueError("下载内容超过大小限制")
                yield block
            return
    raise ValueError("更新下载重定向次数过多")


def fetch(url):
    return b"".join(stream(url, 1024 * 1024))


def check():
    meta = json.loads(fetch(API))
    tag = meta["tag_name"]
    version(tag)
    if meta.get("draft") or meta.get("prerelease"):
        raise ValueError("不使用草稿或预发布版本")
    ver = tag.removeprefix("v")
    base = PROJECT + "/releases/download/" + tag + "/"
    files = {a["name"]: a for a in meta["assets"]}
    sums = {}
    if "SHA256SUMS.txt" in files:
        for line in fetch(base + "SHA256SUMS.txt").decode("utf-8").splitlines():
            m = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?([^/\\\s]+)", line)
            if m:
                sums[m[2]] = m[1].lower()

    def asset(name, v, expected=None):
        if name not in files:
            return None
        record = files[name]
        size = record["size"]
        if not isinstance(size, int) or not 0 < size <= (2*1024*1024 if name == PLUGIN else LIMIT):
            raise ValueError("更新文件大小无效")
        digest = record.get("digest") or ""
        sha = digest.removeprefix("sha256:").lower() or sums.get(name)
        if not sha or not re.fullmatch("[a-f0-9]{64}", sha) or sums.get(name, sha) != sha:
            raise ValueError("更新包缺少有效校验值或校验值不一致")
        if expected and (expected["update_hash"] != "sha256:" + sha or expected["update_link"] != base + name):
            raise ValueError("插件更新清单与发布文件不一致")
        return Asset(name, base + name, sha, size, v)

    plugin = setup = portable = None
    if newer(ver, __version__):
        setup = asset(f"PaperSail-{ver}-Setup-x64.exe", ver)
        portable = asset(f"PaperSail-{ver}-Portable-x64.zip", ver)
    if "updates.json" in files and version(ver) >= version(__version__):
        doc = json.loads(fetch(base + "updates.json"))
        entry = doc["addons"][PLUGIN_ID]["updates"][0]
        version(entry["version"])
        plugin = asset(PLUGIN, entry["version"], entry)
    return Release(ver, (meta.get("body") or "")[:800], setup, portable, plugin)


def verify(file: Path, asset: Asset):
    if file.stat().st_size != asset.size:
        raise ValueError("文件长度不符")
    with file.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != asset.sha:
            raise ValueError("SHA-256 校验失败")
    if asset.name == PLUGIN:
        with zipfile.ZipFile(file) as z:
            if sorted(z.namelist()) != ["bootstrap.js", "bridge.js", "manifest.json"] or \
                    sum(f.file_size for f in z.infolist()) > 4*1024*1024:
                raise ValueError("插件内容异常")
            manifest = json.loads(z.read("manifest.json"))
            if manifest["applications"]["zotero"]["id"] != PLUGIN_ID or manifest["version"] != asset.version:
                raise ValueError("插件身份或版本不符")


def download(asset, home, cancel, progress):
    folder = home / "updates" / asset.version
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / asset.name
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        file = Path(tmp) / asset.name
        with file.open("wb") as f:
            for block in stream(asset.url, asset.size):
                if cancel.is_set():
                    raise InterruptedError("已取消下载")
                f.write(block)
                progress(f.tell()*100//asset.size)
        verify(file, asset)
        if cancel.is_set():
            raise InterruptedError("已取消下载")
        os.replace(file, target)
    return target


def launch(asset: Asset, path: Path):
    if not newer(asset.version, __version__) or asset.name != f"PaperSail-{asset.version}-Setup-x64.exe" \
            or path.name != asset.name:
        raise ValueError("禁止降级或启动非安装包")
    verify(path, asset)
    # Visible, consented setup. No elevation, no automatic silent installation.
    subprocess.Popen([str(path)], cwd=path.parent, env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))


def busy(window):
    if window._watching or window.engine.watching or window.engine.manual or window.summarizer.reading \
            or window.researcher.running or window._research.get("running") or window.translator.process \
            or (window._engine_installer and window._engine_installer.is_alive()):
        return True
    if any(not worker.commands.empty() for worker in
           (window.engine, window.summarizer, window.translator, window.researcher)):
        return True
    with window.store.lock:
        return any(window.store.db.execute(
            f"SELECT 1 FROM {table} WHERE stage NOT IN ('done','failed') LIMIT 1").fetchone()
            for table in ("summaries", "translations"))
