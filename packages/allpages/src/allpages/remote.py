"""ASGI middleware that joins paginated list replies of a Streamable HTTP MCP server.

Wrap the server's ASGI app, or a :class:`allpages.forward.Forward` to a remote server::

    from allpages.remote import AllPages
    app = AllPages(mcp.streamable_http_app())

When a client POSTs ``tools/list``, ``prompts/list``, ``resources/list`` or
``resources/templates/list`` and the reply carries a ``nextCursor``, the middleware asks the
wrapped app for the next pages itself (same URL, same headers, so the session id and the
client's credentials go along) and answers with one reply holding every item, as
``application/json`` or as an SSE stream, whichever the server used. Everything else (other
requests, batches, GET streams, DELETE, other paths, compressed or non-200 responses) passes
through untouched. No dependencies: the ``http`` extra is only for ``allpages http``.
"""

from __future__ import annotations

import copy
import itertools
import json
import re
import sys
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, TextIO, Tuple

from .pager import LISTS, _Walk

Scope = Dict[str, Any]
Message = Dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

_EVENT_END = re.compile(rb"\r\n\r\n|\n\n|\r\r")


class _Captured:
    """A whole response from the wrapped app, kept to be read or sent on unchanged."""

    def __init__(self) -> None:
        self.start: Optional[Message] = None
        self.body = b""
        self.done = False

    async def __call__(self, message: Message) -> None:
        if message.get("type") == "http.response.start":
            self.start = message
        elif message.get("type") == "http.response.body":
            self.body += message.get("body", b"")
            if not message.get("more_body", False):
                self.done = True

    @property
    def status(self) -> int:
        return int((self.start or {}).get("status", 0))

    def header(self, name: bytes) -> bytes:
        for k, v in (self.start or {}).get("headers", []):
            if bytes(k).lower() == name:
                return bytes(v)
        return b""

    @property
    def kind(self) -> str:
        """``json``, ``sse`` or ``raw`` (anything we must not touch)."""
        encoding = self.header(b"content-encoding").lower()
        if self.status != 200 or not self.done or encoding not in (b"", b"identity"):
            return "raw"
        ctype = self.header(b"content-type").split(b";")[0].strip().lower()
        return {b"application/json": "json", b"text/event-stream": "sse"}.get(ctype, "raw")

    async def send_to(self, send: Send) -> None:
        if self.start is None:
            return
        await send(self.start)
        await send({"type": "http.response.body", "body": self.body, "more_body": False})


