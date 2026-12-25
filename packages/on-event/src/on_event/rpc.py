"""A small MCP client for the Events extension (SEP-3415): stdio and Streamable HTTP.

Events exist only on protocol revision 2026-07-28 and later, so this client speaks only that
era: ``server/discover``, per-request ``_meta``, no sessions. Standard library only.
"""

from __future__ import annotations

import base64
import collections
import itertools
import json
import os
import queue
import shutil
import socket
import subprocess
import threading
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, List, Optional, Sequence

from . import __version__

PROTOCOL_VERSION = "2026-07-28"
EVENTS_EXTENSION = "io.modelcontextprotocol/events"
SUBSCRIPTION_ID = "io.modelcontextprotocol/subscriptionId"

# JSON-RPC error codes used by the 2026-07-28 core and SEP-3415.
INVALID_PARAMS = -32602
METHOD_NOT_FOUND = -32601
HEADER_MISMATCH = -32020
UNSUPPORTED_PROTOCOL_VERSION = -32022
NOT_FOUND = -32023
FORBIDDEN = -32024
RESOURCE_EXHAUSTED = -32025
UNSUPPORTED = -32026

CLIENT_INFO = {"name": "mcp-on-event", "version": __version__}
CLIENT_CAPABILITIES: Dict[str, Any] = {"extensions": {EVENTS_EXTENSION: {}}}

#: Methods whose ``params.name`` goes in the ``Mcp-Name`` header (SEP-3415 routing headers).
_NAMED = ("events/poll", "events/stream", "events/subscribe", "events/unsubscribe")


class McpError(Exception):
    """A JSON-RPC error returned by the server."""

    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(f"{message} (code {code})" + (f": {json.dumps(data)}" if data else ""))
        self.code = code
        self.message = message
        self.data = data

    @classmethod
    def from_error(cls, err: Any) -> "McpError":
        err = err if isinstance(err, dict) else {}
        try:
            code = int(err.get("code", 0))
        except (TypeError, ValueError):
            code = 0
        return cls(code, str(err.get("message", "error")), err.get("data"))


class TransportError(Exception):
    """The server could not be reached, died, or sent something that is not MCP."""


class StreamIdle(TransportError):
    """A push stream sent nothing for longer than its idle limit."""


class NotSupported(Exception):
    """The server does not speak 2026-07-28 or does not offer MCP Events."""


def _is_message(obj: Any) -> bool:
    return isinstance(obj, dict) and obj.get("jsonrpc") == "2.0"


def header_value(value: str) -> str:
    """Encode a header value, with the base64 sentinel when it is not plain ASCII."""
    plain = (
        all(0x20 <= ord(c) <= 0x7E or c == "\t" for c in value)
        and value == value.strip()
        and not (value.startswith("=?base64?") and value.endswith("?="))
    )
    if plain:
        return value
    return "=?base64?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="


def param_headers(schema: Any, arguments: Dict[str, Any]) -> Dict[str, str]:
    """``Mcp-Param-*`` headers for arguments whose schema property has ``x-mcp-header``."""
    out: Dict[str, str] = {}
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return out
    for key, prop in props.items():
        if not isinstance(prop, dict) or key not in arguments:
            continue
        header = prop.get("x-mcp-header")
        value = arguments[key]
        if not isinstance(header, str) or not header or value is None:
            continue
        if isinstance(value, bool):
            text = "true" if value else "false"
        elif isinstance(value, (int, float)):
            text = json.dumps(value)
        elif isinstance(value, str):
            text = value
        else:
            continue  # objects and arrays are not mirrored into headers
        out[f"Mcp-Param-{header}"] = header_value(text)
    return out


# --- stdio -------------------------------------------------------------------------------

