"""``allpages check``: does a server paginate its lists, and what would a client miss?

Starts the server, initializes, and follows ``nextCursor`` for every list the server's
capabilities announce, counting the items on each page.
"""

from __future__ import annotations

import json
import queue
import shutil
import subprocess
import sys
import threading
from typing import Any, Dict, List, Optional

from . import __version__
from ._relay import _lines
from .pager import LISTS

PROTOCOL = "2025-06-18"
_CAPABILITY = {"tools/list": "tools", "prompts/list": "prompts", "resources/list": "resources",
               "resources/templates/list": "resources"}


class CheckError(Exception):
    pass


class _Server:
    def __init__(self, command: List[str], timeout: float) -> None:
        exe = shutil.which(command[0])
        try:
            self.proc = subprocess.Popen([exe or command[0]] + command[1:], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         bufsize=0)
        except OSError as exc:
            raise CheckError(f"can't start {command[0]}: {exc}")
        self.timeout = timeout
        self.replies: "queue.Queue[Optional[dict]]" = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self._next = 0

    def _read(self) -> None:
        assert self.proc.stdout
        for line in _lines(self.proc.stdout):
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            for item in msg if isinstance(msg, list) else [msg]:
                if isinstance(item, dict) and "id" in item and "method" not in item:
                    self.replies.put(item)
                elif isinstance(item, dict) and "id" in item:  # a server request: say no
                    self.send({"jsonrpc": "2.0", "id": item["id"],
                               "error": {"code": -32601, "message": "not supported"}})
        self.replies.put(None)

    def send(self, msg: dict) -> None:
        assert self.proc.stdin
        try:
            self.proc.stdin.write(json.dumps(msg).encode() + b"\n")
            self.proc.stdin.flush()
        except OSError:
            pass

    def request(self, method: str, params: dict) -> dict:
        self._next += 1
        rid = self._next
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            try:
                msg = self.replies.get(timeout=self.timeout)
            except queue.Empty:
                raise CheckError(f"no reply to {method} within {self.timeout:g}s")
            if msg is None:
                raise CheckError(f"the server exited before answering {method}")
            if msg.get("id") == rid:
                if "error" in msg:
                    err = msg["error"] if isinstance(msg["error"], dict) else {}
                    raise CheckError(f"{method} failed: {err.get('message', msg['error'])}")
                result = msg.get("result")
                if not isinstance(result, dict):
                    raise CheckError(f"{method} returned no result object")
                return result

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()


def check(command: List[str], *, timeout: float = 30.0, max_pages: int = 100) -> Dict[str, Any]:
    """Walk every list of the server. Returns ``{"server": ..., "lists": {method: {...}}}``."""
    server = _Server(command, timeout)
    try:
        init = server.request("initialize", {
            "protocolVersion": PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "allpages-check", "version": __version__}})
        server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        caps = init.get("capabilities") or {}
        lists: Dict[str, Any] = {}
        for method, key in LISTS.items():
            if _CAPABILITY[method] not in caps:
                continue
            pages: List[int] = []
            params: dict = {}
            seen: set = set()
            note = ""
            while True:
                try:
                    result = server.request(method, params)
                except CheckError as exc:
                    if pages:
                        note = str(exc)
                        break
                    if method == "resources/templates/list":
                        break  # older servers announce resources but not templates
                    raise
                pages.append(len(result.get(key) or []))
                cursor = result.get("nextCursor")
                if not isinstance(cursor, str) or cursor == "":
                    break
                if cursor in seen:
                    note = f"the server repeats cursor {cursor!r}"
                    break
                if len(pages) >= max_pages:
                    note = f"stopped at {max_pages} pages"
                    break
                seen.add(cursor)
                params = {"cursor": cursor}
            if pages:
                lists[method] = {"key": key, "pages": pages, "total": sum(pages),
                                 "first_page": pages[0], "note": note}
        info = init.get("serverInfo") or {}
        return {"server": f"{info.get('name', '?')} {info.get('version', '')}".strip(),
                "lists": lists}
    finally:
        server.close()


def describe(report: Dict[str, Any]) -> str:
    lines = [f"server: {report['server']}"]
    paginated = False
    for method, info in report["lists"].items():
        pages = info["pages"]
        key = info["key"]
        if len(pages) == 1:
            lines.append(f"{method}: 1 page, {info['total']} {key}")
        else:
            paginated = True
            lines.append(f"{method}: {len(pages)} pages ({' + '.join(map(str, pages))} = "
                         f"{info['total']} {key}). Clients that ignore nextCursor see only "
                         f"{info['first_page']}.")
        if info["note"]:
            lines.append(f"  note: {info['note']}")
    if not report["lists"]:
        lines.append("the server announces no tools, prompts or resources")
    lines.append("allpages proxy will join the pages for your client." if paginated
                 else "Nothing is paginated; this server doesn't need allpages.")
    return "\n".join(lines)


def main(command: List[str], *, timeout: float, as_json: bool) -> int:
    try:
        report = check(command, timeout=timeout)
    except CheckError as exc:
        print(f"allpages check: {exc}", file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print(describe(report))
    paginated = any(len(i["pages"]) > 1 for i in report["lists"].values())
    return 1 if paginated else 0
