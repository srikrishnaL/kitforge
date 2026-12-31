"""ASGI middleware that gives a Streamable HTTP MCP server's resources and prompts to clients
that only call tools.

Wrap the server's ASGI app, or a :class:`resource_tools.forward.Forward` to a remote server::

    from resource_tools.remote import RemoteResourceTools
    app = RemoteResourceTools(mcp.streamable_http_app())

It does over HTTP what ``mcp-resource-tools proxy`` does over stdio: ``list_resources``,
``read_resource``, ``list_prompts`` and ``get_prompt`` are added to the ``tools/list`` reply
(for the primitives the server announces), and a call to one of them is answered by sending
``resources/list``, ``resources/read``, ``prompts/list`` or ``prompts/get`` to the wrapped app
with the calling client's headers (``Mcp-Session-Id``, ``Authorization``...), so the server
sees the same client. Replies to ``initialize``, ``server/discover`` and ``tools/list`` are
rewritten in place, as ``application/json`` or as an SSE stream, whichever the server used.
Everything else (other requests, batches, GET streams, DELETE, other paths, compressed or
non-200 responses) passes through untouched. No dependencies: the ``http`` extra is only for
``mcp-resource-tools http``.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import re
from typing import Any, Awaitable, Callable, Dict, List, Optional, TextIO, Tuple

from .bridge import DEFAULT_MAX_CHARS, ResourceTools
from .render import text_result

Scope = Dict[str, Any]
Message = Dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
Headers = List[Tuple[bytes, bytes]]

_EVENT_END = re.compile(rb"\r\n\r\n|\n\n|\r\r")
_HANDLED = ("initialize", "server/discover", "tools/list", "tools/call")


class RemoteResourceTools:
    """Add resource and prompt tools to the wrapped Streamable HTTP MCP server.

    ``groups`` and ``prefix`` work as ``--only`` and ``--prefix`` of ``mcp-resource-tools
    proxy``. ``timeout`` limits each request the middleware sends to the server. ``path``
    limits the middleware to one URL path. ``max_chars`` pages long ``read_resource`` text
    (``0``: no limit). Reports go to ``log`` (default stderr) unless
    ``quiet``.
    """

    def __init__(self, app: Callable[..., Awaitable[None]], *,
                 groups: Optional[List[str]] = None, prefix: str = "", timeout: float = 30.0,
                 path: Optional[str] = None, quiet: bool = False,
                 log: Optional[TextIO] = None,
                 max_chars: Optional[int] = DEFAULT_MAX_CHARS) -> None:
        self.app = app
        self.timeout = timeout
        self.path = path.rstrip("/") if path else None
        self._outbox: List[dict] = []
        self.bridge = ResourceTools(self._outbox.append, groups=groups, prefix=prefix,
                                    quiet=quiet, log=log, max_chars=max_chars)
        self._ids = itertools.count(1)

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
        if (not isinstance(msg, dict) or msg.get("method") not in _HANDLED or "id" not in msg
                or early is not None):
            await self.app(scope, _replayer(body, early, receive), send)
            return
        original = msg["id"]
        inner = f"restools-http-{next(self._ids)}"  # ids of different clients may clash
        new, replies = self.bridge.to_server(dict(msg, id=inner))
        started = self._take()
        if replies:  # answered without the server: our own tool list or a bad argument
            await _respond(send, dict(replies[0], id=original))
            return
        if new is None:  # one of our tools was called
            try:
                reply = await self._run(scope, started, inner)
            finally:
                self.bridge.forget(inner)
            await _respond(send, dict(reply, id=original))
            return
        if msg["method"] == "tools/call":  # the server's own tool
            await self.app(scope, _replayer(body, None, receive), send)
            return

        async def fix(reply: dict) -> dict:
            out, _ = self.bridge.to_client(dict(reply, id=inner))
            return dict(out, id=original) if out is not None else reply

        try:
            await self.app(scope, _replayer(body, None, receive),
                           _Rewriter(send, fix, original))
        finally:
            self.bridge.forget(inner)

    def _take(self) -> List[dict]:
        out = list(self._outbox)
        del self._outbox[:]
        return out

    async def _run(self, scope: Scope, pending: List[dict], inner: str) -> dict:
        """Send the bridge's requests to the app one after another until it has the result
        of the tool call ``inner``."""
        while pending:
            req = pending.pop(0)
            try:
                reply, error = await asyncio.wait_for(self._ask(scope, req), self.timeout)
            except asyncio.TimeoutError:
                reply, error = None, f"no answer within {self.timeout:g}s"
            if reply is None:
                reply = {"jsonrpc": "2.0", "id": req["id"],
                         "error": {"code": -32000, "message": error or "no reply"}}
            final, _ = self.bridge.to_client(reply)
            pending += self._take()
            if final is not None:
                return final
        return {"jsonrpc": "2.0", "id": inner,
                "result": text_result("the server sent no answer", error=True)}

    async def _ask(self, scope: Scope, req: dict) -> Tuple[Optional[dict], Optional[str]]:
        """Send ``req`` to the app as if the calling client had sent it; follows one
        redirect (MCP SDK 1.x sends /mcp to /mcp/)."""
        for _ in range(2):
            reply, status, location = await self._ask_once(scope, req)
            if reply is not None:
                return reply, None
            if status in (307, 308) and location:
                path = location.split("?", 1)[0]
                if "://" in path:
                    path = "/" + path.split("://", 1)[1].partition("/")[2]
                if path and path != scope.get("path"):
                    scope = dict(scope, path=path, raw_path=path.encode("latin-1"))
                    continue
            return None, f"HTTP {status}" if status != 200 else "no reply"
        return None, "too many redirects"

    async def _ask_once(self, scope: Scope, req: dict
                        ) -> Tuple[Optional[dict], int, Optional[str]]:
        body = json.dumps(req, ensure_ascii=False, separators=(",", ":")).encode()
        headers = _routing(_with_length(scope.get("headers", []), len(body)), req)
        inner = dict(scope, headers=headers)
        done = asyncio.Event()
        sent = False

        async def receive() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await done.wait()
            return {"type": "http.disconnect"}

        collector = _Collector(req["id"], done)
        task = asyncio.ensure_future(self.app(inner, receive, collector))
        try:
            waiter = asyncio.ensure_future(done.wait())
            await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
            waiter.cancel()
        finally:
            done.set()  # an SSE stream ends once the "client" disconnects
        try:
            await asyncio.wait_for(task, 5)
        except Exception:  # the app failed or hung after answering; the reply is what counts
            pass
        return collector.reply, collector.status, collector.location


class _Rewriter:
    """An ASGI ``send`` that runs the async ``fix`` on the JSON-RPC reply to request ``rid``."""

    def __init__(self, send: Send, fix: Callable[[dict], Awaitable[dict]], rid: Any) -> None:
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
            data = await self._json(self.buf)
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
            out += await self._event(event, end)
        if not more and self.buf:
            out += await self._event(self.buf, b"")
            self.buf = b""
        await self.send({"type": "http.response.body", "body": out, "more_body": more})

    def _is_reply(self, item: Any) -> bool:
        return isinstance(item, dict) and "method" not in item and _same_id(item.get("id"),
                                                                            self.rid)

    async def _json(self, body: bytes) -> bytes:
        parsed = _parse(body)
        if len(parsed) != 1 or not self._is_reply(parsed[0]):
            return body
        fixed = await self.fix(parsed[0])
        if fixed is parsed[0]:
            return body
        return _dump(fixed)

    async def _event(self, event: bytes, end: bytes) -> bytes:
        sep = end[: len(end) // 2] or b"\n"
        lines = event.split(sep)
        found = _event_data(event, end or b"\n\n")
        if len(found) != 1 or not self._is_reply(found[0]):
            return event + end
        fixed = await self.fix(found[0])
        if fixed is found[0]:
            return event + end
        at = next(i for i, ln in enumerate(lines) if ln.startswith(b"data:"))
        kept = [ln for ln in lines if not ln.startswith(b"data:")]
        kept.insert(min(at, len(kept)), b"data: " + _dump(fixed))
        return sep.join(kept) + (end or sep + sep)


class _Collector:
    """The ``send`` given to the app for the middleware's own requests."""

    def __init__(self, rid: str, done: asyncio.Event) -> None:
        self.rid = rid
        self.done = done
        self.mode = "raw"
        self.buf = b""
        self.reply: Optional[dict] = None
        self.status = 0
        self.location: Optional[str] = None

    async def __call__(self, message: Message) -> None:
        kind = message.get("type")
        if kind == "http.response.start":
            self.status = int(message.get("status", 0))
            self.mode = _kind(message)
            for k, v in message.get("headers", []):
                if bytes(k).lower() == b"location":
                    self.location = bytes(v).decode("latin-1")
            if self.mode == "raw":
                self.done.set()
            return
        if kind != "http.response.body" or self.mode == "raw" or self.reply is not None:
            return
        more = message.get("more_body", False)
        self.buf += message.get("body", b"")
        found: List[Any] = []
        if self.mode == "json":
            if not more:
                found = _parse(self.buf)
        else:
            while True:
                m = _EVENT_END.search(self.buf)
                if m is None:
                    break
                event, end, self.buf = self.buf[:m.start()], m.group(0), self.buf[m.end():]
                found += _event_data(event, end)
            if not more and self.buf:
                found += _event_data(self.buf, b"\n\n")
        for item in found:
            if isinstance(item, dict) and "method" not in item and item.get("id") == self.rid:
                self.reply = item
                self.done.set()
        if not more:
            self.done.set()


