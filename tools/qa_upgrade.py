"""Isolated Windows acceptance. Pass historical source ZIPs with their matching installers alongside."""
from __future__ import annotations
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import closing

if not __debug__:
    raise SystemExit("Run without -O")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from zotero_mineru import __version__
from zotero_mineru.config import Config
from zotero_mineru.upgrade import DB, MARKER
from tools.package_release import digest

HISTORY = {
    "2.9.0": "0fdc5c3b2937696cbed335dc9ad434fea66bc88d016d2e4000aa79d27967c00f",
    "2.8.14": "40f483623af1cb0e25990e6ce82bd1eac7e7f1839eda539dc4a2214c091c44f1",
    "2.8.13": "2ac2f91a69d8c9794466505818d25062ff0ef4ca29a54f8057136e6160de4f8e",
    "2.8.9": "b19d5ff227d162fd4ff0d024181af9f1d2db6b266098cefbb241a6c6726cbc3a",
    "2.8.12": "90921b58ab8f8b2ba1c17d5566bec36aeea249260729ddf83e79c647a1a19af1",
    "2.8.11": "fc9dc4e6869f7fb1e28892e9ab09ef9db1eabbccbb950ec6d870dac6eabb62b1",
    "2.8.8": "26b5d320661bcce2e7633a7c6ced03c4b870111727c8330e1fd1a7a5a754b8b0",
    "2.8.7": "818e792838c0f1a767d54e3135ba4fbd6b6068933d55ff99f76ed18a22076843",
    "2.8.5": "c8fbccbf184c0423d1e238ebf5a7391e7bd87c1e85c5b54b59a17a5c00cf9a8e",
    "2.8.6": "59ef01c33e84a801ee6fbabee63a6328c67113bb0ca156e24c861954881539e0",
}
INSTALLERS = {
    "2.9.0": ("3e828f198c3ec57be6ad80b1ef3bd1dcf049387be73f80987c757ba34209774f",
              "f0a63b907d4028bfc127b64cd96fb253ccf612eeb684b2cf7c95017dbf58a10f"),
    "2.8.14": ("e78eff217ef18966bb269c7ebfd4dfa0177e87665d3b1157e9e3332ec3ec9a81",
               "7b24a67f4839eb9922e1e56ec7ff9f6232c9a7a43501fce8decd5b7b992b0f9f"),
    "2.8.13": ("8f6ae2f03e254c550e512a52bdb66b7cd761f6174f83a2d3a892c54ef1265e5c",
               "60c05c109d4bd3c6be60d70a054cada880763ecf296b6b89f5d0415360e05db0"),
    "2.8.9": ("8a716faf3467ec0c3a4b39c6bbf47fc31c09088677c406e9d2de39e941f58abc",
              "48e59cc05b5dd5b8f1b7f5046112588d4a23d0bbc746b9b05ef4a2f3390e1be1"),
    "2.8.12": ("3b5d38d7cc54de64a24d6db3d7c5458e6ae8e97c64eaa3e209f45b3ecf2dceee",
               "1e79ee5302f5a898ef9ecf1223515533f6737313cdcff6704fd3e210d723591e"),
    # SHA-256 of the historical installer and its installed executable.
    "2.8.11": ("e2142fb071ee47275cf65a3ac858c7d821ba35eab0c9b7f91b0fc9567838ee7e",
               "dd782fcd8b722036772390de2e763e7e6cc345c76b9419b02a9e832d6a1abc25"),
    "2.8.7": ("0b096061fb6f46e1ef59c75ca83f9712bd28bb44a11ba88ce2a0871a5995280a",
              "458882a21ab370c3fbcce49c97177c169f6264a521bc4f08ae6e783ce826cbe9"),
    "2.8.8": ("b4a90958d6ff23ac46ea8cb4c18d7950c76397fcb29c47f40762aeed9f711883",
              "e597cb52ec7fa6697b38281686eb481053d37df2c2cee03199bccd87f8ad32c2"),
}
DIST = ROOT / "dist"
SETUP = DIST / f"PaperSail-{__version__}-Setup-x64.exe"
PORTABLE = DIST / f"PaperSail-{__version__}-Portable-x64.zip"
ROWS = 1000


def legacy(src, version, folder):
    assert digest(src) == HISTORY[version]
    mods = []
    with zipfile.ZipFile(src) as archive:
        for name in ("config", "store"):
            module = folder / f"old_{name}.py"
            module.write_bytes(archive.read("zotero_mineru/" + name + ".py"))
            spec = importlib.util.spec_from_file_location(f"old_{name}", module)
            obj = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(obj)
            mods.append(obj)
    return mods


