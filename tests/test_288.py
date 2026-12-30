"""Versioned engine activation, independent feed and 0.8.2 translator integration."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from zotero_mineru import engine_updates as eu, resources as r
from translate_worker.worker import translate_entries


class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = h = Path(tmp.name)
        self.cancel = threading.Event()
        self.progress = lambda _: None
        old = r.worker_path(h, "2.8.4")
        old.parent.mkdir(parents=True)
        old.write_bytes(b"old")
        (old.parent/"_internal").mkdir()
        (old.parent/"_internal/python312.dll").write_bytes(b"runtime")
        self.old = old
        package = h / "engine.zip"
        with zipfile.ZipFile(package,"w") as z:
            z.writestr("BabelDocWorker/BabelDocWorker.exe", b"new")
            z.writestr("BabelDocWorker/_internal/python312.dll", b"newruntime")
        self.pkg = eu.Package("2.8.8","0.8.2",hashlib.sha256(package.read_bytes()).hexdigest(),
                              package.stat().st_size,local=package)

    def activate(self, **options):
        return eu.install(self.home, self.pkg, self.cancel, self.progress, **options)

    def test_idle_required_before_commit(self):
        from unittest.mock import Mock
        with patch.object(eu,"probe"),self.assertRaises(ValueError):
            self.activate(busy=Mock(side_effect=[False,True]))
        self.assertEqual(r.installed_worker(self.home),self.old)

    def test_bad_binary_never_activated(self):
        with patch.object(eu,"probe",side_effect=ValueError),self.assertRaises(ValueError):
            self.activate()
        self.assertEqual(r.installed_worker(self.home),self.old)
        self.assertFalse(r.worker_path(self.home,'2.8.8').exists())

    def test_abort_after_verification(self):
        with patch.object(eu,"probe",side_effect=lambda *_:self.cancel.set()),self.assertRaises(InterruptedError):
            self.activate()
        self.assertEqual(r.installed_worker(self.home),self.old)

    def test_commit_failure_keeps_prior(self):
        with patch.object(eu,"probe"),patch.object(eu,"atomic_json",side_effect=OSError),self.assertRaises(OSError):
            self.activate()
        self.assertEqual(r.installed_worker(self.home), self.old)

    def test_roll_back_and_manual_reapply(self):
        with patch.object(eu,"probe"):
            new=self.activate()
            self.assertEqual(r.installed_worker(self.home),new)
            self.assertEqual(eu.rollback(self.home,self.cancel),self.old)
            self.assertEqual(eu.state(self.home)["hold"],"2.8.8")
            self.activate()
            self.assertFalse(eu.state(self.home)["hold"])
            with self.assertRaises(ValueError):
                self.activate()

    def test_rollback_detects_tampering(self):
        with patch.object(eu,"probe"):
            self.activate()
            self.old.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                eu.rollback(self.home,self.cancel)
        self.assertEqual(eu.current(self.home),"2.8.8")

    def test_engine_version_not_read_from_untrusted_path(self):
        eu.state_path(self.home).write_text('{"active":"../outside"}')
        with self.assertRaises(ValueError):
            eu.state(self.home)
        self.assertFalse(r.installed_worker(self.home).is_file())

    @property
    def next_worker(self):
        major, minor, build = eu.updates.version(r.WORKER_VERSION)
        return f"{major}.{minor}.{build+1}"

    def feed(self, info=None, release=None, digest=None):
        doc=dict(worker=self.next_worker,babeldoc="0.9.1",min_app="2.8.8",protocol=1,sha256="a"*64,
                 name=f"BabelDocWorker-{self.next_worker}-Windows-x64.zip",size=123)
        doc.update(info or {})
        raw=json.dumps(doc).encode()
        item=dict(tag_name=f"worker-v{self.next_worker}",assets=[dict(name="engine.json",
            digest=digest or ("sha256:"+hashlib.sha256(raw).hexdigest())),
            dict(name=doc["name"],size=123,digest="sha256:"+"a"*64)])
        item.update(release or {})
        with patch.object(eu.updates,"fetch",side_effect=[json.dumps([item]).encode(),raw]):
            return eu.check()

    def test_independent_feed(self):
        pkg=self.feed()
        self.assertEqual(pkg.worker,self.next_worker)
        self.assertIn(f'/worker-v{self.next_worker}/',pkg.url)
        self.assertEqual(pkg.babel,"0.9.1")

    def test_incompatible_feed(self):
        current = eu.updates.__version__
        major, minor, patch = eu.updates.version(current)
        self.assertEqual(self.feed(dict(min_app=current)).worker,self.next_worker)
        for opts in (dict(protocol=2),dict(min_app=f"{major}.{minor}.{patch+1}"),dict(worker="2.8.0")):
            self.assertEqual(self.feed(opts).worker, r.WORKER_VERSION)

    def test_skip_drafts_and_untrusted_tags(self):
        for opts in (dict(prerelease=True),dict(draft=True),dict(tag_name="../")):
            self.assertEqual(self.feed(release=opts).worker, r.WORKER_VERSION)

    def test_invalid_package(self):
        for opts in (dict(size=124),dict(sha256="b"*64),dict(name='../worker.zip')):
            with self.assertRaises(ValueError):
                self.feed(opts)
        with self.assertRaises(ValueError):
            self.feed(digest="bad")

    def test_preserve_references_in_batch(self):
        refs="[12] A. Brown 2019. [13] C. Liu 2020."
        prompt='Example [{"id":1,"input":"a"}]\nTranslate '+json.dumps([dict(id=3,input=refs),dict(id=8,input='fracture')])
        def send(s):
            self.assertNotIn('Brown',s)
            return '[{"id":8,"output":"断裂"}]'
        data=json.loads(translate_entries(prompt,send,True))
        self.assertIn('\n[13]', data[0]['output'])
        self.assertEqual(data[1],{"id":8,"output":"断裂"})

    def test_keep_inline_citations_and_equations(self):
        line="According to [3] and [4] (2019), see {v1}."
        self.assertEqual(translate_entries(line,lambda text:"translated "+text,True),"translated "+line)

    def test_version_mismatch(self):
        with patch.object(eu.subprocess,"run") as run:
            run.return_value.returncode=0
            run.return_value.stdout=b'{"worker":"2.8.8","babeldoc":"0.6.4","protocol":1}'
            with self.assertRaises(ValueError):
                eu.probe(self.old,"2.8.8","0.8.2")