def _dump(msg: Any) -> bytes:
    return json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode()


def _parse(data: bytes) -> List[Any]:
    try:
        parsed = json.loads(data)
    except ValueError:
        return []
    return parsed if isinstance(parsed, list) else [parsed]


def _event_data(event: bytes, end: bytes) -> List[Any]:
    sep = end[: len(end) // 2] or b"\n"
    data = [ln[5:] for ln in event.split(sep) if ln.startswith(b"data:")]
    if not data:
        return []
    return _parse(b"\n".join(d[1:] if d.startswith(b" ") else d for d in data))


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


def _routing(headers: Headers, msg: dict) -> Headers:
    """2026-07-28 servers check that ``Mcp-Method`` / ``Mcp-Name`` match the body: the
    middleware's requests borrow a ``tools/call``'s headers, so reset them."""
    if not any(bytes(k).lower() == b"mcp-method" for k, _ in headers):
        return headers
    out = [(k, v) for k, v in headers if bytes(k).lower() not in (b"mcp-method", b"mcp-name")]
    out.append((b"mcp-method", msg["method"].encode()))
    params = msg.get("params") or {}
    name = params.get("uri") if msg["method"] == "resources/read" else \
        params.get("name") if msg["method"] == "prompts/get" else None
    if isinstance(name, str):
        out.append((b"mcp-name", name.encode("utf-8")))
    return out


def _with_length(headers: Headers, n: int) -> Headers:
    out = [(k, v) for k, v in headers if bytes(k).lower() != b"content-length"]
    out.append((b"content-length", str(n).encode()))
    return out


async def _respond(send: Send, reply: dict) -> None:
    data = _dump(reply)
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(data)).encode())]})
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


__all__ = ["RemoteResourceTools"]
