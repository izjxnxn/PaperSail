"""One document, one local authenticated worker endpoint. BabelDocWorker protocol stays unchanged."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager, ExitStack
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
import secrets
import threading

from .agent_client import AgentClient
from .agent_acp import AcpSession
from .clients import ServiceError


def cache_model(agent, glossary):
    identity = json.dumps(agent.destination, ensure_ascii=False).encode()
    if glossary.is_file():
        identity += glossary.read_bytes()
    mode = "acp-v2-" if agent.key in ("doubao", "dsh") else "agent-v2-"
    return mode + agent.key + "-" + hashlib.sha256(identity).hexdigest()[:20]


def check_answer(prompt, answer):
    """Validate the arrays emitted for BabelDOC 0.8.2 before they enter its persistent cache."""
    marker = "## Here is the input:"
    if marker in prompt:
        rows = json.loads(prompt.rsplit(marker, 1)[1].strip())
        source = {item["id"]: item["input"] for item in rows}
        outputs = json.loads(answer)
        if (not isinstance(outputs, list) or len(outputs) != len(source)
                or any(type(o["id"]) is not int for o in outputs)
                or {o["id"] for o in outputs} != set(source)):
            raise ValueError("id")
        for item in outputs:
            text = item["output"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("empty")
            check_marks(source[item["id"]], text)
    elif "expert multilingual terminologist" in prompt:
        terms = json.loads(answer)
        if not isinstance(terms, list) or any(not isinstance(t[k], str) for t in terms for k in ("src", "tgt")):
            raise ValueError("terms")
    elif "\n\n" in prompt:
        check_marks(prompt.rsplit("\n\n", 1)[-1], answer)


class PlaceholderMismatch(ValueError):
    """A translated paragraph changed the count of a protected formula or style marker."""

    def __init__(self, missing, extra):
        super().__init__("placeholders")
        self.missing = sum(missing.values())
        self.extra = sum(extra.values())


def check_marks(source, result):
    pattern = r"\{v\d+\}|</?(?:style|b\d*|i|code)\b[^>]*>"
    required = Counter(re.findall(pattern, source))
    actual = Counter(re.findall(pattern, result))
    if required != actual:
        raise PlaceholderMismatch(required - actual, actual - required)


def translate_batch(client, system, prompt):
    text, usage = client.chat(system, prompt)
    try:
        check_answer(prompt, text)
    except PlaceholderMismatch as exc:
        # Ask for one correction in the same conversation. Never edit a formula by guessing.
        instruction = (f"\nThe previous translation changed protected markers in a paragraph "
                       f"({exc.missing} missing, {exc.extra} extra). Translate this batch again. "
                       "In each paragraph copy every numbered marker exactly as many times as it "
                       "appears in the source. Do not repeat a formula to explain it. "
                       "Keep the original response format. Return the corrected result only.")
        text, correction = client.chat(system + instruction, prompt)
        check_answer(prompt, text)
        usage = {key: usage[key] + correction[key] for key in ("input", "output")}
    return text, usage


def _figure_text(form, pdf):
    """Collect drawing-order glyphs in BabelDOC's nested figures, tracking vertical labels."""
    from pypdf.generic import ContentStream
    normal, vertical = [], []
    rotated = False
    for args, op in ContentStream(form, pdf).operations:
        if op == b"BT":
            rotated = False
        elif op == b"Tm":
            rotated = args[0] == args[3] == 0 and args[1] != 0 and args[2] != 0
        elif op in (b"Tj", b"TJ"):
            for glyphs in (args[0] if op == b"TJ" else args):
                if isinstance(glyphs, (str, bytes)):
                    (vertical if rotated else normal).append(glyphs.original_bytes)
        elif op in (b"'", b'"'):
            return None, None
    return b"".join(normal), b"".join(vertical)


