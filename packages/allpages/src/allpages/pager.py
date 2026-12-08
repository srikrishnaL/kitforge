"""Follow ``nextCursor`` for the client, so it gets every page of a paginated list in one reply.

MCP servers may split ``tools/list``, ``prompts/list``, ``resources/list`` and
``resources/templates/list`` into pages: each result carries a ``nextCursor`` and the client
is meant to ask again with ``params.cursor``. Many clients never do, so everything after the
first page is silently missing.

:class:`Pager` sits between client and server. When the server answers a list request with a
``nextCursor``, the Pager holds the reply back, asks the server for the next page itself, and
when the last page arrives sends the client one reply with every item and no ``nextCursor``.
Everything else passes through untouched.
"""

from __future__ import annotations

import copy
import itertools
import sys
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, TextIO, Tuple

# The list methods that may be paginated, and the key of the item array in each result.
LISTS: Dict[str, str] = {
    "tools/list": "tools",
    "prompts/list": "prompts",
    "resources/list": "resources",
    "resources/templates/list": "resourceTemplates",
}

# The field that names an item, used to drop an item a server repeats on two pages.
_KEYS: Dict[str, str] = {
    "tools": "name",
    "prompts": "name",
    "resources": "uri",
    "resourceTemplates": "uriTemplate",
}

Send = Callable[[dict], None]


class _Walk:
    """One list request whose pages are being collected."""

    def __init__(self, client_id: Any, method: str, params: dict) -> None:
        self.client_id = client_id
        self.method = method
        self.key = LISTS[method]
        self.params = params
        self.first: Optional[dict] = None  # the first page's result, minus its items
        self.items: List[Any] = []
        self.seen: set = set()
        self.cursors: set = set()
        self.pages = 0
        self.dropped = 0
        self.current: Any = client_id  # id of the request the server is answering now

    def add(self, result: dict) -> None:
        if self.first is None:
            self.first = {k: v for k, v in result.items() if k not in (self.key, "nextCursor")}
        self.pages += 1
        name_key = _KEYS[self.key]
        for item in result.get(self.key) or []:
            name = item.get(name_key) if isinstance(item, dict) else None
            if isinstance(name, str):
                if name in self.seen:
                    self.dropped += 1
                    continue
                self.seen.add(name)
            self.items.append(item)

    def reply(self, next_cursor: Optional[str] = None) -> dict:
        result = dict(self.first or {})
        result[self.key] = self.items
        if next_cursor is not None:
            result["nextCursor"] = next_cursor
        return {"jsonrpc": "2.0", "id": self.client_id, "result": result}


