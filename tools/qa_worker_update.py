"""Offline integration using genuine ZIPs, a simulated future GitHub release and a disposable home."""
from pathlib import Path
from unittest.mock import patch
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from zotero_mineru import engine_updates as eu, resources as r, updates
from zotero_mineru.translation import engine_command
from zotero_mineru.config import Config

def check(home, legacy, bundle):
    cancel = threading.Event()
    with patch.dict(os.environ, MINERU_ZOTERO_HOME=str(home)):
        cfg = Config(home)
        cfg.save()
        saved = cfg.path.read_bytes()
        r.unpack_worker(legacy, home, r.LEGACY_SHA256, cancel, version=r.LEGACY_VERSION)
        old = r.worker_path(home, r.LEGACY_VERSION)
        assert engine_command()==[str(old)]
        pkg = eu.bundled(bundle)
        progress=[]
        def selfcheck(path, version):
            q = subprocess.run([path, "--check"], capture_output=True,timeout=120,
                               creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            last=json.loads(q.stdout.splitlines()[-1])
            assert q.returncode == 0 and last["type"]=="ready" and last["babeldoc"]==version
            print("self-check",version,last["fonts"],flush=True)
        selfcheck(old,"0.6.4")
        def transfer(url, maximum):
            assert url==pkg.url and maximum==pkg.size
            with pkg.local.open("rb") as f:
                while block:=f.read(262144):yield block
        from dataclasses import replace
        with patch.object(updates,"stream",transfer):
            path = eu.install(home,replace(pkg,local=None),cancel,progress.append)
        assert eu.current(home)==pkg.worker and engine_command()==[str(path)]
        assert eu.babel_version(home,pkg.worker)==pkg.babel
        assert eu.state(home)["previous"]=="2.8.4"
        assert old.exists() and path.exists()
        selfcheck(path, pkg.babel)
        assert eu.rollback(home,cancel)==old
        assert engine_command()==[str(old)] and eu.state(home)["hold"]==pkg.worker
        selfcheck(old, "0.6.4")
        assert eu.install(home,pkg,cancel,progress.append)==path
        assert eu.current(home)==pkg.worker and not eu.state(home)["hold"]
        assert cfg.path.read_bytes()==saved
        print(f"2.8.4 -> verified simulated download -> {pkg.worker} -> rollback -> offline {pkg.worker}, settings unchanged",flush=True)

if __name__=="__main__":
    assert __debug__ and os.environ["MINERU_ZOTERO_HOME"] and Path.home().is_relative_to(Path(os.environ["TEMP"]))
    with tempfile.TemporaryDirectory(prefix="worker-") as folder:
        check(Path(folder),Path(sys.argv[1]),ROOT/'dist')
