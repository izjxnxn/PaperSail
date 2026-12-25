"""v4 contract and adversarial tests. Only synthetic documents and loopback traffic."""
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import requests
from pypdf import PdfReader, PdfWriter

from test_core import Harness, PDF, real_pdf
from test_286 import base, advance_to
from zotero_mineru import pdf_splitter as split
from zotero_mineru.clients import MinerUClient, ServiceError
from zotero_mineru.config import mineru_limit
from zotero_mineru.markdown import fingerprint
from zotero_mineru.store import Store


def response(code, status=200, **extra):
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(dict(code=code, **extra)).encode()
    return r


class Contract(unittest.TestCase):
    def test_validation(self):
        c = MinerUClient("Bearer fake-only")
        item = {"data_id": "a", "name": "a.pdf"}
        with patch.object(c, "api") as call:
            for files in ([], [item]*51, [item, item], [dict(item, data_id="a"*129)],
                          [dict(item, data_id="a b")], [dict(item, name="b.txt")]):
                with self.assertRaises(ServiceError):
                    c.submit(files, {})
            for options in ({"language": "zz"}, {"model": "MinerU-HTML"}):
                with self.assertRaises(ServiceError):
                    c.submit([item], options)
            call.assert_not_called()
        self.assertEqual([mineru_limit(x) for x in (None, True, -2, 1, 19, 50, 75)], [20, 20, 1, 1, 19, 50, 50])

    def test_response_identity_and_headers(self):
        c = MinerUClient("Bearer test-only")
        for data in ({"batch_id": "X", "extract_result": []}, {"extract_result": [{}]},
                     {"extract_result": [{"data_id": "x"}]*2}):
            with patch.object(c.session, "request", return_value=response(0, data=data)) as send:
                with self.assertRaises(ServiceError):
                    c.results("Y")
                self.assertEqual(send.call_args.kwargs["headers"]["Authorization"], "Bearer test-only")
        for urls in ([], ["http://localhost/not-safe"], ["https://example.com/x"]*2):
            with patch.object(c, "api", return_value={"batch_id": "abc", "file_urls": urls}):
                with self.assertRaises(ServiceError):
                    c.submit([{"name": "file.pdf", "data_id": "x"}], {})

    def test_errors_and_retry_after(self):
        c = MinerUClient("test-token")
        for code, status in [("A0211", 401), ("A0211", 200), ("A0202", 403), (-60013, 403),
                             (-60012, 200), (-60018, 200), (-60009, 200), (429, 429)]:
            result = response(code, status)
            result.headers["Retry-After"] = "42"
            with patch.object(c.session, "request", return_value=result), self.assertRaises(ServiceError) as caught:
                c.results("abc")
            err = caught.exception
            self.assertEqual((err.code, err.auth), (str(code), code in ("A0211", "A0202")))
            if code in (-60009, 429):
                self.assertTrue(err.retryable)
                self.assertEqual(err.delay, 42)

    def test_no_fabricated_probe(self):
        c = MinerUClient("test-token")
        with patch("requests.get") as get, patch.object(c.session, "request") as call:
            self.assertIn("尚未验证", c.probe())
            self.assertNotIn("headers", get.call_args.kwargs)
            call.assert_not_called()


