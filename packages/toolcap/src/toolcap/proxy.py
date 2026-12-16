"""``toolcap proxy``: page the oversized results of any stdio MCP server.

The proxy starts the server and sits between it and the client. It adds a ``cursor``
parameter to every tool in ``tools/list``. When a ``tools/call`` result is over the budget,
the model gets the first page and a ``next_cursor``; the full result stays in the proxy's
memory, so the next pages come from there without calling the server again (if it was
forgotten, the proxy calls the server again with the same arguments). Everything else
passes through unchanged.
"""

from __future__ import annotations

import json
import sys
import threading
from collections import OrderedDict
from typing import Any, BinaryIO, Dict, List, Optional, TextIO, Tuple

from ._relay import Relay
from .core import Cap, _fingerprint, decode_cursor, jsonable
from .errors import CursorError

#: How many full results the proxy keeps for paging.
CACHE_SIZE = 16

#: What to do with a reply: ("list",) or ("call", tool, cursor; None to trim, "" first page).
Pending = Tuple[Any, ...]

#: The first protocol revision where every result needs a ``resultType``.
STATELESS_REVISION = "2026-07-28"


class CapProxy:
    """The message hooks, kept apart from the process handling so they are easy to test."""

    def __init__(self, cap: Optional[Cap] = None, *, trim: bool = False, quiet: bool = False,
                 tools: Optional[Dict[str, Optional[Cap]]] = None,
                 log: Optional[TextIO] = None) -> None:
        self.log = log
        self.cap = cap or Cap()
        # Per-tool settings: a Cap with its own budget, or None to leave the tool alone.
        self.tools: Dict[str, Optional[Cap]] = dict(tools or {})
        self.trim = trim
        self.quiet = quiet
        self.param = self.cap.cursor_param
        self.paged: set = set()  # tools we added the cursor parameter to
        self._pending: Dict[str, Pending] = {}  # request id -> what to do with its reply
        self._cache: "OrderedDict[str, Any]" = OrderedDict()
        self._lock = threading.Lock()

    # ------------------------------------------------------------ client -> server

    def to_server(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        out, replies, pending = self.prepare(msg)
        if pending is not None:
            with self._lock:
                self._pending[_key(msg["id"])] = pending
        return out, replies

    def prepare(self, msg: dict) -> Tuple[Optional[dict], List[dict], Optional[Pending]]:
        """Look at a client request: ``(request to send on, replies to send back, pending)``.

        ``pending`` says what :meth:`finish` must do with the server's reply to this request
        (``None``: nothing). The stdio proxy keeps it by request id; the HTTP middleware keeps
        it with the HTTP request, so ids from different clients can't mix.
        """
        method = msg.get("method")
        if "id" not in msg:
            return msg, [], None
        if method == "tools/list":
            return msg, [], ("list",)
        if method != "tools/call" or not isinstance(msg.get("params"), dict):
            return msg, [], None
        params = msg["params"]
        name = params.get("name")
        if not isinstance(name, str) or self._off(name):
            return msg, [], None
        cap = self._cap(name)
        if name not in self.paged:
            return msg, [], ("call", name, None)
        args = params.get("arguments")
        args = dict(args) if isinstance(args, dict) else {}
        cursor = args.pop(self.param, "")
        cursor = cursor if isinstance(cursor, str) else ""
        if cursor:
            stateless = _stateless_era(params)
            try:
                _, fp = decode_cursor(cursor)
            except CursorError as exc:
                return None, [_result(msg["id"], str(exc), error=True, stateless=stateless)], None
            with self._lock:
                data = self._cache.get(fp)
                if data is not None:
                    self._cache.move_to_end(fp)
            if data is not None:
                try:
                    page = cap.page(data, cursor)
                except (CursorError, ValueError) as exc:
                    return None, [_result(msg["id"], str(exc), error=True,
                                          stateless=stateless)], None
                return None, [_result(msg["id"], page, stateless=stateless)], None
        pending: Pending = ("call", name, cursor)
        if self.param not in (params.get("arguments") or {}):
            return msg, [], pending
        return dict(msg, params=dict(params, arguments=args)), [], pending

    # ------------------------------------------------------------ server -> client

    def to_client(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        if "method" in msg or "id" not in msg:  # a request or notification from the server
            return msg, []
        with self._lock:
            pending = self._pending.pop(_key(msg["id"]), None)
        return self.finish(msg, pending), []

    def finish(self, msg: dict, pending: Optional[Pending]) -> dict:
        """The server's reply to a request that :meth:`prepare` returned ``pending`` for."""
        if pending is None:
            return msg
        if pending[0] == "list":
            return self._tools(msg)
        return self._result(msg, pending[1], pending[2])

    def _tools(self, msg: dict) -> dict:
        result = msg.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
            return msg
        hint = (f"Long results come in pages: if a result has a next_cursor, call again with the "
                f"same arguments and {self.param} set to it.")
        tools = []
        for tool in result["tools"]:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                tools.append(tool)
                continue
            if self._off(tool["name"]):
                self.paged.discard(tool["name"])  # passed through exactly as the server sent it
                tools.append(tool)
                continue
            tool = dict(tool)
            # A cut or paged result can't match an output schema, and clients that see one
            # expect structuredContent that matches it.
            tool.pop("outputSchema", None)
            schema = tool.get("inputSchema")
            props = schema.get("properties") if isinstance(schema, dict) else None
            if (self.trim or not isinstance(schema, dict)
                    or (props is not None and not isinstance(props, dict))
                    or self.param in (props or {})):
                self.paged.discard(tool["name"])  # results are trimmed instead of paged
                tools.append(tool)
                continue
            props = dict(props or {})
            props[self.param] = {
                "type": "string",
                "description": "Leave empty. To get the next page of a long result, pass the "
                               "next_cursor it gave.",
            }
            tool["inputSchema"] = dict(schema, properties=props)
            desc = tool.get("description") or ""
            tool["description"] = f"{desc}\n\n{hint}" if desc else hint
            self.paged.add(tool["name"])
            tools.append(tool)
        return dict(msg, result=dict(result, tools=tools))

    def _result(self, msg: dict, name: str, cursor: Optional[str]) -> dict:
        result = msg.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("content"), list):
            return msg
        blocks = result["content"]
        texts = [b.get("text") for b in blocks
                 if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]
        if not texts:
            return msg
        text = "\n".join(texts)
        cap = self._cap(name)
        if not cursor and cap.fits(text):
            return msg
        data: Any = text
        if text.lstrip()[:1] in ("[", "{"):
            try:
                data = json.loads(text)
            except ValueError:
                pass
        try:
            if cursor is None or self.trim:
                out = cap.trim(data)
            else:
                out = cap.page(data, cursor)
                with self._lock:
                    fp = _data_fp(cap, data)
                    self._cache[fp] = data
                    self._cache.move_to_end(fp)
                    while len(self._cache) > CACHE_SIZE:
                        self._cache.popitem(last=False)
        except (CursorError, ValueError) as exc:
            return dict(msg, result={"content": [{"type": "text", "text": str(exc)}], "isError": True})
        if not self.quiet and not cursor:
            print(f"toolcap: {name}: result of about {cap.count(text):,} tokens "
                  f"{'cut' if cursor is None or self.trim else 'paged'} to fit "
                  f"{cap.max_tokens:,}", file=self.log or sys.stderr, flush=True)
        others = [b for b in blocks if not (isinstance(b, dict) and b.get("type") == "text")]
        new = {k: v for k, v in result.items() if k not in ("content", "structuredContent")}
        new["content"] = (others if not cursor else []) + [{"type": "text", "text": out}]
        return dict(msg, result=new)

    def _cap(self, name: str) -> Cap:
        return self.tools.get(name) or self.cap

    def _off(self, name: str) -> bool:
        return name in self.tools and self.tools[name] is None



def _data_fp(cap: Cap, data: Any) -> str:
    """The fingerprint ``cap.page`` puts in its cursors for ``data``."""
    if isinstance(data, str):
        return _fingerprint(data)
    return _fingerprint(cap._dumps(jsonable(data)))


def _key(value: Any) -> str:
    return repr(value)  # ids may be numbers or strings; 1 and "1" are different requests


def _stateless_era(params: Any) -> bool:
    """True if the request names protocol 2026-07-28 or later in ``_meta``."""
    meta = params.get("_meta") if isinstance(params, dict) else None
    version = meta.get("io.modelcontextprotocol/protocolVersion") if isinstance(meta, dict) else None
    return isinstance(version, str) and version >= STATELESS_REVISION


def _result(id_: Any, text: str, *, error: bool = False, stateless: bool = False) -> dict:
    result: Dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if error:
        result["isError"] = True
    if stateless:
        result["resultType"] = "complete"  # required on every result since 2026-07-28
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def run(command: List[str], cap: Optional[Cap] = None, *, trim: bool = False, quiet: bool = False,
        tools: Optional[Dict[str, Optional[Cap]]] = None,
        stdin: Optional[BinaryIO] = None, stdout: Optional[BinaryIO] = None) -> int:
    proxy = CapProxy(cap, trim=trim, quiet=quiet, tools=tools)
    relay = Relay(command, to_server=proxy.to_server, to_client=proxy.to_client,
                  stdin=stdin, stdout=stdout, name="toolcap proxy")
    return relay.run()
