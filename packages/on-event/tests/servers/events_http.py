"""Fake Streamable HTTP MCP server with MCP Events (see fake_core), run in a test thread."""

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fake_core  # noqa: E402


def make_server(cfg, token=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _json(self, status, obj):
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            msg = json.loads(self.rfile.read(length))
            fake_core.log(cfg, {"method": msg.get("method"), "params": msg.get("params"),
                                "headers": {k.lower(): v for k, v in self.headers.items()}})
            if token and self.headers.get("Authorization") != "Bearer " + token:
                self._json(401, {"error": "unauthorized"})
                return
            method = msg.get("method")
            params = msg.get("params") or {}
            rid = msg.get("id")
            bad = None
            if self.headers.get("Mcp-Method") != method:
                bad = "Mcp-Method"
            elif method in ("events/poll", "events/stream") and self.headers.get("Mcp-Name") != params.get("name"):
                bad = "Mcp-Name"
            elif "label" in (params.get("arguments") or {}) and \
                    self.headers.get("Mcp-Param-Label") != params["arguments"]["label"]:
                bad = "Mcp-Param-Label"
            if bad:
                self._json(400, {"jsonrpc": "2.0", "id": rid, "error": {
                    "code": -32020, "message": "HeaderMismatch", "data": {"header": bad}}})
                return
            if self.headers.get("MCP-Protocol-Version") != "2026-07-28":
                self._json(400, {"jsonrpc": "2.0", "id": rid, "error": {
                    "code": -32022, "message": "Unsupported protocol version",
                    "data": {"supported": ["2026-07-28"]}}})
                return
            if method == "events/stream":
                try:
                    fake_core.check_subscription(cfg, params, "push")
                except fake_core.RpcError as exc:
                    self._json(200, {"jsonrpc": "2.0", "id": rid, "error": exc.error})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True

                def send(m):
                    try:
                        self.wfile.write(("data: " + json.dumps(m) + "\n\n").encode())
                        self.wfile.flush()
                        return True
                    except OSError:
                        return False
                stop = threading.Event()
                server.streams.append(stop)
                fake_core.run_stream(cfg, msg, send, stop)
                return
            try:
                result = fake_core.handle(cfg, msg)
                reply = {"jsonrpc": "2.0", "id": rid, "result": result}
            except fake_core.RpcError as exc:
                reply = {"jsonrpc": "2.0", "id": rid, "error": exc.error}
            if method == "events/poll" and cfg.get("sse_poll"):
                body = ("event: message\ndata: " + json.dumps(reply) + "\n\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._json(200, reply)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.streams = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def stop_server(server):
    for s in server.streams:
        s.set()
    server.shutdown()
    server.server_close()
