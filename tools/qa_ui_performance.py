"""Offline Qt interaction benchmark. Use python -I -B -X utf8 tools/qa_ui_performance.py."""
import argparse
import json
import os
import socket
import statistics
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root / "tests")]
servers = set()


def isolate(event, args):
    if event == "socket.bind":
        sock, address = args
        assert address == ("127.0.0.1", 0)
        servers.add(sock)
    if event == "socket.connect":
        _, address = args
        assert address[1] != 23119 and any(s.fileno() >= 0 and s.getsockname() == address for s in tuple(servers))
    if event == "socket.getaddrinfo":
        assert args[0] in ("127.0.0.1", "localhost")
    if event == "subprocess.Popen":
        raise AssertionError("No external processes in UI benchmark")


if not __debug__:
    raise SystemExit("Run without -O")
sys.addaudithook(isolate)
temp = tempfile.TemporaryDirectory(prefix="PaperSail-ui-")
tempfile.tempdir = temp.name
for var in ("APPDATA", "LOCALAPPDATA", "HOME", "USERPROFILE", "MINERU_ZOTERO_HOME"):
    os.environ[var] = temp.name
os.environ.update(QT_QPA_PLATFORM="offscreen", NO_PROXY="127.0.0.1,localhost")
os.environ.pop("MINERU_ZOTERO_TRANSLATOR", None)

from PySide6.QtCore import Qt, QTimer, QEvent, QObject, QPoint
from PySide6.QtTest import QTest
from test_core import FakeService, item
from test_gui import APP, CheckboxTests
from zotero_mineru import __version__
from zotero_mineru.design import STYLE

APP.setStyle("Fusion")
APP.setStyleSheet(STYLE)
clock = time.perf_counter


class PaintMonitor(QObject):
    """Record an actual viewport paint with the requested titles, not just a model update."""
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.started = self.first = 0
        self.key = ""
        window.table.viewport().installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint and self.key and not self.first:
            index = self.window.table.indexAt(QPoint(85, 18))
            if index.isValid() and str(index.siblingAtColumn(1).data()).startswith(self.key):
                self.first = (clock() - self.started) * 1000
        return False


def until(check, timeout=45):
    end = clock() + timeout
    while not check():
        if clock() > end:
            raise AssertionError("UI benchmark timed out")
        APP.processEvents()
        time.sleep(.001)
    APP.processEvents()


def fixture(n, folder):
    # Three real local paths per paper. Unique names, tiny files, no user documents.
    top, full = [], []
    for i in range(n):
        key = f"P{i:07}"
        parent = item(key, "journalArticle", title=f"C paper {i:05} — Synthetic mechanics example",
                      creator="Example", collections=["FOLDER0C"])
        top.append(parent)
        full.append(parent)
        for tag, ext in (("PDF", "pdf"), ("MD", "md"), ("SUM", "md")):
            file = folder / f"{tag}_{key}.{ext}"
            file.touch(exist_ok=True)
            full.append(item(f"{tag:0<3}{i:05}", "attachment", parentItem=key, filename=file.name,
                             title=file.name, linkMode="imported_file", href=file.as_uri(),
                             contentType="application/pdf" if ext == "pdf" else "text/markdown"))
    # Encode outside timed sections. The real Zotero server also runs in a separate process.
    def encode(entries):
        return [json.dumps(x, ensure_ascii=False).encode() for x in entries]
    return encode(top), encode(full)


