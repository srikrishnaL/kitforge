"""``mcp-outputguard proxy``: stop a client rejecting a stdio MCP server's tool results.

The proxy starts the server and passes every message through unchanged, except two answers:

* ``tools/list`` results: each tool's ``outputSchema`` is relaxed (``--schemas relax``, the
  default), removed (``strip``) or left as it is (``keep``). The client caches what it gets
  here, so a server that later adds or drops a field no longer breaks it.
* ``tools/call`` results: rewritten with :func:`mcp_outputguard.guard` against the schema the
  client got, so they always pass the client's check.
"""

from __future__ import annotations

import sys
import threading
from typing import Any, BinaryIO, Dict, List, Optional, TextIO, Tuple

from ._relay import Relay
from .core import guard, relax

SCHEMA_MODES = ("relax", "strip", "keep")
_UNSET = object()


class GuardProxy:
    """The message hooks, kept apart from the process handling so they are easy to test."""

    def __init__(self, *, schemas: str = "relax", nullable: bool = True, quiet: bool = False,
                 log: Optional[TextIO] = None) -> None:
        if schemas not in SCHEMA_MODES:
            raise ValueError(f"schemas must be one of {', '.join(SCHEMA_MODES)}")
        self.schemas = schemas
        self.nullable = nullable
        self.quiet = quiet
        self.log = log or sys.stderr
        self.rewritten = 0
        self.client_schemas: Dict[str, Optional[dict]] = {}  # tool -> schema the client holds
        self._lists: set = set()
        self._calls: Dict[str, str] = {}
        self._lock = threading.Lock()

    def say(self, text: str) -> None:
        if not self.quiet:
            print(f"mcp-outputguard: {text}", file=self.log)
            try:
                self.log.flush()
            except (OSError, ValueError):
                pass

    # -- client -> server -------------------------------------------------------------

    def to_server(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        method = msg.get("method")
        if "id" not in msg or not isinstance(method, str):
            return msg, []
        with self._lock:
            if method == "tools/list":
                self._lists.add(_key(msg["id"]))
            elif method == "tools/call":
                params = msg.get("params")
                name = params.get("name") if isinstance(params, dict) else None
                if isinstance(name, str):
                    self._calls[_key(msg["id"])] = name
        return msg, []

    # -- server -> client -------------------------------------------------------------

    def to_client(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        if "method" in msg or "id" not in msg:
            return msg, []
        key = _key(msg["id"])
        with self._lock:
            if key in self._lists:
                self._lists.discard(key)
                return self._listing(msg), []
            name = self._calls.pop(key, None)
            if name is None:
                return msg, []
            return self._result(msg, name), []

    def _listing(self, msg: dict, into: Optional[Dict[str, Optional[dict]]] = None) -> dict:
        """``msg`` (a ``tools/list`` response) with its output schemas relaxed, stripped or
        kept; the schema each tool's client now holds is saved in ``into``."""
        if into is None:
            into = self.client_schemas
        result = msg.get("result")
        tools = result.get("tools") if isinstance(result, dict) else None
        if not isinstance(tools, list):
            return msg
        out: List[Any] = []
        changed = 0
        for tool in tools:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                out.append(tool)
                continue
            schema = tool.get("outputSchema")
            if not isinstance(schema, dict):
                into[tool["name"]] = None
                out.append(tool)
                continue
            if self.schemas == "keep":
                given: Optional[dict] = schema
                out.append(tool)
            elif self.schemas == "strip":
                given = None
                out.append({k: v for k, v in tool.items() if k != "outputSchema"})
            else:
                given = relax(schema, nullable=self.nullable)
                out.append(dict(tool, outputSchema=given))
            if given is not schema:
                changed += 1
            into[tool["name"]] = given
        if not changed:
            return msg
        verb = "removed" if self.schemas == "strip" else "relaxed"
        self.say(f"{verb} the output schema of {changed} tool{'s' if changed != 1 else ''}")
        return dict(msg, result=dict(result, tools=out))

    def _result(self, msg: dict, name: str, schema: Any = _UNSET) -> dict:
        """``msg`` (a ``tools/call`` response for tool ``name``) repaired to fit ``schema``
        (default: the schema the client got for ``name``)."""
        result = msg.get("result")
        if not isinstance(result, dict):
            return msg
        if schema is _UNSET:
            schema = self.client_schemas.get(name)
        done = guard(result, schema)
        if not done.changed:
            return msg
        self.rewritten += 1
        for change in done.changes:
            self.say(f"{name}: {change}")
        return dict(msg, result=done.result)


def _key(value: Any) -> str:
    return repr(value)  # ids may be numbers or strings; 1 and "1" are different requests


def run(command: List[str], *, schemas: str = "relax", nullable: bool = True,
        quiet: bool = False, log: Optional[TextIO] = None, stdin: Optional[BinaryIO] = None,
        stdout: Optional[BinaryIO] = None) -> int:
    proxy = GuardProxy(schemas=schemas, nullable=nullable, quiet=quiet, log=log)
    relay = Relay(command, to_server=proxy.to_server, to_client=proxy.to_client,
                  stdin=stdin, stdout=stdout, name="mcp-outputguard proxy")
    return relay.run()
