"""Start a stdio MCP server when the client first needs it, and stop it when it goes idle.

The client talks to :class:`Supervisor` as if it were the server. ``initialize``,
``server/discover``, the four list methods and ``ping`` are answered from the
:class:`~ondemand.cache.Cache` while the server is not running. Anything else (a tool call,
reading a resource, a prompt) starts the server, replays the client's ``initialize`` and
``notifications/initialized``, and then forwards the waiting messages in order.

When the server has had nothing to do for ``idle`` seconds it is stopped. If it exits on its
own, requests it never answered get an error and the next one starts it again. Each time it
starts, the cached lists are fetched again; if one changed, the client is told with the
matching ``list_changed`` notification. ``reload()`` (``--watch``, SIGHUP) restarts it in place.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, BinaryIO, Callable, Dict, List, Optional, Set, Tuple

from .cache import CHANGED, STATIC_METHODS, VERSION_META, Cache, key, with_list_changed

STOPPED, STARTING, RUNNING = "stopped", "starting", "running"
SERVER_ERROR = -32603  # JSON-RPC internal error


def _dump(msg: Any) -> bytes:
    return json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def _idkey(value: Any) -> str:
    return json.dumps(value)  # keeps 1 and "1" apart


class _Child:
    """One run of the server process."""

    def __init__(self, proc: subprocess.Popen, gen: int) -> None:
        self.proc = proc
        self.gen = gen
        self._lock = threading.Lock()

    def send(self, msg: Any) -> None:
        with self._lock:
            try:
                assert self.proc.stdin is not None
                self.proc.stdin.write(_dump(msg))
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass

    def shutdown(self, grace: float = 5.0) -> None:
        """Close stdin (how MCP asks a stdio server to exit), then terminate, then kill."""
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        for step in (None, self.proc.terminate, self.proc.kill):
            if step is not None:
                try:
                    step()
                except OSError:
                    pass
            try:
                self.proc.wait(timeout=grace)
                return
            except subprocess.TimeoutExpired:
                continue


def _signature(paths: List[str], limit: int = 5000) -> Tuple:
    """mtime and size of every file under ``paths`` (folders walked, junk folders skipped)."""
    skip = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".tox"}
    out = []
    for root in paths:
        if os.path.isdir(root):
            for folder, dirs, files in os.walk(root):
                dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
                for name in sorted(files):
                    path = os.path.join(folder, name)
                    try:
                        st = os.stat(path)
                    except OSError:
                        continue
                    out.append((path, st.st_mtime_ns, st.st_size))
                    if len(out) >= limit:
                        return tuple(out)
        else:
            try:
                st = os.stat(root)
                out.append((root, st.st_mtime_ns, st.st_size))
            except OSError:
                out.append((root, None, None))
    return tuple(out)


class Supervisor:
    def __init__(self, command: List[str], *, cache: Cache,
                 send_client: Callable[[dict], None],
                 idle: Optional[float] = 600.0, watch: Optional[List[str]] = None,
                 start_timeout: float = 60.0, tick: float = 0.2,
                 log: Optional[Callable[[str], None]] = None,
                 popen: Optional[Callable[..., subprocess.Popen]] = None) -> None:
        if not command:
            raise ValueError("no server command given")
        exe = shutil.which(command[0])  # finds npx.cmd and friends on Windows
        self.command = [exe or command[0]] + list(command[1:])
        self.cache = cache
        self.send_client = send_client
        self.idle = idle if idle and idle > 0 else None
        self.watch = list(watch or [])
        self.start_timeout = start_timeout
        self.tick = tick
        self.log = log or (lambda text: None)
        self.popen = popen or subprocess.Popen

        self.lock = threading.RLock()
        self.state = STOPPED
        self.child: Optional[_Child] = None
        self.gen = 0
        self.starts = 0
        self.queue: List[dict] = []
        # client request id -> (original id, cache key or None, method)
        self.inflight: Dict[str, Tuple[Any, Optional[str], str]] = {}
        self.server_requests: Set[str] = set()
        # proxy request id -> (kind, data)
        self.internal: Dict[str, Tuple[str, Any]] = {}
        self.next_internal = 0
        self.client_init: Optional[dict] = None
        self.version: Optional[str] = None
        self.meta: Optional[dict] = None  # 2026-07-28 clients: _meta of their last request
        self.log_level: Optional[dict] = None
        self.subscriptions: Set[str] = set()
        self.given: Set[str] = set()  # list methods the client has been answered for
        self.pending_init: Optional[Any] = None  # client's initialize id, answered by the server
        self.refreshing: Dict[str, Tuple[str, str, Optional[str]]] = {}
        self.refreshed: Dict[str, Tuple[Optional[str], Set[str]]] = {}
        self.changed: Set[str] = set()
        self.reload_wanted = False
        self.last = time.monotonic()
        self.closed = False
        self._watch_sig = _signature(self.watch) if self.watch else None
        self._watch_at = 0.0
        self._ticker: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ helpers

    def _reply(self, rid: Any, result: Any) -> None:
        self.send_client({"jsonrpc": "2.0", "id": rid, "result": result})

    def _error(self, rid: Any, message: str, code: int = SERVER_ERROR) -> None:
        self.send_client({"jsonrpc": "2.0", "id": rid,
                          "error": {"code": code, "message": message}})

    def _version_of(self, params: dict) -> Optional[str]:
        meta = params.get("_meta") if isinstance(params, dict) else None
        if isinstance(meta, dict) and isinstance(meta.get(VERSION_META), str):
            return meta[VERSION_META]
        return self.version

    def _new_internal(self, kind: str, data: Any = None) -> str:
        self.next_internal += 1
        rid = f"mcp-ondemand-{self.next_internal}"
        self.internal[_idkey(rid)] = (kind, data)
        return rid

    def _quiet(self) -> bool:
        return not (self.inflight or self.server_requests or self.internal or self.queue)

    # ------------------------------------------------------------------ client side

    def handle_client(self, msg: dict) -> None:
        with self.lock:
            self.last = time.monotonic()
            if "method" not in msg:  # the client's answer to a server request
                self.server_requests.discard(_idkey(msg.get("id")))
                if self.child is not None:
                    self.child.send(msg)
                return
            method = msg.get("method")
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            is_request = "id" in msg
            meta = params.get("_meta")
            if is_request and isinstance(meta, dict) and VERSION_META in meta:
                self.meta = {k: v for k, v in meta.items() if k != "progressToken"}

            if method == "initialize" and is_request:
                self.client_init = params
                self.version = params.get("protocolVersion")
                if self.state != RUNNING:
                    cached = self.cache.get(key("initialize", self.version))
                    if cached is not None:
                        self._reply(msg["id"], with_list_changed(cached))
                        return
                    self.pending_init = msg["id"]
                    if self.state == STOPPED:
                        self._start("initialize (nothing cached yet)")
                    return
            elif method == "notifications/initialized":
                return  # sent to the server by the proxy after each initialize it replays
            elif method == "ping" and is_request and self.state != RUNNING:
                self._reply(msg["id"], {})
                return
            elif method == "logging/setLevel":
                self.log_level = params
                if self.state != RUNNING and is_request:
                    self._reply(msg["id"], {})  # replayed when the server starts
                    return
            elif method in STATIC_METHODS and is_request and self.state != RUNNING:
                cached = self.cache.get(key(method, self._version_of(params),
                                            params.get("cursor")))
                if cached is not None:
                    if method == "server/discover":
                        cached = with_list_changed(cached)
                    self.given.add(method)
                    self._reply(msg["id"], cached)
                    return
            elif method == "resources/subscribe":
                self.subscriptions.add(str(params.get("uri")))
            elif method == "resources/unsubscribe":
                self.subscriptions.discard(str(params.get("uri")))
            elif method == "notifications/cancelled" and self.state != RUNNING:
                target = _idkey(params.get("requestId"))
                self.queue = [m for m in self.queue
                              if not ("id" in m and _idkey(m["id"]) == target)]
                return

            if not is_request and self.state == STOPPED:
                return  # e.g. roots/list_changed: a fresh server asks for roots itself
            if self.state == RUNNING:
                self._forward(msg)
                return
            self.queue.append(msg)
            if self.state == STOPPED:
                self._start(str(method))

    def _forward(self, msg: dict) -> None:
        assert self.child is not None
        if "id" in msg:
            method = str(msg.get("method"))
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            ck = None
            if method in STATIC_METHODS:
                version = (params.get("protocolVersion") if method == "initialize"
                           else self._version_of(params))
                ck = key(method, version, None if method == "initialize"
                         else params.get("cursor"))
            self.inflight[_idkey(msg["id"])] = (msg["id"], ck, method)
        self.child.send(msg)

    # ------------------------------------------------------------------ server lifecycle

    def _start(self, reason: str) -> None:
        self.gen += 1
        gen = self.gen
        try:
            proc = self.popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              bufsize=0)
        except OSError as exc:
            self.log(f"can't start {self.command[0]}: {exc}")
            self._fail_waiting(f"mcp-ondemand: can't start the MCP server: {exc}")
            return
        self.child = _Child(proc, gen)
        self.state = STARTING
        self.starts += 1
        self.log(f"started the server (pid {proc.pid}) for {reason}")
        threading.Thread(target=self._read_server, args=(self.child,), daemon=True).start()
        if self.client_init is not None:
            rid = self._new_internal("init")
            self.child.send({"jsonrpc": "2.0", "id": rid, "method": "initialize",
                             "params": self.client_init})
            timer = threading.Timer(self.start_timeout, self._start_timed_out, args=(gen,))
            timer.daemon = True
            timer.start()
        else:
            self._ready()

    def _start_timed_out(self, gen: int) -> None:
        with self.lock:
            if self.gen == gen and self.state == STARTING:
                self.log(f"the server did not answer initialize within {self.start_timeout:g}s")
                self._fail_waiting(f"mcp-ondemand: the MCP server did not answer initialize "
                                   f"within {self.start_timeout:g} seconds")
                self._stop("start timed out")

    def _fail_waiting(self, message: str) -> None:
        if self.pending_init is not None:
            self._error(self.pending_init, message)
            self.pending_init = None
        for m in self.queue:
            if "id" in m:
                self._error(m["id"], message)
        self.queue = []

    def _ready(self) -> None:
        assert self.child is not None
        self.state = RUNNING
        if self.log_level is not None and self.client_init is not None:
            self.child.send({"jsonrpc": "2.0", "id": self._new_internal("ignore"),
                             "method": "logging/setLevel", "params": self.log_level})
        waiting, self.queue = self.queue, []
        for m in waiting:
            self._forward(m)
        self._refresh()

    def _refresh(self) -> None:
        """Ask the new server for every list page the cache holds, to spot changes."""
        assert self.child is not None
        version = self.version if self.client_init is not None else (
            (self.meta or {}).get(VERSION_META))
        self.refreshed = {}
        self.changed = set()
        for k, method, cursor in list(self.cache.lists(version)):
            params: dict = {"cursor": cursor} if cursor else {}
            if self.client_init is None and self.meta:
                params["_meta"] = dict(self.meta)
            rid = self._new_internal("refresh", (k, method, version))
            self.refreshing[_idkey(rid)] = (k, method, version)
            self.child.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})

    def _refresh_done(self) -> None:
        for method, (version, keys) in self.refreshed.items():
            if method in self.changed:  # later pages may hang off an old cursor
                self.cache.drop(method, version, keep=tuple(keys))
        try:
            self.cache.save()
        except OSError as exc:
            self.log(f"can't write the cache {self.cache.path}: {exc}")
        notes = []
        for method in sorted(self.changed):
            note = CHANGED[method]
            if method in self.given and self.client_init is not None and note not in notes:
                notes.append(note)
        for note in notes:
            self.send_client({"jsonrpc": "2.0", "method": note})
        if self.changed:
            self.log("changed since last time: " + ", ".join(sorted(self.changed))
                     + ("; told the client" if notes else ""))

    def _read_server(self, child: _Child) -> None:
        assert child.proc.stdout is not None
        fd = child.proc.stdout.fileno()
        buf = b""
        while True:
            try:
                chunk = os.read(fd, 65536)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self._server_line(child, line)
        if buf.strip():
            self._server_line(child, buf)
        code = child.proc.wait()
        with self.lock:
            if child.gen != self.gen or self.child is not child:
                return  # stopped on purpose
            was = self.state
            self.child = None
            self.state = STOPPED
            self.internal.clear()
            self.refreshing.clear()
            self.server_requests.clear()
            code = 128 - code if code < 0 else code
            message = f"mcp-ondemand: the MCP server exited (code {code}) before it answered"
            for original, _ck, _method in self.inflight.values():
                self._error(original, message)
            self.inflight.clear()
            if was == STARTING:
                self._fail_waiting(message)
            self.log(f"the server exited by itself (code {code}); the next request starts it "
                     "again")

    def _server_line(self, child: _Child, line: bytes) -> None:
        if not line.strip():
            return
        try:
            msg = json.loads(line)
        except ValueError:
            self.log("ignored a line on the server's stdout that is not JSON-RPC: "
                     + line[:200].decode("utf-8", "replace"))
            return
        for item in (msg if isinstance(msg, list) else [msg]):
            if isinstance(item, dict):
                with self.lock:
                    if child.gen == self.gen:
                        self._from_server(item)

    def _from_server(self, msg: dict) -> None:
        self.last = time.monotonic()
        if "method" in msg:  # a request or notification for the client
            if "id" in msg:
                self.server_requests.add(_idkey(msg["id"]))
            self.send_client(msg)
            return
        rid = _idkey(msg.get("id"))
        if rid in self.internal:
            kind, _data = self.internal.pop(rid)
            if kind == "init":
                self._init_answered(msg)
            elif kind == "refresh":
                k, method, version = self.refreshing.pop(rid)
                keys = self.refreshed.setdefault(method, (version, set()))[1]
                if "result" in msg:
                    if self.cache.put(k, msg["result"]):
                        self.changed.add(method)
                    keys.add(k)
                else:
                    self.changed.add(method)
                if not self.refreshing:
                    self._refresh_done()
            return
        entry = self.inflight.pop(rid, None)
        if entry is not None:
            original, ck, method = entry
            if ck is not None and isinstance(msg.get("result"), dict):
                self.cache.put(ck, msg["result"])
                if method != "initialize":
                    self.given.add(method)
                try:
                    self.cache.save()
                except OSError as exc:
                    self.log(f"can't write the cache {self.cache.path}: {exc}")
                if method in ("initialize", "server/discover"):
                    msg = dict(msg, result=with_list_changed(msg["result"]))
        self.send_client(msg)

    def _init_answered(self, msg: dict) -> None:
        if "result" not in msg:
            err = msg.get("error") or {}
            self.log(f"the server refused initialize: {err.get('message')}")
            if self.pending_init is not None:
                self.send_client({"jsonrpc": "2.0", "id": self.pending_init,
                                  "error": err or {"code": SERVER_ERROR,
                                                   "message": "initialize failed"}})
                self.pending_init = None
            self._fail_waiting(f"mcp-ondemand: the MCP server refused initialize: "
                               f"{err.get('message')}")
            self._stop("initialize failed")
            return
        result = msg["result"]
        self.cache.put(key("initialize", self.version), result)
        try:
            self.cache.save()
        except OSError as exc:
            self.log(f"can't write the cache {self.cache.path}: {exc}")
        if self.pending_init is not None:
            self._reply(self.pending_init, with_list_changed(result))
            self.pending_init = None
        assert self.child is not None
        self.child.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._ready()

    def _stop(self, reason: str, wait: bool = False) -> None:
        child, self.child = self.child, None
        self.state = STOPPED
        self.gen += 1
        self.internal.clear()
        self.refreshing.clear()
        if child is None:
            return
        self.log(f"stopped the server ({reason})")
        if wait:
            child.shutdown()
        else:
            threading.Thread(target=child.shutdown, daemon=True).start()

    # ------------------------------------------------------------------ timers

    def reload(self) -> None:
        """Restart the server as soon as no request is waiting on it (``--watch``, SIGHUP)."""
        with self.lock:
            self.reload_wanted = True

    def _tick(self) -> None:
        now = time.monotonic()
        if self.watch and now - self._watch_at >= 1.0:
            self._watch_at = now
            sig = _signature(self.watch)
            if sig != self._watch_sig:
                self._watch_sig = sig
                self.log("a watched file changed")
                self.reload()
        with self.lock:
            if self.closed:
                return
            if self.reload_wanted and self.state != STARTING and self._quiet():
                self.reload_wanted = False
                if self.state == RUNNING:
                    self._stop("reload")
                if self.client_init is not None or self.meta is not None:
                    self._start("reload")
                return
            if (self.idle is not None and self.state == RUNNING and self._quiet()
                    and not self.subscriptions and now - self.last >= self.idle):
                self._stop(f"idle for {self.idle:g}s")

    def _tick_loop(self) -> None:
        while not self.closed:
            time.sleep(self.tick)
            try:
                self._tick()
            except Exception as exc:  # keep ticking
                self.log(f"{type(exc).__name__}: {exc}")

    def start_timers(self) -> None:
        self._ticker = threading.Thread(target=self._tick_loop, daemon=True)
        self._ticker.start()

    def close(self) -> None:
        """The client went away: stop the server and wait for it to exit."""
        with self.lock:
            self.closed = True
            child, self.child = self.child, None
            self.state = STOPPED
            self.gen += 1
        if child is not None:
            child.shutdown()


def serve(command: List[str], *, cache: Cache, stdin: Optional[BinaryIO] = None,
          stdout: Optional[BinaryIO] = None,
          ready: Optional[Callable[[Supervisor], None]] = None, **options: Any) -> Supervisor:
    """Run a :class:`Supervisor` between ``stdin``/``stdout`` and the server until EOF.

    ``options`` are :class:`Supervisor` arguments (``idle``, ``watch``, ``start_timeout``,
    ``log``). ``ready`` gets the supervisor before the first message is read.
    """
    out = stdout or sys.stdout.buffer
    lock = threading.Lock()

    def send_client(msg: dict) -> None:
        with lock:
            try:
                out.write(_dump(msg))
                out.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass

    sup = Supervisor(command, cache=cache, send_client=send_client, **options)
    sup.start_timers()
    if ready is not None:
        ready(sup)
    source = stdin or sys.stdin.buffer
    try:
        fd = source.fileno()
        read: Callable[[int], bytes] = lambda n: os.read(fd, n)  # noqa: E731
    except (AttributeError, OSError, ValueError):
        read = getattr(source, "read1", source.read)
    buf = b""
    try:
        while True:
            try:
                chunk = read(65536)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                _client_line(sup, line)
        _client_line(sup, buf)
    finally:
        sup.close()
    return sup


def _client_line(sup: Supervisor, line: bytes) -> None:
    if not line.strip():
        return
    try:
        msg = json.loads(line)
    except ValueError:
        sup.log("ignored a line from the client that is not JSON-RPC")
        return
    for item in (msg if isinstance(msg, list) else [msg]):
        if isinstance(item, dict):
            sup.handle_client(item)