class Pager:
    """Rewrites one client/server connection so list replies hold every page.

    ``to_server`` and ``to_client`` are relay hooks: each takes a message and returns
    ``(message to pass on or None, messages to send back the other way)``. ``send_server``
    sends a message of the Pager's own (a follow-up page request) to the server.

    ``max_pages`` caps the pages followed for one request (the reply then keeps the
    ``nextCursor`` of the page it stopped at). ``methods`` limits which list methods are
    followed (default: all four).
    """

    def __init__(self, send_server: Send, *, max_pages: int = 100,
                 methods: Optional[List[str]] = None, quiet: bool = False,
                 log: Optional[TextIO] = None, name: str = "allpages") -> None:
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        unknown = [m for m in (methods or []) if m not in LISTS]
        if unknown:
            raise ValueError(f"not a paginated list method: {', '.join(unknown)}")
        self.send_server = send_server
        self.max_pages = max_pages
        self.methods = set(methods or LISTS)
        self.quiet = quiet
        self.log = log
        self.name = name
        self._lock = threading.Lock()
        self._prefix = f"allpages-{uuid.uuid4().hex[:8]}-"
        self._ids = itertools.count(1)
        self._by_id: Dict[Any, _Walk] = {}  # id the server will answer -> walk
        self._by_client: Dict[Any, _Walk] = {}  # client's request id -> walk
        # Totals per method, for `allpages check` and tests: method -> (pages, items).
        self.stats: Dict[str, Tuple[int, int]] = {}

    def _say(self, text: str) -> None:
        if self.quiet:
            return
        stream = self.log or sys.stderr
        try:
            print(f"{self.name}: {text}", file=stream, flush=True)
        except (OSError, ValueError):
            pass

    @staticmethod
    def _key(value: Any) -> Any:
        # JSON-RPC ids are strings or numbers; 1 and 1.0 are the same id once parsed.
        return ("n", value) if isinstance(value, (int, float)) and not isinstance(value, bool) \
            else ("s", value) if isinstance(value, str) else ("o", repr(value))

    # -- client -> server ------------------------------------------------------------------

    def to_server(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        method = msg.get("method")
        if method in self.methods and "id" in msg:
            params = msg.get("params")
            walk = _Walk(msg["id"], method, params if isinstance(params, dict) else {})
            cursor = walk.params.get("cursor")
            if isinstance(cursor, str):
                walk.cursors.add(cursor)
            with self._lock:
                self._by_id[self._key(msg["id"])] = walk
                self._by_client[self._key(msg["id"])] = walk
        elif method == "notifications/cancelled":
            params = msg.get("params") or {}
            with self._lock:
                walk = self._by_client.pop(self._key(params.get("requestId")), None)
                if walk is not None:
                    self._by_id.pop(self._key(walk.current), None)
            if walk is not None and walk.current != walk.client_id:
                # The server is working on our follow-up, not the client's request.
                new = copy.deepcopy(msg)
                new["params"]["requestId"] = walk.current
                return new, []
        return msg, []

    # -- server -> client ------------------------------------------------------------------

    def to_client(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        if "method" in msg or "id" not in msg:
            return msg, []  # a request or notification from the server
        with self._lock:
            walk = self._by_id.pop(self._key(msg["id"]), None)
        if walk is None:
            rid = msg["id"]
            if isinstance(rid, str) and rid.startswith(self._prefix):
                return None, []  # the late reply to a follow-up the client cancelled
            return msg, []
        ours = walk.current != walk.client_id

        result = msg.get("result")
        if not isinstance(result, dict):
            # An error. On the first page the client gets it as is; on a later page it gets
            # the pages so far, with the cursor that failed so a paging client can retry.
            self._done(walk)
            if not ours:
                return msg, []
            error = msg.get("error") if isinstance(msg.get("error"), dict) else {}
            cursor = walk.params.get("cursor")
            self._say(f"{walk.method}: page {walk.pages + 1} failed "
                      f"({error.get('message', 'no result')}); returning the "
                      f"{len(walk.items)} {walk.key} from {walk.pages} page(s)")
            return walk.reply(cursor if isinstance(cursor, str) else None), []

        walk.add(result)
        cursor = result.get("nextCursor")
        if not isinstance(cursor, str) or cursor == "":
            return self._finish(walk, msg), []
        if cursor in walk.cursors:
            self._say(f"{walk.method}: the server sent cursor {cursor!r} twice; stopped after "
                      f"{walk.pages} page(s)")
            return self._finish(walk, msg), []
        if walk.pages >= self.max_pages:
            self._say(f"{walk.method}: stopped at --max-pages {self.max_pages}; the reply keeps "
                      "nextCursor")
            self._done(walk)
            return walk.reply(cursor), []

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
        with self._lock:
            if self._by_client.get(self._key(walk.client_id)) is not walk:
                return None, []  # cancelled meanwhile
            walk.current = new_id
            self._by_id[self._key(new_id)] = walk
        self.send_server({"jsonrpc": "2.0", "id": new_id, "method": walk.method,
                          "params": params})
        return None, []

    def _done(self, walk: _Walk) -> None:
        with self._lock:
            self._by_client.pop(self._key(walk.client_id), None)
        pages, items = self.stats.get(walk.method, (0, 0))
        self.stats[walk.method] = (max(pages, walk.pages), max(items, len(walk.items)))

    def _finish(self, walk: _Walk, msg: dict) -> dict:
        self._done(walk)
        if walk.pages == 1 and not walk.dropped and "nextCursor" not in msg["result"]:
            return msg  # not paginated: pass the server's reply on byte for byte
        if walk.pages > 1:
            self._say(f"{walk.method}: joined {walk.pages} pages, {len(walk.items)} {walk.key}"
                      + (f" ({walk.dropped} repeated item(s) dropped)" if walk.dropped else ""))
        elif walk.dropped:
            self._say(f"{walk.method}: dropped {walk.dropped} repeated item(s)")
        return walk.reply()
