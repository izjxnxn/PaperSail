"""Offline preflight and first-start migration. Call only under the shared 2.x application lock."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from . import __version__
from .config import Config, atomic_json
from .store import Store

DB = "jobs-v2.sqlite3"
FILES = ("settings.json", "bridge.json", "翻译术语表.csv", DB)
MARKER = "data-version.json"


def snapshot(home: Path, root: Path | None = None) -> Path:
    root = root or home / "backups"
    root.mkdir(exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix=f"before-{__version__}-", dir=root))
    for name in FILES:
        src = home / name
        if not src.exists():
            continue
        if name == DB:
            # Includes committed WAL pages, even after a crash.
            with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as db, \
                    closing(sqlite3.connect(backup / DB)) as dest:
                db.backup(dest)
                if dest.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("旧任务库校验未通过")
        else:
            shutil.copy2(src, backup / name)
            if src.read_bytes() != (backup / name).read_bytes():
                raise OSError("备份校验失败")
    return backup


def validate(home: Path):
    cfg = Config(home)
    if cfg.load_error:
        raise ValueError(cfg.load_error)
    store = Store(home / DB)
    try:
        if store.db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("升级后任务库校验未通过")
    finally:
        store.close()
    return cfg


def preflight(home: Path, backup: Path | None):
    """Exercise a migration on disposable files. Never call the bridge or a background worker."""
    with tempfile.TemporaryDirectory(dir=home, prefix="upgrade-check-") as scratch:
        test = Path(scratch)
        if backup:
            for name in FILES:
                if (backup / name).exists():
                    shutil.copy2(backup / name, test / name)
        original = validate(test)
        original.save()
        after = Config(test)
        if after.load_error or any(getattr(original, k) != getattr(after, k)
                                   for k in ("data", "token", "llm_keys", "scholar_keys", "pairing")):
            raise ValueError("配置或密钥回读失败")


def restore(home: Path, backup: Path, existing: set[str]):
    # Called only for an uncommitted migration, before any workers or edits can run.
    for name in ("settings.json", "bridge.json", DB):
        dst = home / name
        if name == DB:
            for suffix in ("-wal", "-shm", "-journal"):
                (home / (name + suffix)).unlink(missing_ok=True)
        if name in existing:
            temp = home / (name + ".restore")
            shutil.copy2(backup / name, temp)
            os.replace(temp, dst)
        else:
            dst.unlink(missing_ok=True)


def prepare(home: Path, *, probe=False):
    home.mkdir(parents=True, exist_ok=True)
    marker = home / MARKER
    info = json.loads(marker.read_text("utf-8")) if marker.exists() else {}
    if info.get("version") and tuple(map(int, info["version"].split("."))) > tuple(map(int, __version__.split("."))):
        raise ValueError("已存在更高版本的数据，请勿降级。")
    existing = {name for name in FILES if (home / name).exists()}
    if info.get("version") == __version__ and not probe:
        config = Config(home)
        if config.load_error:
            raise ValueError(config.load_error)
        return config
    if probe:
        with tempfile.TemporaryDirectory(dir=home, prefix="verify-") as scratch:
            preflight(home, snapshot(home, Path(scratch)) if existing else None)
        return None
    backup = snapshot(home) if existing else None
    preflight(home, backup)
    try:
        cfg = validate(home)
        cfg.save()
        check = Config(home)
        if check.load_error or check.pairing != cfg.pairing or check.token != cfg.token or \
                check.data != cfg.data or check.llm_keys != cfg.llm_keys or check.scholar_keys != cfg.scholar_keys:
            raise ValueError("升级后配置校验失败")
        atomic_json(marker, {"version": __version__, "backup": backup.name if backup else None})
        return cfg
    except Exception:
        if backup:
            restore(home, backup, existing)
        raise