def measure(n, runs):
    case = CheckboxTests("test_visible_scan_button_refreshes_collection")
    original = FakeService.do_GET
    try:
        case.setUp()
        w = case.window
        w.resize(1300, 806)
        nodes = case.prepare_categories()
        top, full = fixture(n, case.root)
        for entry in case.service.state["collections"]:
            if entry["key"] == "FOLDER0C":
                entry["meta"] = {"numItems": n}
        def serve(server):
            url = urlparse(server.path)
            if not url.path.startswith("/api/users/0/collections/FOLDER0C/items"):
                return original(server)
            entries = top if url.path.endswith("/top") else full
            query = parse_qs(url.query)
            start = int(query.get("start", [0])[0])
            limit = int(query.get("limit", [len(entries)])[0])
            payload = b"[" + b",".join(entries[start:start+limit]) + b"]"
            server.send_response(200)
            server.send_header("Content-Type", "application/json")
            server.send_header("Total-Results", str(len(entries)))
            server.send_header("Content-Length", str(len(payload)))
            server.end_headers()
            server.wfile.write(payload)
        FakeService.do_GET = serve
        w.scan()
        until(lambda: any(c["key"] == "FOLDER0C" and c.get("meta", {}).get("numItems") == n for c in w._collections))
        nodes = w._folder_nodes
        mon = PaintMonitor(w)
        samples = []
        tick = QTimer(w)
        tick.setTimerType(Qt.TimerType.PreciseTimer)
        beats = []
        tick.timeout.connect(lambda: beats.append(clock()))
        tick.start(10)
        def click(tag):
            rect = w.tree.visualItemRect(nodes["FOLDER0" + tag])
            pos = QPoint(rect.left()+50, rect.center().y())
            mon.first, mon.key, mon.started = 0, tag + " paper", clock()
            QTest.mouseClick(w.tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
            until(lambda: mon.first)
            return mon.first
        for _ in range(runs):
            click("B")
            w._preview_cache.clear()
            beats[:] = [clock()]
            first = click("C")
            until(lambda: len(w._rows) == n and not w._preview_pool.activeThreadCount())
            total = (clock() - mon.started) * 1000
            beats.append(clock())
            gap = max(b-a for a, b in zip(beats, beats[1:])) * 1000
            assert len(w._rows[-1]["children"]) == 3
            click("B")
            warm = click("C")
            until(lambda: not w._preview_pool.activeThreadCount() and not getattr(w, "_preview_busy", False))
            assert len(w._rows) == n
            bar = w.table.verticalScrollBar()
            assert bar.maximum() > 0
            scroll = []
            for i in range(1, 61):
                start = clock()
                bar.setValue(round(i * bar.maximum() / 60))
                APP.processEvents()
                scroll.append(1000 * (clock()-start))
            assert w.table.indexAt(QPoint(85, 18)).row() > n - 30
            bar.setValue(0)
            APP.processEvents()
            start = clock()
            w.paper_search.setText(f"SUM_P{n-1:07}.md")
            APP.processEvents()
            assert w.total_label.text() == f"1 / {n}"
            search = 1000 * (clock()-start)
            w.paper_search.clear()
            APP.processEvents()
            samples.append(dict(first=first, full=total, cached=warm, tick_max=gap,
                                scroll_p95=sorted(scroll)[56], scroll_max=max(scroll), search=search))
        tick.stop()
        assert w.selected_collections() == ["FOLDER0A", "FOLDER0B"] and not case.service.state["uploads"]
        return {"version": __version__, "papers": n, "attachments": 3*n, "runs": runs,
                "median_ms": {k: round(statistics.median(x[k] for x in samples), 2) for k in samples[0]},
                "samples_ms": [{k: round(v, 2) for k, v in x.items()} for x in samples]}
    finally:
        FakeService.do_GET = original
        case.doCleanups()


def checked_stress():
    """Measure already-scanned rows only, with a long collection tree and 20,000 papers."""
    case = CheckboxTests("test_visible_scan_button_refreshes_collection")
    try:
        case.setUp()
        w = case.window
        case.prepare_categories()
        w._collections = w._collections + [
            {"key": f"K{i:07}", "data": {"name": f"Dummy {i:04}", "parentCollection": False}}
            for i in range(2000)]
        w.populate_tree(w._collections)
        samples = []
        for tag in "AB":
            p = next(row for row in w._rows if row["title"].startswith(tag))
            samples.extend(dict(p, key=f"{tag}{i:07}", title=f"{tag} paper {i}", selected=not i%50,
                                children=[p["children"][0]]*3) for i in range(10000))
        w.handle_event("rows", {"scope": frozenset({"FOLDER0A", "FOLDER0B"}), "rows": samples, "scanned": False})
        APP.processEvents()
        latency = []
        for tag in "AB"*6:
            start = clock()
            case.click_category(w._folder_nodes["FOLDER0" + tag])
            APP.processEvents()
            latency.append(round((clock()-start)*1000, 2))
            assert len(w._rows) == 10000 and w._rows[0]["key"].startswith(tag)
            assert len(w.checked_rows()) == 200 and not case.service.state["uploads"]
        return {"version": __version__, "checked_papers": 20000, "extra_folders": 2000,
                "switch_ms": latency, "median_ms": round(statistics.median(latency), 2)}
    finally:
        case.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", nargs="+", type=int, default=[1000, 10000])
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    try:
        for size in args.sizes:
            print(json.dumps(measure(size, args.runs)), flush=True)
        print(json.dumps(checked_stress()), flush=True)
    finally:
        temp.cleanup()
