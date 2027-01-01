"""``mcp-tool-overrides proxy``: run a stdio MCP server with your tool overrides applied.

The proxy starts the server and passes every message through unchanged, except:

* ``tools/list`` results: hidden tools are left out and the others are renamed, redescribed
  and given the parameter changes from the rules (``nextCursor`` and the rest are kept).
* ``tools/call`` requests: the tool name is mapped back to the server's, fixed arguments are
  set and defaults filled in. A call to a hidden tool is answered by the proxy with
  ``-32602 Unknown tool`` and never reaches the server.
"""

from __future__ import annotations

import sys
import threading
from typing import Any, BinaryIO, Dict, List, Optional, TextIO, Tuple

from ._relay import Relay
from .core import Overrides


class OverrideProxy:
    """The message hooks, kept apart from the process handling so they are easy to test."""

    def __init__(self, overrides: Overrides, *, quiet: bool = False,
                 log: Optional[TextIO] = None) -> None:
        self.overrides = overrides
        self.quiet = quiet
        self.log = log or sys.stderr
        self._lists: Dict[str, bool] = {}  # request id -> first page?
        self._lock = threading.Lock()
        self._reported = False

    def say(self, text: str) -> None:
        if not self.quiet:
            print(f"mcp-tool-overrides: {text}", file=self.log)
            try:
                self.log.flush()
            except (OSError, ValueError):
                pass

    # -- client -> server -------------------------------------------------------------

    def to_server(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        method = msg.get("method")
        if "id" not in msg or not isinstance(method, str):
            return msg, []
        params = msg.get("params")
        if method == "tools/list":
            cursor = params.get("cursor") if isinstance(params, dict) else None
            with self._lock:
                self._lists[_key(msg["id"])] = cursor is None
            return msg, []
        if method == "tools/call" and isinstance(params, dict):
            with self._lock:
                try:
                    new, notes = self.overrides.call(params)
                except LookupError as exc:
                    self.say(f"refused a call to hidden tool {exc.args[0]!r}")
                    return None, [{"jsonrpc": "2.0", "id": msg["id"], "error": {
                        "code": -32602, "message": f"Unknown tool: {params.get('name')}"}}]
            for note in notes:
                self.say(note)
            if new == params:
                return msg, []
            return dict(msg, params=new), []
        return msg, []

    # -- server -> client -------------------------------------------------------------

    def to_client(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        if "method" in msg or "id" not in msg:
            return msg, []
        with self._lock:
            first = self._lists.pop(_key(msg["id"]), None)
            if first is None:
                return msg, []
            result = msg.get("result")
            tools = result.get("tools") if isinstance(result, dict) else None
            if not isinstance(tools, list):
                return msg, []
            shown = self.overrides.tools(tools, first_page=first, warn=self.say)
        if first and not self._reported:
            self._reported = True
            hidden = len(tools) - len(shown)
            self.say(f"listing {len(shown)} of {len(tools)} tools"
                     + (f" ({hidden} hidden)" if hidden else "")
                     + (" on the first page" if result.get("nextCursor") else ""))
        if shown == tools:
            return msg, []
        return dict(msg, result=dict(result, tools=shown)), []


def _key(value: Any) -> str:
    return repr(value)  # ids may be numbers or strings; 1 and "1" are different requests


def run(command: List[str], overrides: Overrides, *, quiet: bool = False,
        log: Optional[TextIO] = None, stdin: Optional[BinaryIO] = None,
        stdout: Optional[BinaryIO] = None) -> int:
    proxy = OverrideProxy(overrides, quiet=quiet, log=log)
    relay = Relay(command, to_server=proxy.to_server, to_client=proxy.to_client,
                  stdin=stdin, stdout=stdout, name="mcp-tool-overrides proxy")
    return relay.run()
