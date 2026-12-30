"""ASGI middleware that keeps a Streamable HTTP MCP server's tool results acceptable to clients.

Wrap the server's ASGI app, or a :class:`mcp_outputguard.forward.Forward` to a remote server::

    from mcp_outputguard.remote import OutputGuard
    app = OutputGuard(mcp.streamable_http_app())

It does over HTTP what ``mcp-outputguard proxy`` does over stdio: each ``outputSchema`` in a
``tools/list`` reply is relaxed (or stripped, or kept), and each ``tools/call`` result is
repaired with :func:`mcp_outputguard.guard` against the schema that client got.

The schemas a client got are remembered per ``Mcp-Session-Id``, so clients that list tools
with different permissions don't mix. Requests without a session (protocol 2026-07-28, or a
session the middleware never saw list tools, for example after a restart) use the schema
from the latest listing of that tool.

Replies come back as ``application/json`` or as an SSE stream, whichever the server used.
SSE events are passed on as they arrive; only the event carrying the reply is rewritten.
Everything else (other requests, batches, GET streams, DELETE, other paths, compressed or
non-200 responses) passes through untouched. No dependencies: the ``http`` extra is only for
``mcp-outputguard http``.
"""

from __future__ import annotations

import json
import re
import sys
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Dict, List, Optional, TextIO, Tuple

from .proxy import SCHEMA_MODES, GuardProxy

Scope = Dict[str, Any]
Message = Dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
Headers = List[Tuple[bytes, bytes]]

_EVENT_END = re.compile(rb"\r\n\r\n|\n\n|\r\r")
_NO_SESSION = ""


class OutputGuard:
    """Guard the tool results of the wrapped Streamable HTTP MCP server.

    ``schemas`` (``relax``, ``strip`` or ``keep``) and ``nullable`` work as in
    ``mcp-outputguard proxy``. ``path`` limits the middleware to one URL path. Schemas are
    remembered for the last ``max_sessions`` sessions. Reports go to ``log`` (default stderr)
    unless ``quiet``.
    """

    def __init__(self, app: Callable[..., Awaitable[None]], *, schemas: str = "relax",
                 nullable: bool = True, path: Optional[str] = None, max_sessions: int = 1000,
                 quiet: bool = False, log: Optional[TextIO] = None) -> None:
        if schemas not in SCHEMA_MODES:
            raise ValueError(f"schemas must be one of {', '.join(SCHEMA_MODES)}")
        self.app = app
        self.path = path.rstrip("/") if path else None
        self.max_sessions = max_sessions
        self.hooks = GuardProxy(schemas=schemas, nullable=nullable, quiet=quiet,
                                log=log or sys.stderr)
        self.sessions: "OrderedDict[str, Dict[str, Optional[dict]]]" = OrderedDict()

    @property
    def rewritten(self) -> int:
        """How many tool results were changed so far."""
        return self.hooks.rewritten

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
        method = msg.get("method") if isinstance(msg, dict) else None
        if method not in ("tools/list", "tools/call") or "id" not in msg or early is not None:
            await self.app(scope, _replayer(body, early, receive), send)
            return
        session = _header(scope, b"mcp-session-id") or _NO_SESSION
        if method == "tools/list":
            def fix(reply: dict) -> dict:
                return self.fix_listing(reply, session)
        else:
            params = msg.get("params")
            name = params.get("name") if isinstance(params, dict) else None
            if not isinstance(name, str):
                await self.app(scope, _replayer(body, None, receive), send)
                return

            def fix(reply: dict) -> dict:
                return self.fix_result(reply, name, session)

        await self.app(scope, _replayer(body, None, receive), _Rewriter(send, fix, msg["id"]))

    def fix_listing(self, reply: dict, session: str = _NO_SESSION) -> dict:
        """``reply`` (a ``tools/list`` response) as the client in ``session`` should get it."""
        got: Dict[str, Optional[dict]] = {}
        fixed = self.hooks._listing(reply, into=got)
        if got:
            self.hooks.client_schemas.update(got)  # the latest listing, for unknown sessions
            if session != _NO_SESSION:
                known = self.sessions.pop(session, {})
                known.update(got)  # a paged listing arrives in parts
                self.sessions[session] = known
                while len(self.sessions) > self.max_sessions:
                    self.sessions.popitem(last=False)
        return fixed

    def fix_result(self, reply: dict, name: str, session: str = _NO_SESSION) -> dict:
        """``reply`` (a ``tools/call`` response for ``name``) repaired for ``session``."""
        known = self.sessions.get(session)
        if known is not None and name in known:
            schema = known[name]
        else:
            schema = self.hooks.client_schemas.get(name)
        return self.hooks._result(reply, name, schema)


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
        return (isinstance(item, dict) and "method" not in item
                and _same_id(item.get("id"), self.rid))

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
        payload = b"data: " + json.dumps(fixed, ensure_ascii=False,
                                         separators=(",", ":")).encode()
        at = next(i for i, ln in enumerate(lines) if ln.startswith(b"data:"))
        kept = [ln for ln in lines if not ln.startswith(b"data:")]
        kept.insert(min(at, len(kept)), payload)
        return sep.join(kept) + (end or sep + sep)


def _header(scope: Scope, name: bytes) -> Optional[str]:
    for k, v in scope.get("headers", []):
        if bytes(k).lower() == name:
            return bytes(v).decode("latin-1")
    return None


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


def _with_length(headers: Headers, n: int) -> Headers:
    out = [(k, v) for k, v in headers if bytes(k).lower() != b"content-length"]
    out.append((b"content-length", str(n).encode()))
    return out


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


__all__ = ["OutputGuard"]
