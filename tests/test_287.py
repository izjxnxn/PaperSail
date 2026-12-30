"""Release discovery, integrity, rollback and bridge compatibility against local fixtures only."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile

from zotero_mineru import updates as u, upgrade as m
from zotero_mineru.config import Config
from zotero_mineru.store import Store


major, minor, patch = u.version(u.__version__)
NEXT = f"{major}.{minor}.{patch + 1}"


class TestRelease(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.sha = hashlib.sha256(b"test").hexdigest()
        self.name = f"PaperSail-{NEXT}-Setup-x64.exe"
        self.asset = u.Asset(self.name, u.LATEST, self.sha, 4, NEXT)
        self.meta = dict(tag_name="v" + NEXT, assets=[
            dict(name=n, size=4, digest="sha256:"+self.sha) for n in
            (self.name, f"PaperSail-{NEXT}-Portable-x64.zip", u.PLUGIN, "updates.json")])
        self.plugin = dict(version="2.4.0", update_hash="sha256:"+self.sha,
                           update_link=u.PROJECT+f"/releases/download/v{NEXT}/"+u.PLUGIN)

    def release(self):
        manifest = {"addons":{u.PLUGIN_ID:{"updates":[self.plugin]}}}
        with mock.patch.object(u,"fetch",side_effect=[json.dumps(self.meta),json.dumps(manifest)]):
            return u.check()

    def test_version_and_daily(self):
        self.assertTrue(u.newer("v2.10.1","2.9.9"))
        self.assertFalse(u.newer("2.8.8","2.8.8"))
        self.assertFalse(u.newer("2.8.6","2.8.8"))
        for item in ("test","1.2.3-rc", "2.8.8/../../",None):
            with self.assertRaises(ValueError):
                u.version(item)
        self.assertTrue(u.check_due({"check_updates": True}, ""))
        self.assertFalse(u.check_due({"check_updates": True}, time.strftime("%Y-%m-%d")))
        self.assertFalse(u.check_due({"check_updates": False}, ""))

    def test_three_assets(self):
        release = self.release()
        self.assertEqual(release.setup.sha,self.sha)
        self.assertEqual(release.plugin.version,"2.4.0")
        self.assertTrue(release.portable.url.endswith("Portable-x64.zip"))
        self.assertTrue(release.setup.url.startswith(u.PROJECT + f"/releases/download/v{NEXT}/"))

    def test_same_main_new_plugin(self):
        self.meta["tag_name"] = "v" + u.__version__
        self.plugin["update_link"] = self.plugin["update_link"].replace(NEXT, u.__version__)
        release = self.release()
        self.assertIsNone(release.setup)
        self.assertEqual(release.plugin.version,"2.4.0")

    def test_unsupported_and_older(self):
        for k in ("draft","prerelease"):
            self.meta[k] = True
            with self.assertRaises(ValueError):
                self.release()
            self.meta[k] = False
        self.meta["tag_name"]="v2.8.5"
        release = self.release()
        self.assertFalse(any((release.setup,release.portable,release.plugin)))

    def test_unsigned_missing_or_mismatched_digest(self):
        self.plugin["update_hash"]="sha256:"+"0"*64
        with self.assertRaises(ValueError):
            self.release()
        self.meta["assets"][0].pop("digest")
        with self.assertRaisesRegex(ValueError,"校验值"):
            self.release()

    def test_untrusted_redirects(self):
        for url in ("http://github.com/test","https://github.com.other.invalid","file:///path"):
            with self.assertRaises(ValueError):
                list(u.stream(url, 123))
        with mock.patch.object(u.requests, "get") as get:
            response = get.return_value.__enter__.return_value
            response.is_redirect=True
            response.headers={"Location":"https://other.invalid"}
            with self.assertRaises(ValueError):
                list(u.stream(u.API, 123))
            self.assertEqual(get.call_count,1)

    def test_cancel_tamper_and_partial(self):
        event = threading.Event()
        for chunks in ([b"t"], [b"fail"], [b"testx"]):
            with mock.patch.object(u,"stream",return_value=chunks), self.assertRaises(ValueError):
                u.download(self.asset,self.home,event,lambda n:None)
        event.set()
        with mock.patch.object(u,"stream",return_value=[b"test"]), self.assertRaises(InterruptedError):
            u.download(self.asset,self.home,event,lambda n:None)
        self.assertFalse(list(self.home.rglob("*.exe")))

    def test_verify_again_before_launch(self):
        with mock.patch.object(u,"stream",return_value=[b"te",b"st"]):
            result = u.download(self.asset,self.home,threading.Event(),lambda n:None)
        with mock.patch.object(u.subprocess,"Popen") as popen:
            u.launch(self.asset,result)
            self.assertEqual(popen.call_args.args[0], [str(result)])
            result.write_bytes(b"oops")
            with self.assertRaises(ValueError):
                u.launch(self.asset,result)
            self.assertEqual(popen.call_count,1)

    def test_xpi_identity_and_version(self):
        target = self.home / u.PLUGIN
        for ident,version in ((u.PLUGIN_ID,u.PLUGIN_VERSION), ("wrong",u.PLUGIN_VERSION), (u.PLUGIN_ID,"1.0.0")):
            with zipfile.ZipFile(target,"w") as z:
                z.writestr("manifest.json",json.dumps({"applications":{"zotero":{"id":ident}},"version":version}))
                for js in ("bootstrap.js","bridge.js"):
                    z.writestr(js,"")
            asset = u.Asset(u.PLUGIN,u.LATEST,hashlib.sha256(target.read_bytes()).hexdigest(),
                            target.stat().st_size,u.PLUGIN_VERSION)
            if ident == u.PLUGIN_ID and version == u.PLUGIN_VERSION:
                u.verify(target,asset)
            else:
                with self.assertRaises(ValueError):
                    u.verify(target,asset)

    def test_bridge_version_independent_of_protocol(self):
        for v,p,want in (("2.3.1",5,True),("2.3.2",5,True),("2.3.3",5,True),("2.3.5",5,True),
                         ("2.3.6",5,True),("2.4.0",5,True),("2.5.0",5,False),("2.5.0",4,True),
                         ("2.3.4",5,True),("2.3.7",5,True),("2.4.1",5,True),("2.5.1",5,False),("unknown",5,False)):
            self.assertEqual(u.bridge_state({"version":v,"protocol":p})[1],want)


class TestMigration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        cfg = Config(self.home)
        cfg.token = "test-some-token"
        cfg.save()
        db = Store(self.home/m.DB)
        db.set_value("preserve",123)
        db.close()

    def test_sqlite_wal_included(self):
        with closing(sqlite3.connect(self.home/m.DB)) as live:
            live.execute("INSERT INTO kv VALUES('pending','42')")
            live.commit()
            backup = m.snapshot(self.home)
            with closing(sqlite3.connect(backup/m.DB)) as other:
                self.assertEqual(other.execute("SELECT value FROM kv WHERE name='pending'").fetchone()[0],"42")

    def test_preflight_or_invalid_pairing_never_overwrites(self):
        path = self.home/"bridge.json"
        path.write_bytes(b"{broken")
        settings = (self.home/"settings.json").read_bytes()
        with self.assertRaises(ValueError):
            m.prepare(self.home,probe=True)
        self.assertEqual(path.read_bytes(),b"{broken")
        self.assertEqual((self.home/"settings.json").read_bytes(),settings)
        self.assertFalse((self.home/m.MARKER).exists())

    def test_migration_commit_failure_rolls_back(self):
        raw = {k:(self.home/k).read_bytes() for k in ("settings.json","bridge.json")}
        def damage(*args):
            with closing(sqlite3.connect(self.home/m.DB)) as db:
                db.execute("DELETE FROM kv")
                db.commit()
            raise OSError("simulated failure before commit")
        with mock.patch.object(m,"atomic_json",side_effect=damage), self.assertRaises(OSError):
            m.prepare(self.home)
        for k,original in raw.items():
            self.assertEqual((self.home/k).read_bytes(),original)
        with closing(sqlite3.connect(self.home/m.DB)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM kv").fetchone()[0],1)
        self.assertFalse((self.home/m.MARKER).exists())
        self.assertEqual(m.prepare(self.home).token,"test-some-token")

    def test_corrupt_database_and_downgrade(self):
        path = self.home/m.DB
        path.write_bytes(b"invalid database")
        with self.assertRaises(sqlite3.DatabaseError):
            m.prepare(self.home)
        self.assertEqual(path.read_bytes(),b"invalid database")
        (self.home/m.MARKER).write_text(json.dumps({"version": NEXT}))
        with self.assertRaisesRegex(ValueError,"降级"):
            m.prepare(self.home)