def snapshot(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        base = {"jobs", "selections", "translations", "summaries", "research", "tracking", "scholar_cache", "kv"}
        assert set(tables) in (base, base | {"mineru_batches", "mineru_parts"})
        return {name: [dict(row) for row in db.execute(f"SELECT * FROM {name} ORDER BY 1")] for name in tables}


def seed(config, store, home):
    cfg = config.Config(home)
    cfg.data.update(collections=["ABCDEF12", "中文分类"], model="pipeline", ocr=True, formula=False,
                    storage_mode="link", export_copy=True, output_root=str(home.parent/"论文输出"),
                    llm_models={"deepseek": "custom-model", "ollama": "local-model"},
                    llm_bases={"deepseek": "https://example.invalid/v1"}, summary_auto=True, research_enabled=True,
                    research_roots=["ABCDEF12"], tracking_interval_days=19, translate_qps=11, translate_mono=True,
                    resume_switch=True, zotero_port=40399)
    cfg.token = "test-token-测试"
    cfg.llm_keys = {"deepseek": "test-甲", "openai": "test-乙"}
    cfg.scholar_keys = {"s2": "test-1", "openalex": "test-2"}
    cfg.save()
    raw = json.loads(cfg.path.read_bytes())
    raw["extension_setting"] = {"value": "自定义配置"}
    cfg.path.write_text(json.dumps(raw), encoding="utf-8")
    files = [home/"翻译术语表.csv", home/"work"/"paused"/"chunk.zip", home/"engines"/"2.8.4"/"cache.bin",
             home.parent/"论文输出"/"MD_测试.md", home.parent/"论文输出"/"研究地图"/"RES_试验.md"]
    for n, file in enumerate(files):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(f"示例 {n}".encode())
    saved = store.Store(home/DB)
    with saved.db as db:
        for i in range(ROWS):
            key = f"K{i:07}"
            stage = ["done", "failed", "queued", "attach"][i%4]
            db.execute("INSERT INTO jobs(key,title,creator,stage,resume_stage,batch_id,parts,pdf_key,markdown,result_key,"
                       "options,attempts,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (key, f"论文{i}", "甲", stage, "parsing", f"B{i}", '[{"part":1}]',"PDFKEY01",
                        str(files[3]), "RESULT01", '{"ocr":true}', 2, i+22, i+33))
            if "source_sha" in store.FIELDS:
                db.execute("UPDATE jobs SET source_sha=?,waits=?,exported=?,attach_mode=? WHERE key=?",
                           ("a"*64, 8, "saved", "import", key))
            db.execute("INSERT INTO selections VALUES(?,?)", (key,i%2))
            db.execute("INSERT INTO summaries(key,stage,title,file,card,note_key,created,updated) VALUES(?,?,?,?,?,?,?,?)",
                       (key,stage,"试验",str(files[3]),'{"a":"b"}',"NOTEKE01",i+1,i+2))
            db.execute("INSERT INTO translations(key,stage,file,mono,meta,created,updated) VALUES(?,?,?,?,?,?,?)",
                       (key,stage,"双语.pdf","译文.pdf",'{"warnings":["x"]}',i+1,i+2))
        db.execute("INSERT INTO research(key,name,path,fingerprint,report) VALUES('A','文献',?,'fp','{}')",
                   (str(files[-1]),))
        db.execute("INSERT INTO tracking(key,runs,seen,cache) VALUES('A','[1]','[2]','{}')")
        db.execute("INSERT INTO scholar_cache VALUES('ID','{}',123)")
        db.execute("INSERT INTO kv VALUES('last','42')")
    saved.close()
    return cfg, snapshot(home/DB), {file:digest(file) for file in files}


def compare(home, old):
    cfg, tables, files = old
    after = Config(home)
    assert not after.load_error
    for key, value in cfg.data.items():
        assert after.data[key] == value, key
    assert after.token == cfg.token and after.llm_keys == cfg.llm_keys and after.scholar_keys == cfg.scholar_keys
    assert after.pairing == cfg.pairing
    assert json.loads(after.path.read_bytes())["extension_setting"] == {"value": "自定义配置"}
    now = snapshot(home / DB)
    added = set(now) - set(tables)
    assert added in (set(), {"mineru_batches", "mineru_parts"})
    assert all(not now[t] for t in added)
    assert after.data["mineru_concurrency"] == cfg.data.get("mineru_concurrency", 20)
    for table, rows in tables.items():
        assert len(now[table]) == len(rows)
        for original, current in zip(rows, now[table]):
            assert original.items() <= current.items(), table
    assert all(digest(p) == sha for p,sha in files.items())