class StdioTransport:
    """Runs the server as a child process and speaks newline-delimited JSON-RPC.

    Lines on stdout that are not JSON-RPC (banners, logs) are skipped.
    """

    def __init__(self, argv: Sequence[str], timeout: float = 30.0):
        if not argv:
            raise TransportError("empty server command")
        exe = shutil.which(argv[0]) or argv[0]
        self.timeout = timeout
        self.stderr_tail: collections.deque = collections.deque(maxlen=20)
        try:
            self.proc = subprocess.Popen(
                [exe, *argv[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=dict(os.environ),
            )
        except OSError as exc:
            raise TransportError(f"cannot start {argv[0]!r}: {exc}") from exc
        self._inbox: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        self._lock = threading.Lock()
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line.decode("utf-8-sig"))
            except (ValueError, UnicodeDecodeError):
                continue
            for item in msg if isinstance(msg, list) else [msg]:
                if _is_message(item):
                    self._inbox.put(item)
        self._inbox.put(None)

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        for raw in self.proc.stderr:
            self.stderr_tail.append(raw.decode("utf-8", "replace").rstrip())

    def _write(self, msg: Dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        data = (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")
        with self._lock:
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                raise TransportError(self._died("server closed its input")) from exc

    def _died(self, what: str) -> str:
        tail = "\n".join(list(self.stderr_tail)[-5:])
        code = self.proc.poll()
        msg = what + (f" (exit code {code})" if code is not None else "")
        return msg + (f"; last stderr lines:\n{tail}" if tail else "")

    def _next(self, wait: Optional[float], what: str) -> Dict[str, Any]:
        """The next message from the server; answers server-to-client requests itself."""
        waited = 0.0
        while True:
            step = 0.5 if wait is None else min(0.5, max(wait - waited, 0.01))
            try:
                item = self._inbox.get(timeout=step)
            except queue.Empty:
                waited += step
                if wait is not None and waited >= wait:
                    raise TransportError(f"no answer to {what} within {wait:g}s") from None
                continue
            if item is None:
                self._inbox.put(None)
                raise TransportError(self._died(f"server exited during {what}"))
            if "method" in item and "id" in item:
                if item["method"] == "ping":
                    self._write({"jsonrpc": "2.0", "id": item["id"], "result": {}})
                else:
                    self._write({"jsonrpc": "2.0", "id": item["id"], "error": {
                        "code": METHOD_NOT_FOUND, "message": "not supported by mcp-on-event"}})
                continue
            return item

    def request(self, msg: Dict[str, Any], headers: Optional[Dict[str, str]] = None,
                timeout: Optional[float] = None) -> Dict[str, Any]:
        self._write(msg)
        wait = self.timeout if timeout is None else timeout
        while True:
            item = self._next(wait, msg["method"])
            if "method" not in item and item.get("id") == msg.get("id"):
                return item

    def stream(self, msg: Dict[str, Any], headers: Optional[Dict[str, str]] = None,
               idle: Optional[float] = None) -> "Stream":
        self._write(msg)
        return _StdioStream(self, msg)

    def notify(self, msg: Dict[str, Any]) -> None:
        self._write(msg)

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


class Stream:
    """One open ``events/stream`` request: iterate it for the stream's messages.

    Yields ``notifications/events/*`` messages for this subscription and, last, the JSON-RPC
    response if the server sends one (an error, or the empty final frame).
    """

    request_id: Any = None

    def __iter__(self) -> Iterator[Dict[str, Any]]:  # pragma: no cover - interface
        raise NotImplementedError

    def set_idle(self, seconds: Optional[float]) -> None:
        """How long the stream may stay silent before it counts as dead."""

    def close(self) -> None:
        """Cancel the subscription."""


def _belongs(item: Dict[str, Any], request_id: Any) -> bool:
    if "method" in item:
        meta = (item.get("params") or {}).get("_meta") or {}
        return str(item.get("method", "")).startswith("notifications/events/") and (
            meta.get(SUBSCRIPTION_ID) == request_id or SUBSCRIPTION_ID not in meta)
    return item.get("id") == request_id


class _StdioStream(Stream):
    def __init__(self, transport: StdioTransport, msg: Dict[str, Any]):
        self.transport = transport
        self.request_id = msg["id"]
        self.idle: Optional[float] = None  # stdio: a dead server shows as end of file
        self.closed = False

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        while not self.closed:
            try:
                item = self.transport._next(self.idle, "events/stream")
            except TransportError as exc:
                if self.idle is not None and "no answer" in str(exc):
                    raise StreamIdle(f"the push stream sent nothing for {self.idle:g}s") from None
                raise
            if not _belongs(item, self.request_id):
                continue
            yield item
            if "method" not in item:
                return

    def set_idle(self, seconds: Optional[float]) -> None:
        self.idle = None  # heartbeats only move the cursor on stdio; EOF means dead

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.transport.notify({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                   "params": {"requestId": self.request_id,
                                              "reason": "mcp-on-event stopped"}})
        except TransportError:
            pass


# --- Streamable HTTP ---------------------------------------------------------------------

def _sse_messages(lines: Iterator[bytes]) -> Iterator[Dict[str, Any]]:
    data: List[str] = []
    for raw in lines:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":
            if data:
                try:
                    obj = json.loads("\n".join(data))
                except ValueError:
                    obj = None
                for item in obj if isinstance(obj, list) else [obj]:
                    if _is_message(item):
                        yield item
            data = []
        elif line.startswith("data:"):
            data.append(line[6:] if line[5:6] == " " else line[5:])
    if data:
        try:
            obj = json.loads("\n".join(data))
        except ValueError:
            return
        for item in obj if isinstance(obj, list) else [obj]:
            if _is_message(item):
                yield item


class HttpTransport:
    """Streamable HTTP on 2026-07-28: one POST per request, JSON or SSE answer, no sessions."""

    def __init__(self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 30.0):
        self.url = url
        self.headers = dict(headers or {})
        self.timeout = timeout

    def _open(self, msg: Dict[str, Any], extra: Optional[Dict[str, str]], timeout: float):
        hdrs = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": f"mcp-on-event/{__version__}",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
            "Mcp-Method": str(msg.get("method", "")),
        }
        params = msg.get("params") or {}
        if msg.get("method") in _NAMED and isinstance(params.get("name"), str):
            hdrs["Mcp-Name"] = header_value(params["name"])
        hdrs.update(extra or {})
        hdrs.update(self.headers)
        req = urllib.request.Request(self.url, data=json.dumps(msg).encode("utf-8"),
                                     headers=hdrs, method="POST")
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            return exc  # an HTTPError is also a response: status, headers, body
        except (urllib.error.URLError, OSError) as exc:
            raise TransportError(f"cannot reach {self.url}: {getattr(exc, 'reason', exc)}") from exc

    @staticmethod
    def _status(resp: Any) -> int:
        return int(getattr(resp, "status", None) or getattr(resp, "code", 0) or 0)

    def _fail(self, status: int, method: str) -> TransportError:
        if status in (401, 403):
            return TransportError(f"HTTP {status} from {self.url}: the server needs credentials "
                                  "(pass --header 'Authorization: Bearer ...')")
        return TransportError(f"HTTP {status} from {self.url} with no JSON-RPC answer to {method}")

    def request(self, msg: Dict[str, Any], headers: Optional[Dict[str, str]] = None,
                timeout: Optional[float] = None) -> Dict[str, Any]:
        resp = self._open(msg, headers, self.timeout if timeout is None else timeout)
        try:
            ctype = resp.headers.get("Content-Type", "") if resp.headers else ""
            try:
                body = resp.read()
            except (OSError, socket.timeout) as exc:
                raise TransportError(f"reading the answer to {msg['method']} failed: {exc}") from exc
        finally:
            resp.close()
        if "text/event-stream" in ctype:
            messages = list(_sse_messages(iter(body.splitlines(keepends=True))))
        else:
            try:
                obj = json.loads(body) if body.strip() else None
            except ValueError:
                obj = None
            messages = [m for m in (obj if isinstance(obj, list) else [obj]) if _is_message(m)]
        for m in messages:
            if m.get("id") == msg.get("id") and ("result" in m or "error" in m):
                return m
        raise self._fail(self._status(resp), msg["method"])

    def stream(self, msg: Dict[str, Any], headers: Optional[Dict[str, str]] = None,
               idle: Optional[float] = None) -> Stream:
        resp = self._open(msg, headers, idle if idle else self.timeout)
        return _HttpStream(self, resp, msg)

    def notify(self, msg: Dict[str, Any]) -> None:
        resp = self._open(msg, None, self.timeout)
        resp.close()

    def close(self) -> None:
        pass


class _HttpStream(Stream):
    def __init__(self, transport: HttpTransport, resp: Any, msg: Dict[str, Any]):
        self.transport = transport
        self.resp = resp
        self.request_id = msg["id"]
        self.method = msg["method"]
        self.closed = False
        self.idle: Optional[float] = None

    def _lines(self) -> Iterator[bytes]:
        while True:
            try:
                line = self.resp.readline()
            except (socket.timeout, TimeoutError):
                raise StreamIdle(f"the push stream sent nothing for {self.idle or 0:g}s") from None
            except (OSError, ValueError) as exc:
                if self.closed:
                    return
                raise TransportError(f"the push stream broke: {exc}") from exc
            if not line:
                return
            yield line

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        ctype = self.resp.headers.get("Content-Type", "") if self.resp.headers else ""
        if "text/event-stream" not in ctype:
            body = self.resp.read()
            self.resp.close()
            try:
                obj = json.loads(body) if body.strip() else None
            except ValueError:
                obj = None
            for m in obj if isinstance(obj, list) else [obj]:
                if _is_message(m) and m.get("id") == self.request_id:
                    yield m
                    return
            raise self.transport._fail(HttpTransport._status(self.resp), self.method)
        for item in _sse_messages(self._lines()):
            if not _belongs(item, self.request_id):
                continue
            yield item
            if "method" not in item:
                return
        if not self.closed:
            raise TransportError("the server closed the push stream")

    def set_idle(self, seconds: Optional[float]) -> None:
        self.idle = seconds
        # Best effort: reach the socket under the response to change its read timeout.
        try:
            sock = self.resp.fp.raw._sock  # type: ignore[attr-defined]
            sock.settimeout(seconds)
        except AttributeError:
            pass

    def close(self) -> None:
        self.closed = True
        try:
            self.resp.close()
        except OSError:
            pass


# --- client ------------------------------------------------------------------------------

class Client:
    """A connected 2026-07-28 MCP server. Use :func:`connect`."""

    def __init__(self, transport: Any, label: str):
        self.transport = transport
        self.label = label
        self.capabilities: Dict[str, Any] = {}
        self.server_info: Dict[str, Any] = {}
        self.event_types: Dict[str, Dict[str, Any]] = {}
        self._ids = itertools.count(1)

    def _message(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        p = dict(params or {})
        meta = dict(p.get("_meta") or {})
        meta.update({
            "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
            "io.modelcontextprotocol/clientInfo": CLIENT_INFO,
            "io.modelcontextprotocol/clientCapabilities": CLIENT_CAPABILITIES,
        })
        p["_meta"] = meta
        return {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": p}

    def _headers(self, params: Dict[str, Any]) -> Dict[str, str]:
        etype = self.event_types.get(str(params.get("name")))
        if not etype:
            return {}
        return param_headers(etype.get("inputSchema"), params.get("arguments") or {})

    def call(self, method: str, params: Optional[Dict[str, Any]] = None,
             timeout: Optional[float] = None) -> Dict[str, Any]:
        params = params or {}
        msg = self._message(method, params)
        resp = self.transport.request(msg, self._headers(params), timeout)
        if "error" in resp:
            raise McpError.from_error(resp["error"])
        result = resp.get("result")
        if not isinstance(result, dict):
            raise TransportError(f"{method} returned {type(result).__name__}, not an object")
        if result.get("resultType") == "input_required":
            raise TransportError(f"{method}: the server asked for user input, which mcp-on-event "
                                 "cannot provide")
        return result

    def discover(self, timeout: float = 10.0) -> None:
        try:
            result = self.call("server/discover", timeout=min(timeout, self.transport.timeout))
        except McpError as exc:
            if exc.code == UNSUPPORTED_PROTOCOL_VERSION:
                supported = (exc.data or {}).get("supported") if isinstance(exc.data, dict) else None
                raise NotSupported(
                    f"{self.label} does not support protocol {PROTOCOL_VERSION} "
                    f"(it supports {', '.join(map(str, supported or [])) or 'older versions'}); "
                    "MCP Events needs 2026-07-28 or later") from None
            raise NotSupported(f"{self.label} answered server/discover with an error ({exc}); "
                               "MCP Events needs a 2026-07-28 server") from None
        except TransportError as exc:
            if isinstance(self.transport, StdioTransport) and self.transport.proc.poll() is not None:
                raise
            raise NotSupported(f"{self.label} did not answer server/discover ({exc}); "
                               "MCP Events needs a 2026-07-28 server") from None
        self.capabilities = result.get("capabilities") or {}
        meta = result.get("_meta") or {}
        self.server_info = meta.get("io.modelcontextprotocol/serverInfo") or result.get("serverInfo") or {}

    @property
    def has_events(self) -> bool:
        ext = (self.capabilities.get("extensions") or {})
        return isinstance(ext, dict) and isinstance(ext.get(EVENTS_EXTENSION), dict)

    def list_events(self, max_pages: int = 100) -> List[Dict[str, Any]]:
        """Every event type, across pages. Also remembers them for routing headers."""
        out: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        seen = set()
        for _ in range(max_pages):
            result = self.call("events/list", {"cursor": cursor} if cursor else {})
            page = result.get("events")
            if not isinstance(page, list):
                raise TransportError("events/list result has no events array")
            out.extend(e for e in page if isinstance(e, dict) and isinstance(e.get("name"), str))
            cursor = result.get("nextCursor")
            if not cursor or cursor in seen:
                break
            seen.add(cursor)
        self.event_types = {e["name"]: e for e in out}
        return out

    def poll(self, name: str, arguments: Dict[str, Any], cursor: Optional[str],
             max_age_ms: Optional[int] = None, max_events: Optional[int] = None) -> Dict[str, Any]:
        params: Dict[str, Any] = {"name": name, "arguments": arguments, "cursor": cursor}
        if max_age_ms is not None and cursor is not None:
            params["maxAgeMs"] = max_age_ms
        if max_events is not None:
            params["maxEvents"] = max_events
        return self.call("events/poll", params)

    def open_stream(self, name: str, arguments: Dict[str, Any], cursor: Optional[str],
                    max_age_ms: Optional[int] = None, heartbeat_ms: Optional[int] = None,
                    idle: Optional[float] = None) -> Stream:
        params: Dict[str, Any] = {"name": name, "arguments": arguments, "cursor": cursor}
        if max_age_ms is not None and cursor is not None:
            params["maxAgeMs"] = max_age_ms
        if heartbeat_ms is not None:
            params["heartbeatMs"] = heartbeat_ms
        msg = self._message("events/stream", params)
        return self.transport.stream(msg, self._headers(params), idle)

    def close(self) -> None:
        self.transport.close()

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def connect(argv: Optional[Sequence[str]] = None, url: Optional[str] = None,
            headers: Optional[Dict[str, str]] = None, timeout: float = 30.0) -> Client:
    """Start (stdio) or reach (HTTP) a server and run ``server/discover``."""
    if url:
        client = Client(HttpTransport(url, headers, timeout), url)
    elif argv:
        client = Client(StdioTransport(argv, timeout), " ".join(argv))
    else:
        raise TransportError("no server: give --url URL or -- <server command>")
    try:
        client.discover()
    except BaseException:
        client.close()
        raise
    return client
