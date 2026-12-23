"""ASGI middleware that flattens the tool results of a Streamable HTTP MCP server.

Wrap the server's ASGI app, or a :class:`flatresult.forward.Forward` to a remote server::

    from flatresult.remote import FlatResult
    app = FlatResult(mcp.streamable_http_app())

It does over HTTP what ``flatresult proxy`` does over stdio: the result of each ``tools/call``
is rewritten with :func:`flatresult.flatten`, so ``structuredContent``-only results, resource
links, embedded resources and audio reach the client as text and image blocks. Linked
resources are read with the server's own ``resources/read``, sent with the calling client's
headers (``Mcp-Session-Id``, ``Authorization``...), so they are read as that client.

Replies come back as ``application/json`` or as an SSE stream, whichever the server used. SSE
events are passed on as they arrive (progress notifications are not held back); only the
event carrying the tool result waits for the linked resources. Everything else (other
requests, batches, GET streams, DELETE, other paths, compressed or non-200 responses) passes
through untouched. No dependencies: the ``http`` extra is only for ``flatresult http``.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import re
import sys
from typing import Any, Awaitable, Callable, Dict, List, Optional, TextIO, Tuple

from .core import DEFAULT_MAX_TEXT, STRUCTURED_MODES, flatten, links
from .proxy import ENVELOPE_PREFIX, READ_ID_PREFIX, _unique

Scope = Dict[str, Any]
Message = Dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
Headers = List[Tuple[bytes, bytes]]

_EVENT_END = re.compile(rb"\r\n\r\n|\n\n|\r\r")


class FlatResult:
    """Flatten the tool results of the wrapped Streamable HTTP MCP server.

    ``keep``, ``inline``, ``max_links``, ``max_text``, ``structured``, ``join`` and ``timeout`` work as
    in ``flatresult proxy``. ``path`` limits the middleware to one URL path. Reports go to
    ``log`` (default stderr) unless ``quiet``.
    """

    def __init__(self, app: Callable[..., Awaitable[None]], *, keep: bool = False,
                 inline: bool = True, max_links: int = 5, max_text: int = DEFAULT_MAX_TEXT,
                 structured: str = "missing", join: bool = False, timeout: float = 10.0,
                 path: Optional[str] = None, quiet: bool = False,
                 log: Optional[TextIO] = None) -> None:
        if structured not in STRUCTURED_MODES:
            raise ValueError(f"structured must be one of {', '.join(STRUCTURED_MODES)}")
        self.app = app
        self.keep = keep
        self.inline = inline
        self.max_links = max_links
        self.max_text = max_text
        self.structured = structured
        self.join = join
        self.timeout = timeout
        self.path = path.rstrip("/") if path else None
        self.quiet = quiet
        self.log = log
        self.flattened = 0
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
        if (not isinstance(msg, dict) or msg.get("method") != "tools/call" or "id" not in msg
                or early is not None):
            await self.app(scope, _replayer(body, early, receive), send)
            return
        params = msg.get("params")
        meta = params.get("_meta") if isinstance(params, dict) else None

        async def fix(reply: dict) -> dict:
            return await self.fix(scope, reply, meta if isinstance(meta, dict) else None)

        await self.app(scope, _replayer(body, None, receive), _Rewriter(send, fix, msg["id"]))

    async def fix(self, scope: Scope, reply: dict, meta: Optional[dict] = None) -> dict:
        """``reply`` (a JSON-RPC response to ``tools/call``) with its result flattened, reading
        linked resources from the app with the headers of the request in ``scope``."""
        result = reply.get("result")
        if not isinstance(result, dict):
            return reply
        uris = _unique(links(result))[: self.max_links] if self.inline else []
        contents: Dict[str, Optional[List[dict]]] = {}
        if uris:
            read = await asyncio.gather(*(self._read(scope, uri, meta) for uri in uris))
            contents = dict(zip(uris, read))
        flat = flatten(result, keep=self.keep, read=contents.get if contents else None,
                       max_text=self.max_text, structured=self.structured, join=self.join)
        if not flat.changed:
            return reply
        self.flattened += 1
        self._say("; ".join(str(c) for c in flat.changes))
        return dict(reply, result=flat.result)

    async def _read(self, scope: Scope, uri: str, meta: Optional[dict]) -> Optional[List[dict]]:
        params: Dict[str, Any] = {"uri": uri}
        envelope = {k: v for k, v in (meta or {}).items()
                    if isinstance(k, str) and k.startswith(ENVELOPE_PREFIX)}
        if envelope:  # 2026-07-28 servers want the client's envelope in every request
            params["_meta"] = envelope
        rid = f"{READ_ID_PREFIX}{next(self._ids)}"
        req = {"jsonrpc": "2.0", "id": rid, "method": "resources/read", "params": params}
        try:
            reply, error = await asyncio.wait_for(self._ask(scope, req), self.timeout)
        except asyncio.TimeoutError:
            reply, error = None, f"no answer within {self.timeout:g}s"
        result = reply.get("result") if reply is not None else None
        found = result.get("contents") if isinstance(result, dict) else None
        if isinstance(found, list):
            return found
        if error is None and reply is not None:
            error = str(reply.get("error"))[:200]
        self._say(f"can't read {uri}: {error}")
        return None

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

    def _say(self, text: str) -> None:
        if not self.quiet:
            print(f"flatresult: {text}", file=self.log or sys.stderr, flush=True)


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
        return isinstance(item, dict) and "method" not in item and _same_id(item.get("id"), self.rid)

    async def _json(self, body: bytes) -> bytes:
        try:
            parsed = json.loads(body)
        except ValueError:
            return body
        if not self._is_reply(parsed):
            return body
        fixed = await self.fix(parsed)
        if fixed is parsed:
            return body
        return json.dumps(fixed, ensure_ascii=False, separators=(",", ":")).encode()

    async def _event(self, event: bytes, end: bytes) -> bytes:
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
        fixed = await self.fix(parsed)
        if fixed is parsed:
            return event + end
        payload = b"data: " + json.dumps(fixed, ensure_ascii=False, separators=(",", ":")).encode()
        at = next(i for i, ln in enumerate(lines) if ln.startswith(b"data:"))
        kept = [ln for ln in lines if not ln.startswith(b"data:")]
        kept.insert(min(at, len(kept)), payload)
        return sep.join(kept) + (end or sep + sep)


class _Collector:
    """The ``send`` given to the app for the middleware's own ``resources/read``."""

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
    middleware's ``resources/read`` borrows a ``tools/call``'s headers, so reset them."""
    if not any(bytes(k).lower() == b"mcp-method" for k, _ in headers):
        return headers
    out = [(k, v) for k, v in headers if bytes(k).lower() not in (b"mcp-method", b"mcp-name")]
    out.append((b"mcp-method", msg["method"].encode()))
    out.append((b"mcp-name", msg["params"]["uri"].encode()))
    return out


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


__all__ = ["FlatResult"]