class PhysicalFiles(unittest.TestCase):
    def test_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "original.pdf"
            for count in [1, 160, 161, 200, 201, 320, 321, 401, 450, 600, 1000]:
                with self.subTest(count=count):
                    pdf.write_bytes(real_pdf(count))
                    sha = fingerprint(pdf)
                    parts = split.prepare_pdf(pdf, root, "key", sha)
                    self.assertEqual(len(parts), 1 if count <= 200 else (count + 159)//160)
                    widths = []
                    for part in parts:
                        path = split.upload_path(pdf, root, part)
                        self.assertEqual(path == pdf, count <= 200)
                        reader = PdfReader(path)
                        self.assertLessEqual(len(reader.pages), 200 if count <= 200 else 160)
                        widths.extend(int(p.mediabox.width) for p in reader.pages)
                    self.assertEqual(widths, list(range(100, 100 + count)))
                    self.assertEqual(fingerprint(pdf), sha)
            for bad in (parts[::-1], parts[:-1], parts[:1]*2 + parts[1:]):
                with self.assertRaises(ServiceError):
                    split.validate_manifest(bad)
            (root / parts[0]["local"]).write_bytes(PDF)
            with self.assertRaises(ServiceError):
                split.upload_path(pdf, root, parts[0])

    def test_byte_limit_recursive_split_and_single_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "source.pdf"
            path.write_bytes(real_pdf(90))
            with patch.object(split, "MAX_BYTES", 2000):
                parts = split.prepare_pdf(path, root, "key", fingerprint(path))
                self.assertGreater(len(parts), 2)
                self.assertTrue(all((root / p["local"]).stat().st_size <= 2000 for p in parts))
            with patch.object(split, "MAX_BYTES", 50), self.assertRaisesRegex(ServiceError, "单页"):
                split.prepare_pdf(path, root, "key", fingerprint(path))

    def test_over_200mb_real_file_and_exact_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "large.pdf"
            # Put legal PDF whitespace just before startxref. Keep all xref offsets intact.
            head, tail = real_pdf(2).rsplit(b"startxref", 1)
            for size in (200_000_000, 200_000_001):
                with source.open("wb") as stream:
                    stream.write(head)
                    remaining = size - len(head) - len(tail) - len(b"\nstartxref")
                    while remaining:
                        n = min(remaining, 1024*1024)
                        stream.write(b" " * n)
                        remaining -= n
                    stream.write(b"\nstartxref" + tail)
                parts = split.prepare_pdf(source, root, "key", fingerprint(source))
                upload = split.upload_path(source, root, parts[0])
                self.assertEqual(upload == source, size == 200_000_000)
                self.assertLessEqual(upload.stat().st_size, 200_000_000)
                self.assertEqual(len(PdfReader(upload).pages), 2)

    def test_corrupt_and_encrypted_never_sent(self):
        with base("invalid") as (h,e,s,k):
            source = h.state["paths"]["PDFKEY01"]
            source.write_bytes(b"%PDF-invalid")
            e.handle("start", None)
            h.drain()
            self.assertEqual(s.job(k)["stage"], "failed")
            writer = PdfWriter()
            writer.add_blank_page(width=50, height=50)
            writer.encrypt("test")
            writer.write(str(source))
            e.handle("retry", ("jobs", [k]))
            h.drain()
            self.assertIn("加密", s.job(k)["error"])
            self.assertFalse(h.state["batches"])


class BatchTests(unittest.TestCase):
    def make(self, n, limit=20, pages=1):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        h = Harness(Path(tmp.name), mineru_concurrency=limit)
        self.addCleanup(h.close)
        data = real_pdf(pages)
        for i in range(n):
            key = f"P{i:07d}"
            h.paper(key, key)
            h.pdf(f"F{i:07d}", key, f"{key}.pdf", content=data)
            h.select(key)
        h.engine.handle("start", None)
        return h

    def test_one_twenty_fifty_real_workers(self):
        for limit in (1, 20, 50):
            with self.subTest(limit=limit):
                h = self.make(limit+1, limit)
                e = h.engine
                barrier = threading.Barrier(limit+1, timeout=15)
                with patch.object(e.mineru, "upload", side_effect=lambda url,path: barrier.wait()):
                    e.process_one()
                    e.process_one()
                    barrier.wait()
                    self.assertEqual(len(e.uploads), limit)
                    self.assertEqual(len(h.state["batches"]["1"]["files"]), limit)
                    h.settle()
                    self.assertEqual(sum(j["stage"] == "queued" for j in h.store.jobs().values()), 1)
                e.handle("pause", None)

    def test_fifty_dissertations_and_lower_limit(self):
        h = self.make(50, limit=50, pages=321)
        e = h.engine
        e.process_one()
        self.assertEqual([len(b["files"]) for b in h.state["batches"].values()], [50, 50, 50])
        e.settings["mineru_concurrency"] = 1
        e.process_one()
        self.assertEqual(len(e.uploads), 1)
        h.settle()
        e.handle("pause", None)
        self.assertEqual(len(h.state["uploads"]), 1)

    def test_user_unticks_while_requesting_urls(self):
        h = self.make(2)
        e = h.engine
        e.process_one()
        e.command("choice", (["P0000000"], False))
        e.process_one()
        self.assertFalse(e.uploads)
        e.handle(*e.commands.get())
        h.drain()
        self.assertEqual(len(h.state["uploads"]), 1)
        self.assertEqual(h.state["attach_requests"][0]["parent_key"], "P0000001")

    def test_one_hundred_papers(self):
        h = self.make(100)
        c = h.engine.mineru
        get = c.results
        with patch.object(c, "results", side_effect=lambda b: dict(reversed(list(get(b).items())))) as poll:
            h.drain(600)
        self.assertEqual([len(b["files"]) for b in h.state["batches"].values()], [20]*5)
        self.assertEqual(len(h.state["uploads"]), 100)
        self.assertEqual(poll.call_count, 5)
        self.assertEqual(len({r["parent_key"] for r in h.state["attach_requests"]}), 100)
        self.assertTrue(all(j["stage"] == "done" for j in h.store.jobs().values()))

    def test_split_across_two_batches(self):
        h = self.make(17, pages=321)
        h.drain()
        groups = list(h.state["batches"].values())
        self.assertEqual([len(b["files"]) for b in groups], [50, 1])
        self.assertEqual(len({p["data_id"] for b in groups for p in b["files"]}), 51)
        self.assertEqual(len(h.state["uploads"]), 51)
        self.assertEqual(len(h.state["attach_requests"]), 17)
        self.assertEqual(len({p["batch_id"] for p in h.store.job("P0000016")["parts"]}), 2)

    def test_options_and_result_order(self):
        h = self.make(3)
        with h.store.db:
            h.store.db.execute("UPDATE jobs SET options=? WHERE key='P0000001'", (json.dumps({"model": "pipeline"}),))
        h.drain()
        self.assertEqual({b["payload"]["model_version"] for b in h.state["batches"].values()}, {"vlm", "pipeline"})
        self.assertEqual(len(h.state["attach_requests"]), 3)

    def test_expiration_mid_batch_and_resume(self):
        h = self.make(3)
        e = h.engine
        e.process_one()
        e.process_one()
        h.settle()
        with patch.object(e.mineru, "results", side_effect=ServiceError("过期", code="A0211", auth=True)):
            e.process_one()
            e.process_one()
        self.assertFalse(e.watching)
        self.assertEqual(sum(t == "mineru_auth" for t,_ in h.events), 1)
        self.assertTrue(all(j["stage"] == "parsing" for j in h.store.jobs().values()))
        h.state["token"] = "same-account-new-token"
        e.handle("configure", (h.settings, h.state["token"]))
        e.handle("probe", None)
        e.handle("start", None)
        h.drain()
        self.assertEqual((len(h.state["batches"]), len(h.state["uploads"]), len(h.state["attach_requests"])), (1,3,3))

    def test_wrong_account_and_quota(self):
        with base("quota") as (h,e,s,k):
            e.handle("start", None)
            with patch.object(e.mineru, "submit", side_effect=ServiceError("额度", code="-60018")):
                e.process_one()
            self.assertFalse(e.watching)
            self.assertFalse(h.state["uploads"])
            self.assertIn(("mineru_quota", "额度"), h.events)
            e.handle("start", None)
            e.process_one()
            h.settle()
            e.handle("configure", (h.settings, "wrong-account"))
            with patch.object(e.mineru, "results", side_effect=ServiceError("无权限", code="-60013")):
                h.drain()
            self.assertEqual(s.job(k)["stage"], "failed")
            self.assertEqual(len(h.state["batches"]), 1)
            self.assertFalse(h.state["attach_requests"])

    def test_expired_link_and_uncertain_put(self):
        with base("expired") as (h,e,s,k):
            advance_to(e,s,k,"upload")
            parts = s.job(k)["parts"]
            parts[0]["expires"] = time.time()-10
            s.update(k, parts=parts)
            original = e.mineru.upload

            def lost(url, path):
                self.assertIn("/upload/2/", url)
                original(url, path)
                raise ServiceError("timeout", code="uncertain", retryable=True)
            with patch.object(e.mineru,"upload",side_effect=lost):
                h.drain()
            self.assertEqual(len(h.state["uploads"]), 1)
            self.assertEqual(s.job(k)["stage"], "done", s.job(k)["error"])

    def test_retry_only_failed_part(self):
        with base("partial") as (h,e,s,k):
            h.state["paths"]["PDFKEY01"].write_bytes(real_pdf(410))
            advance_to(e,s,k,"parsing")
            original = e.mineru.results

            def fail_one(batch):
                rows = original(batch)
                list(rows.values())[1]["state"] = "failed"
                return rows
            with patch.object(e.mineru, "results", side_effect=fail_one):
                h.drain()
            self.assertEqual(s.job(k)["stage"], "failed")
            self.assertFalse(h.state["attach_requests"])
            e.handle("retry", ("jobs", [k]))
            h.drain()
            self.assertEqual(len(h.state["uploads"]), 4)
            self.assertEqual(len(h.state["batches"]["2"]["files"]), 1)
            self.assertEqual(len(h.state["attach_requests"]), 1)
            self.assertEqual(int(PdfReader(io.BytesIO(h.state["uploads"][-1])).pages[0].mediabox.width), 260)

    def test_partial_legacy_batch_keeps_confirmed_ranges(self):
        with base("legacy") as (h,e,s,k):
            src = h.state["paths"]["PDFKEY01"]
            src.write_bytes(real_pdf(450))
            e.handle("start", None)
            ranges = ["1-200", "201-400", "401-450"]
            old = [dict(data_id=f"old{i}", page_ranges=r, name="orig.pdf", uploaded=(i == 0),
                        upload_url="unused", zip="", zip_url="") for i,r in enumerate(ranges)]
            h.state["batches"]["old"] = {"files": old}
            s.update(k, parts=old, batch_id="old", stage="upload", source_sha=fingerprint(src))
            h.drain()
            self.assertEqual(s.job(k)["stage"], "done", s.job(k)["error"])
            self.assertEqual([p["page_ranges"] for p in s.job(k)["parts"]],
                             ["1-200", "201-360", "361-400", "401-450"])
            uploads = [PdfReader(io.BytesIO(u)).pages for u in h.state["uploads"]]
            self.assertEqual([int(page.mediabox.width) for group in uploads for page in group], list(range(300,550)))
            self.assertEqual(len(h.state["attach_requests"]), 1)

    def test_late_result_holds_batch_and_unrelated_paper_finishes(self):
        h = self.make(2)
        e = h.engine
        e.process_one()
        e.process_one()
        h.settle()
        original = e.mineru.results
        slow = h.store.job("P0000000")["parts"][0]["data_id"]
        rows = original("1")
        rows[slow]["state"] = "running"
        with patch.object(e.mineru, "results", return_value=rows) as read:
            for _ in range(8):
                e.process_one()
            self.assertEqual(read.call_count, 1)
            self.assertEqual(h.store.job("P0000001")["stage"], "done")
            self.assertEqual(h.store.job("P0000000")["stage"], "parsing")
        h.drain()
        self.assertEqual(len(h.state["attach_requests"]), 2)

    def test_quiet_interval_and_partial_retry(self):
        h = self.make(3)
        e = h.engine
        err = ServiceError("queue full", retryable=True, delay=70, code="-60009")
        with patch.object(e.mineru, "submit", side_effect=err) as submit:
            e.process_one()
            e.process_one()
            self.assertEqual(submit.call_count, 1)
            self.assertGreater(e.backoff, time.time()+60)
            self.assertFalse(e.uploads)
        e.backoff = 0
        h.drain()
        self.assertEqual(len(h.state["uploads"]), 3)

    def test_failed_download_refresh_is_bounded(self):
        with base("download") as (h,e,s,k):
            with patch.object(e.mineru, "download", side_effect=ServiceError(
                    "403", retryable=True, resume_stage="parsing")) as get:
                e.handle("start", None)
                h.drain()
                self.assertEqual(get.call_count, 6)
            self.assertEqual(s.job(k)["stage"], "failed")
            self.assertEqual(len(h.state["uploads"]), 1)
            e.handle("retry", ("jobs", [k]))
            h.drain()
            self.assertEqual(s.job(k)["stage"], "done")
            self.assertEqual(len(h.state["uploads"]), 1)

    def test_real_database_reopen_after_lost_response(self):
        with base("restart") as (h,e,s,k):
            advance_to(e,s,k,"upload")
            parts = s.job(k)["parts"]
            parts[0]["sending"] = True
            s.update(k, parts=parts)
            e.mineru.upload(parts[0]["upload_url"], h.state["paths"]["PDFKEY01"])
            e.handle("pause", None)
            s.close()
            h.store = e.store = Store(h.root / "jobs.db")
            e.trusted.clear()
            e.handle("start", None)
            h.drain()
            self.assertEqual(len(h.state["uploads"]), 1)
            self.assertEqual(h.store.job(k)["stage"], "done")
