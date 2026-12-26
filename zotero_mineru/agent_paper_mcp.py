"""One ephemeral HTTP MCP tool. Only the current in-memory document is addressable."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import secrets
import threading

from .agent_client import cli_workspace, failure, invocation, read_answer, run_command
from .clients import ServiceError
from . import __version__


def read_asset(paper, args):
    name = args["file"]
    if name not in paper.files:
        raise ValueError("file")
    data = paper.files[name]
    if name == "paper.pdf":
        from pypdf import PdfReader
        page = args["page"]
        if type(page) is not int or not 1 <= page <= paper.pages:
            raise ValueError("page")
        text = PdfReader(io.BytesIO(data), strict=False).pages[page-1].extract_text()
        if not text.strip():
            raise ValueError("no text layer")
        return {"type": "text", "text": text}
    if name in paper.pictures:
        return {"type": "image", "mimeType": "image/png", "data": base64.b64encode(data).decode("ascii")}
    return {"type": "text", "text": data.decode("utf-8")}


class _PaperHandler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass

    def send_json(self, status, body=None):
        data = json.dumps(body, ensure_ascii=False).encode() if body else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.send_json(405)

    def do_POST(self):
        server = self.server
        if (self.headers.get("Origin") or self.headers.get("Host") != server.host
                or not secrets.compare_digest(self.path.encode(), server.endpoint.encode())):
            return self.send_json(403)
        reading = server.reading
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 65536:
                raise ValueError("length")
            req = json.loads(self.rfile.read(size))
            if not isinstance(req, dict) or req["jsonrpc"] != "2.0":
                raise ValueError("request")
            if "id" not in req:
                return self.send_json(202)
            method, params = req["method"], req.get("params", {})
            reply = dict(jsonrpc="2.0", id=req["id"])
            if method == "initialize":
                result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                          "serverInfo": {"name": "papersail", "version": __version__}}
            elif method == "tools/list":
                fields = {"file": {"type": "string", "enum": list(reading.paper.files)},
                          "page": {"type": "integer", "description": "One-based page number, required for paper.pdf."}}
                result = {"tools": [{"name": "read_paper", "description": "Read one paper file or extract one original PDF page.",
                          "annotations": {"readOnlyHint": True, "openWorldHint": False, "destructiveHint": False},
                          "inputSchema": {"type": "object", "properties": fields, "required": ["file"],
                                          "additionalProperties": False}}]}
            elif method == "tools/call" and params["name"] == "read_paper":
                args = params["arguments"]
                content = read_asset(reading.paper, args)
                result = {"content": [content], "isError": False}
            elif method == "ping":
                result = {}
            else:
                return self.send_json(200, dict(reply, error={"code": -32601, "message": "Method unavailable"}))
        except (KeyError, TypeError, ValueError):
            return self.send_json(400)
        self.send_json(200, dict(reply, result=result))
        if method == "tools/call":
            reading.record(args["file"], [args["page"]] if args["file"] == "paper.pdf" else [])


@contextmanager
def serve_paper(reading):
    with HTTPServer(("127.0.0.1", 0), _PaperHandler) as server:
        server.reading = reading
        server.host = f"127.0.0.1:{server.server_port}"
        server.endpoint = "/" + secrets.token_urlsafe(32)
        thread = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        try:
            yield "http://" + server.host + server.endpoint
        finally:
            server.shutdown()
            thread.join()


def codex_read(client, reading, prompt):
    with cli_workspace(client.spec) as directory, serve_paper(reading) as url:
        argv, text = invocation(client.spec, Path(directory), prompt, None)
        argv[-1:-1] = ["-c", 'mcp_servers.papersail.url=' + json.dumps(url)]
        code, out, err = run_command(argv, directory, text, client.cancelled, 1800)
        if code:
            failure(code, err + "\n" + out)
        return read_answer("codex", out, paper_tool=True)