def scenario(tmp, version, archive, installed):
    home = tmp / "旧数据"
    env = dict(os.environ, MINERU_ZOTERO_HOME=str(home), APPDATA=str(tmp), LOCALAPPDATA=str(tmp),
               TEMP=str(tmp), TMP=str(tmp), USERPROFILE=str(tmp), PAPERSAIL_QA="isolated",
               QT_QPA_PLATFORM="offscreen", PYINSTALLER_RESET_ENVIRONMENT="1")
    def run(*args, fail=False):
        code = subprocess.run([str(a) for a in args], cwd=tmp, env=env, timeout=100).returncode
        assert (code != 0) == fail, (args[0], code, fail)
    program = tmp / "安装 目录" if installed else tmp / "便携 目录"
    exe = program / "PaperSail.exe"
    old = seed(*legacy(archive, version, tmp), home)
    settings = (home/"settings.json").read_bytes()
    def setup(fail=False):
        run(SETUP, "/VERYSILENT", "/SP-", "/SUPPRESSMSGBOXES", "/NOICONS", "/NORESTART",
            "/DIR="+str(program), "/LOG="+str(tmp/"setup.log"), fail=fail)
    if installed:
        if version in INSTALLERS:
            prior = archive.with_name(f"PaperSail-{version}-Setup-x64.exe")
            setup_sha, exe_sha = INSTALLERS[version]
            assert digest(prior) == setup_sha
            run(prior, "/VERYSILENT", "/SP-", "/SUPPRESSMSGBOXES", "/NOICONS", "/NORESTART",
                "/DIR="+str(program), "/LOG="+str(tmp/"old-setup.log"))
            assert digest(exe) == exe_sha
            assert (program/"installed-version.txt").read_text() == version
        if version == "2.8.5":
            (home/"application.lock").write_text("busy")
            setup(fail=True)
            assert not exe.exists()
            (home/"application.lock").unlink()
            (home/"settings.json").write_bytes(b"{")
            setup(fail=True)
            assert not exe.exists()
            (home/"settings.json").write_bytes(settings)
        setup()
        assert (program/"unins000.exe").is_file()
        assert (home/"settings.json").read_bytes() == settings
    else:
        with zipfile.ZipFile(PORTABLE) as z:
            assert all((program/f).resolve().is_relative_to(program) for f in z.namelist())
            z.extractall(program)
    assert digest(exe) == digest(DIST/"PaperSail.exe")
    from zotero_mineru.resources import WORKER_ARCHIVE,WORKER_SHA256
    assert digest(program/WORKER_ARCHIVE)==WORKER_SHA256
    assert json.loads((program/"engine.json").read_bytes())["babeldoc"]=="0.8.2"
    assert digest(program/"mineru-zotero-bridge.xpi") == digest(DIST/"mineru-zotero-bridge.xpi")
    compare(home, old)
    run(exe, "--migrate-only", "--data-dir", home)
    compare(home, old)
    backups = list((home/"backups").iterdir())
    assert len(backups)==1 and (backups[0]/"settings.json").read_bytes()==settings
    assert snapshot(backups[0]/DB) == old[1]
    assert json.loads((home/MARKER).read_bytes())["version"] == __version__
    with closing(sqlite3.connect(home/DB)) as db:
        assert {"source_sha","waits","exported","attach_mode"} <= {r[1] for r in db.execute("PRAGMA table_info(jobs)")}
        db.execute("INSERT INTO kv VALUES('post_upgrade','43')")
        db.commit()
    old[1]["kv"].append({"name":"post_upgrade","value":"43"})
    if installed:
        (program/"保留我的文件.txt").write_bytes(b"user owned")
        setup()
    run(exe, "--migrate-only", "--data-dir", home)
    compare(home,old)
    assert list((home/"backups").iterdir())==backups
    if installed:
        run(program/"unins000.exe","/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART")
        for _ in range(50):
            if not exe.exists() and not any(tmp.glob("is-*-uninstall.tmp")):
                break
            time.sleep(.1)
        assert not exe.exists() and (program/"保留我的文件.txt").read_bytes()==b"user owned"
        compare(home,old)
    print(version, "setup/repair/uninstall" if installed else "portable/restart",
          "settings",len(old[0].data),"tables",len(old[1]),"prior rows",sum(map(len,old[1].values()))-1,
          "+1 after upgrade; secrets, pairing, work, outputs and original backup OK",flush=True)


if __name__ == "__main__":
    if len(sys.argv)<2:
        raise SystemExit("qa_upgrade.py <PaperSail-2.8.8-source.zip> [other historical archives]")
    for archive in sys.argv[1:]:
        version = next(k for k,v in HISTORY.items() if digest(Path(archive)) == v)
        for installed in (False, True):
            with tempfile.TemporaryDirectory(prefix="PaperSail-") as folder:
                scenario(Path(folder).resolve(), version, Path(archive), installed)