def _figure_pairs(page):
    """Match original and translated figure objects in side-by-side engine output."""
    def objects(form):
        resources = form.get("/Resources")
        entries = resources.get_object().get("/XObject") if resources else None
        return entries.get_object() if entries else {}

    sides = {}
    for ref in objects(page).values():
        wrapper = ref.get_object()
        matrix = wrapper.get("/Matrix")
        children = objects(wrapper)
        if not matrix or "/fullpage" not in children:
            continue
        if matrix[:4] == [1, 0, 0, 1] and matrix[5] == 0:
            body = objects(children["/fullpage"])
            if body:
                sides[matrix[4]] = body
    left, right = sides.get(0), sides.get(float(page.mediabox.width) / 2)
    if not left or not right:
        return
    for key in left.keys() & right.keys():
        a, b = left[key], right[key]
        if (a.get("/Subtype") != "/Form" or b.get("/Subtype") != "/Form"
                or a.get("/BBox") != b.get("/BBox") or a.get("/Matrix") != b.get("/Matrix")):
            continue
        first, second = objects(a), objects(b)
        if first and second and first.keys() == second.keys():
            yield left, right, key, first, second


def preserve_figure_labels(path):
    """Reuse the original vector figure only when just its rotated labels disappeared."""
    from pypdf import PdfReader, PdfWriter
    pdf = PdfReader(path)
    fixes = set()
    for index, page in enumerate(pdf.pages):
        for left, right, key, a, b in _figure_pairs(page):
            horizontal, labels = _figure_text(right[key], pdf)
            if not labels or _figure_text(left[key], pdf) != (horizontal, b""):
                continue
            if all(a[k].get("/Subtype") == b[k].get("/Subtype") == "/Image"
                   and a[k].get_data() == b[k].get_data() for k in a):
                fixes.add((index, key))
    if fixes:
        # Incremental update leaves the original page streams, fonts and images intact.
        writer = PdfWriter(pdf, incremental=True)
        for index in {idx for idx, _ in fixes}:
            for left, right, key, _, _ in _figure_pairs(writer.pages[index]):
                if (index, key) in fixes:
                    left[key] = right.raw_get(key)
        temporary = path.with_suffix(".labels.pdf")
        writer.write(temporary)
        temporary.replace(path)
    return len(fixes)


class _Handler(BaseHTTPRequestHandler):
    timeout = 10  # A stalled loopback client must not keep a paper open indefinitely.

    def log_message(self, *args):
        pass

    def reply(self, status, data):
        payload = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        server = self.server
        if self.path != "/v1/chat/completions" or not secrets.compare_digest(
                self.headers.get("Authorization", "").encode(), ("Bearer " + server.secret).encode()):
            self.reply(403, {"error": {"message": "Forbidden"}})
            return
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 8 * 1024 * 1024:
                raise ValueError("length")
            body = json.loads(self.rfile.read(length))
            system, user = body["messages"]
            if (body["model"] != server.model or system["role"] != "system" or user["role"] != "user"
                    or not isinstance(user["content"], str)):
                raise ValueError("worker")
            if server.error:
                raise server.error
            prompt = user["content"]
            text, usage = translate_batch(server.client, system["content"], prompt)
        except ServiceError as e:
            server.error = e
        except (TypeError, KeyError, ValueError, AttributeError):
            server.error = ServiceError("翻译批次格式、段落编号或公式占位符校验失败，未发布 PDF。")
        if server.error:
            # The engine otherwise continues attempting individual paragraphs after a
            # fatal Agent error. Only the current paper's worker may be stopped.
            stop_worker, server.stop_worker = server.stop_worker, None
            try:
                self.reply(400, {"error": {"message": str(server.error)}})
            finally:
                if stop_worker:
                    stop_worker()
            return
        self.reply(200, {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": usage["input"], "completion_tokens": usage["output"]}})


@contextmanager
def local_worker(agent, model, cancelled, *, stop_worker=None, sources=None):
    with HTTPServer(("127.0.0.1", 0), _Handler) as server, ExitStack() as stack:
        stop = threading.Event()
        server.secret = secrets.token_urlsafe(36)
        server.model = model
        server.error = None
        server.stop_worker = stop_worker
        if agent.key in ("doubao", "dsh"):
            server.client = AcpSession(agent, timeout=280, translation=True, sources=sources)
            stack.callback(server.client.close)
        else:
            server.client = AgentClient(agent, timeout=280)
            stack.enter_context(server.client.paper_session(sources))
        server.client.cancelled = lambda: stop.is_set() or cancelled()
        thread = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            stop.set()
            server.shutdown()
            thread.join()
