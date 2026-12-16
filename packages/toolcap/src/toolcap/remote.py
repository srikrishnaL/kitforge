"""ASGI middleware that pages the oversized tool results of a Streamable HTTP MCP server.

Wrap the server's ASGI app, or a :class:`toolcap.forward.Forward` to a remote server::

    from toolcap.remote import ToolCap
    app = ToolCap(mcp.streamable_http_app(), max_tokens=20_000)

It does over HTTP what ``toolcap proxy`` does over stdio: ``tools/list`` replies get an
optional ``cursor`` parameter on each tool, and a ``tools/call`` result over the budget is
answered with its first page and a ``next_cursor``. Later pages come from memory without
calling the server again. Replies come back as ``application/json`` or as an SSE stream,
whichever the server used; SSE events are passed on as they arrive, so progress
notifications are not held back. Everything else (other requests, batches, GET streams,
DELETE, other paths, compressed or non-200 responses) passes through untouched. No
dependencies: the ``http`` extra is only for ``toolcap http``.

Each MCP session (``Mcp-Session-Id``; without one, each ``Authorization`` value) gets its own
memory of results, so one client's pages are never served to another.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Dict, List, Optional, TextIO, Tuple

from .core import Cap
from .proxy import STATELESS_REVISION, CapProxy

Scope = Dict[str, Any]
Message = Dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

_EVENT_END = re.compile(rb"\r\n\r\n|\n\n|\r\r")

#: How many sessions keep their own memory of results (least recently used are dropped).
MAX_SESSIONS = 256


class ToolCap:
    """Keep the wrapped Streamable HTTP MCP server's tool results under a token budget.

    ``max_tokens``, ``cursor_param``, ``trim`` and ``tools`` work as in ``toolcap proxy``
    (``tools`` maps a tool name to its own budget, or to ``None`` to leave it alone).
    ``path`` limits the middleware to one URL path. Reports go to ``log`` (default stderr)
    unless ``quiet``.
    """

    def __init__(self, app: Callable[..., Awaitable[None]], *, max_tokens: Optional[int] = None,
                 cursor_param: str = "cursor", trim: bool = False,
                 tools: Optional[Dict[str, Optional[int]]] = None, path: Optional[str] = None,
                 quiet: bool = False, log: Optional[TextIO] = None) -> None:
        self.app = app
        self.cap = Cap(max_tokens, cursor_param=cursor_param)
        self.tools: Dict[str, Optional[Cap]] = {
            name: None if tokens is None else Cap(tokens, cursor_param=cursor_param)
            for name, tokens in (tools or {}).items()}
        self.trim = trim
        self.path = path.rstrip("/") if path else None
        self.quiet = quiet
        self.log = log
        self._sessions: "OrderedDict[str, CapProxy]" = OrderedDict()

    def proxy_for(self, scope: Scope) -> CapProxy:
        """The hooks (and memory of results) for the session this request belongs to."""
        headers = {bytes(k).lower(): bytes(v) for k, v in scope.get("headers", [])}
        session = headers.get(b"mcp-session-id")
        if session:
            key = "s:" + session.decode("latin-1")
        else:
            auth = headers.get(b"authorization", b"")
            key = "a:" + hashlib.sha256(auth).hexdigest() if auth else ""
        proxy = self._sessions.get(key)
        if proxy is None:
            proxy = CapProxy(self.cap, trim=self.trim, quiet=self.quiet, tools=self.tools,
                             log=self.log)
            self._sessions[key] = proxy
            while len(self._sessions) > MAX_SESSIONS:
                self._sessions.popitem(last=False)
        else:
            self._sessions.move_to_end(key)
        return proxy

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (scope.get("type") != "http" or scope.get("method") != "POST"
                or (self.path is not None and scope.get("path", "").rstrip("/") != self.path)):
            await self.app(scope, receive, send)
            return
        body, early = await _read_body(receive)
        try:
            msg = json.loads(body) if body else None
        except ValueError:
            msg = None
        if (not isinstance(msg, dict) or msg.get("method") not in ("tools/list", "tools/call")
                or "id" not in msg or early is not None):
            await self.app(scope, _replayer(body, early, receive), send)
            return

        proxy = self.proxy_for(scope)
        out, replies, pending = proxy.prepare(msg)
        if out is None:  # a later page, answered from memory
            reply = replies[0]
            if _stateless_header(scope):
                reply["result"].setdefault("resultType", "complete")
            await _send_json(send, reply, scope)
            return
        if pending is None:
            await self.app(scope, _replayer(body, None, receive), send)
            return
        if out is not msg:  # the proxy's own cursor argument was taken out
            body = json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()
            scope = dict(scope, headers=_with_length(scope.get("headers", []), len(body)))
        await self.app(scope, _replayer(body, None, receive),
                       _Rewriter(send, lambda m: proxy.finish(m, pending), msg["id"]))


class _Rewriter:
    """An ASGI ``send`` that runs ``fix`` on the JSON-RPC reply to request ``rid``."""

    def __init__(self, send: Send, fix: Callable[[dict], dict], rid: Any) -> None:
        self.send = send
        self.fix = fix
        self.rid = rid
        self.mode = "raw"
        self.start: Optional[Message] = None
        self.buf = b""

    async def __call__(self, message: Message) -> None:
        kind = message.get("type")
        if kind == "http.response.start":
            self.mode = _kind(message)
            if self.mode == "json":
                self.start = message  # sent with the new content-length once the body is in
                return
            if self.mode == "sse":
                headers = [(k, v) for k, v in message.get("headers", [])
                           if bytes(k).lower() != b"content-length"]
                message = dict(message, headers=headers)
            await self.send(message)
            return
        if kind != "http.response.body" or self.mode == "raw":
            await self.send(message)
            return
        more = message.get("more_body", False)
        self.buf += message.get("body", b"")
        if self.mode == "json":
            if more:
                return
            data = self._json(self.buf)
            assert self.start is not None
            headers = _with_length(self.start.get("headers", []), len(data))
            await self.send(dict(self.start, headers=headers))
            await self.send({"type": "http.response.body", "body": data, "more_body": False})
            return
        out = b""
        while True:  # sse: pass on every complete event, rewriting the reply
            m = _EVENT_END.search(self.buf)
            if m is None:
                break
            event, end, self.buf = self.buf[:m.start()], m.group(0), self.buf[m.end():]
            out += self._event(event, end)
        if not more and self.buf:
            out += self._event(self.buf, b"")
            self.buf = b""
        await self.send({"type": "http.response.body", "body": out, "more_body": more})

    def _is_reply(self, item: Any) -> bool:
        return isinstance(item, dict) and "method" not in item and _same_id(item.get("id"), self.rid)

    def _json(self, body: bytes) -> bytes:
        try:
            parsed = json.loads(body)
        except ValueError:
            return body
        if not self._is_reply(parsed):
            return body
        fixed = self.fix(parsed)
        if fixed is parsed:
            return body
        return json.dumps(fixed, ensure_ascii=False, separators=(",", ":")).encode()

    def _event(self, event: bytes, end: bytes) -> bytes:
        sep = end[: len(end) // 2] or b"\n"
        lines = event.split(sep)
        data = [ln[5:] for ln in lines if ln.startswith(b"data:")]
        if not data:
            return event + end
        try:
            parsed = json.loads(b"\n".join(d[1:] if d.startswith(b" ") else d for d in data))
        except ValueError:
            return event + end
        if not self._is_reply(parsed):
            return event + end
        fixed = self.fix(parsed)
        if fixed is parsed:
            return event + end
        payload = b"data: " + json.dumps(fixed, ensure_ascii=False, separators=(",", ":")).encode()
        at = next(i for i, ln in enumerate(lines) if ln.startswith(b"data:"))
        kept = [ln for ln in lines if not ln.startswith(b"data:")]
        kept.insert(min(at, len(kept)), payload)
        return sep.join(kept) + (end or sep + sep)


def _kind(start: Message) -> str:
    """``json``, ``sse`` or ``raw`` (anything we must not touch)."""
    headers = {bytes(k).lower(): bytes(v) for k, v in start.get("headers", [])}
    encoding = headers.get(b"content-encoding", b"").lower()
    if int(start.get("status", 0)) != 200 or encoding not in (b"", b"identity"):
        return "raw"
    ctype = headers.get(b"content-type", b"").split(b";")[0].strip().lower()
    return {b"application/json": "json", b"text/event-stream": "sse"}.get(ctype, "raw")


def _same_id(a: Any, b: Any) -> bool:
    return type(a) is type(b) and a == b or (
        isinstance(a, (int, float)) and isinstance(b, (int, float))
        and not isinstance(a, bool) and not isinstance(b, bool) and a == b)


def _stateless_header(scope: Scope) -> bool:
    for k, v in scope.get("headers", []):
        if bytes(k).lower() == b"mcp-protocol-version":
            return bytes(v).decode("latin-1").strip() >= STATELESS_REVISION
    return False


def _with_length(headers: List[Tuple[bytes, bytes]], n: int) -> List[Tuple[bytes, bytes]]:
    out = [(k, v) for k, v in headers if bytes(k).lower() != b"content-length"]
    out.append((b"content-length", str(n).encode()))
    return out


async def _send_json(send: Send, reply: dict, scope: Scope) -> None:
    data = json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]
    for k, v in scope.get("headers", []):
        if bytes(k).lower() == b"mcp-session-id":
            headers.append((b"mcp-session-id", bytes(v)))
    await send({"type": "http.response.start", "status": 200, "headers": headers})
    await send({"type": "http.response.body", "body": data, "more_body": False})


async def _read_body(receive: Receive) -> Tuple[bytes, Optional[Message]]:
    chunks = []
    while True:
        msg = await receive()
        if msg.get("type") != "http.request":
            return b"".join(chunks), msg  # e.g. http.disconnect: hand it on after the body
        chunks.append(msg.get("body", b""))
        if not msg.get("more_body", False):
            return b"".join(chunks), None


def _replayer(body: bytes, early: Optional[Message], receive: Receive) -> Receive:
    queue: List[Message] = [{"type": "http.request", "body": body, "more_body": False}]
    if early is not None:
        queue.append(early)

    async def replay() -> Message:
        if queue:
            return queue.pop(0)
        return await receive()

    return replay


__all__ = ["ToolCap", "MAX_SESSIONS"]