def _events(body: bytes) -> List[Tuple[bytes, bytes, Any]]:
    """Split an SSE body into (event, separator, parsed JSON data or None)."""
    out: List[Tuple[bytes, bytes, Any]] = []
    rest = body
    while rest:
        m = _EVENT_END.search(rest)
        if m is None:
            event, end, rest = rest, b"", b""
        else:
            event, end, rest = rest[:m.start()], m.group(0), rest[m.end():]
        sep = end[: len(end) // 2] or b"\n"
        data = [ln[5:] for ln in event.split(sep) if ln.startswith(b"data:")]
        parsed = None
        if data:
            try:
                parsed = json.loads(b"\n".join(d[1:] if d.startswith(b" ") else d for d in data))
            except ValueError:
                parsed = None
        out.append((event, end, parsed))
    return out


def _with_data(event: bytes, end: bytes, msg: dict) -> bytes:
    """The SSE ``event`` with its data lines replaced by ``msg`` (event id and type kept)."""
    sep = end[: len(end) // 2] or b"\n"
    lines = event.split(sep)
    payload = b"data: " + json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode()
    at = next(i for i, ln in enumerate(lines) if ln.startswith(b"data:"))
    kept = [ln for ln in lines if not ln.startswith(b"data:")]
    kept.insert(min(at, len(kept)), payload)
    return sep.join(kept) + (end or b"\n\n")


def _same_id(a: Any, b: Any) -> bool:
    return type(a) is type(b) and a == b or (
        isinstance(a, (int, float)) and isinstance(b, (int, float))
        and not isinstance(a, bool) and not isinstance(b, bool) and a == b)


def _find_reply(cap: _Captured, rid: Any) -> Optional[dict]:
    """The JSON-RPC response to request ``rid`` in a captured JSON or SSE response."""
    if cap.kind == "json":
        try:
            parsed = json.loads(cap.body)
        except ValueError:
            return None
        items = parsed if isinstance(parsed, list) else [parsed]
    elif cap.kind == "sse":
        items = [p for _, _, p in _events(cap.body)]
    else:
        return None
    for item in items:
        if isinstance(item, dict) and "method" not in item and _same_id(item.get("id"), rid):
            return item
    return None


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


class AllPages:
    """Give clients every page of the wrapped Streamable HTTP MCP server's lists.

    ``max_pages`` caps the pages followed for one request (the reply then keeps the
    ``nextCursor`` of the page it stopped at). ``methods`` limits which list methods are
    followed (default: all four). ``path`` limits the middleware to one URL path.
    """

    def __init__(self, app: Callable[..., Awaitable[None]], *, max_pages: int = 100,
                 methods: Optional[List[str]] = None, path: Optional[str] = None,
                 quiet: bool = False, log: Optional[TextIO] = None,
                 name: str = "allpages") -> None:
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        unknown = [m for m in (methods or []) if m not in LISTS]
        if unknown:
            raise ValueError(f"not a paginated list method: {', '.join(unknown)}")
        self.app = app
        self.max_pages = max_pages
        self.methods = set(methods or LISTS)
        self.path = path.rstrip("/") if path else None
        self.quiet = quiet
        self.log = log
        self.name = name
        self._prefix = f"allpages-{uuid.uuid4().hex[:8]}-"
        self._ids = itertools.count(1)
        # Totals per method, for tests: method -> (pages, items).
        self.stats: Dict[str, Tuple[int, int]] = {}

    def _say(self, text: str) -> None:
        if self.quiet:
            return
        try:
            print(f"{self.name}: {text}", file=self.log or sys.stderr, flush=True)
        except (OSError, ValueError):
            pass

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
        if (not isinstance(msg, dict) or msg.get("method") not in self.methods
                or "id" not in msg or early is not None):
            await self.app(scope, _replayer(body, early, receive), send)
            return

        first = _Captured()
        await self.app(scope, _replayer(body, None, receive), first)
        reply = _find_reply(first, msg["id"])
        result = reply.get("result") if reply else None
        if not isinstance(result, dict):
            await first.send_to(send)  # an error, a non-200 or a body we can't read
            return

        params = msg.get("params")
        walk = _Walk(msg["id"], msg["method"], params if isinstance(params, dict) else {})
        cursor0 = walk.params.get("cursor")
        if isinstance(cursor0, str):
            walk.cursors.add(cursor0)
        walk.add(result)
        joined = await self._follow(walk, result.get("nextCursor"), scope, receive)
        pages, items = self.stats.get(walk.method, (0, 0))
        self.stats[walk.method] = (max(pages, walk.pages), max(items, len(walk.items)))
        if joined is None:
            await first.send_to(send)  # not paginated: the server's reply, byte for byte
            return
        await self._send_joined(first, msg["id"], joined, send)

    async def _follow(self, walk: _Walk, cursor: Any, scope: Scope,
                      receive: Receive) -> Optional[dict]:
        """Fetch the pages after the first; None when there was nothing to join."""
        while True:
            if not isinstance(cursor, str) or cursor == "":
                break
            if cursor in walk.cursors:
                self._say(f"{walk.method}: the server sent cursor {cursor!r} twice; stopped "
                          f"after {walk.pages} page(s)")
                return walk.reply()
            if walk.pages >= self.max_pages:
                self._say(f"{walk.method}: stopped at --max-pages {self.max_pages}; the reply "
                          "keeps nextCursor")
                return walk.reply(cursor)
            walk.cursors.add(cursor)
            params = copy.deepcopy(walk.params)
            params["cursor"] = cursor
            meta = params.get("_meta")
            if isinstance(meta, dict):
                meta.pop("progressToken", None)  # progress belongs to the client's own request
                if not meta:
                    params.pop("_meta")
            walk.params = params
            new_id = f"{self._prefix}{next(self._ids)}"
            body = json.dumps({"jsonrpc": "2.0", "id": new_id, "method": walk.method,
                               "params": params}, separators=(",", ":")).encode()
            headers = [(k, v) for k, v in scope.get("headers", [])
                       if bytes(k).lower() != b"content-length"]
            headers.append((b"content-length", str(len(body)).encode()))
            cap = _Captured()
            await self.app(dict(scope, headers=headers), _replayer(body, None, receive), cap)
            page = _find_reply(cap, new_id)
            result = page.get("result") if page else None
            if not isinstance(result, dict):
                error = (page or {}).get("error")
                why = error.get("message", "error") if isinstance(error, dict) \
                    else f"HTTP {cap.status}" if cap.status != 200 else "no result"
                self._say(f"{walk.method}: page {walk.pages + 1} failed ({why}); returning the "
                          f"{len(walk.items)} {walk.key} from {walk.pages} page(s)")
                return walk.reply(cursor)
            walk.add(result)
            cursor = result.get("nextCursor")
        if walk.pages == 1 and not walk.dropped:
            return None
        if walk.pages > 1:
            self._say(f"{walk.method}: joined {walk.pages} pages, {len(walk.items)} {walk.key}"
                      + (f" ({walk.dropped} repeated item(s) dropped)" if walk.dropped else ""))
        else:
            self._say(f"{walk.method}: dropped {walk.dropped} repeated item(s)")
        return walk.reply()

    async def _send_joined(self, first: _Captured, rid: Any, joined: dict, send: Send) -> None:
        if first.kind == "json":
            data = json.dumps(joined, ensure_ascii=False, separators=(",", ":")).encode()
        else:  # sse: the first response's events, with the reply event replaced
            data = b""
            for event, end, parsed in _events(first.body):
                if (isinstance(parsed, dict) and "method" not in parsed
                        and _same_id(parsed.get("id"), rid)):
                    data += _with_data(event, end, joined)
                else:
                    data += event + end
        assert first.start is not None
        headers = [(k, v) for k, v in first.start.get("headers", [])
                   if bytes(k).lower() != b"content-length"]
        headers.append((b"content-length", str(len(data)).encode()))
        await send(dict(first.start, headers=headers))
        await send({"type": "http.response.body", "body": data, "more_body": False})
