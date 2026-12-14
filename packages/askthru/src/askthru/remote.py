"""``askthru http``: the same bridge for a remote (Streamable HTTP) MCP server.

:class:`AskThru` is an ASGI app that forwards everything to the upstream server, except that
each JSON-RPC message POSTed to the MCP endpoint goes through a :class:`~askthru.bridge.Bridge`
on its way up, and each message the server sends back goes through it on its way down. The
bridge is the same one ``askthru proxy`` uses; this module only decides which HTTP request
each message belongs to:

* A reply (a message with an ``id`` and no ``method``) goes to the client request that is
  waiting for that id. That is how a tool call is answered early with the server's question
  while the server keeps waiting on the proxy's own connection, and how the tool's result
  later becomes the answer to the client's ``askthru_answer`` call.
* Notifications and server requests that arrive on a call's stream go to the client request
  waiting for that call: the original ``tools/call``, or the ``askthru_answer`` call once a
  question was answered.
* Messages the bridge sends to the server itself (the user's answer to ``elicitation/create``,
  a 2026-07-28 retry with ``inputResponses``, ``cancel`` for an expired question) are POSTed
  upstream with the headers of the client request that caused them, so authorization and
  ``Mcp-Session-Id`` go along.

Each MCP session (``Mcp-Session-Id``) gets its own bridge; requests without a session
(2026-07-28) share one. GET streams, DELETE and other paths are forwarded untouched.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from .bridge import ID_PREFIX, Bridge, _key
from .forward import (HOP_BY_HOP, Forward, Message, Receive, Scope, Send, bad_gateway,
                      split_url, upstream_headers)

JSON = "application/json"
SSE = "text/event-stream"
SESSION = b"mcp-session-id"
Headers = List[Tuple[bytes, bytes]]


class _Session:
    """One bridge and the client requests waiting for an answer through it."""

    def __init__(self, bridge: Bridge) -> None:
        self.bridge = bridge
        self.waiters: Dict[str, "asyncio.Queue[tuple]"] = {}
        self.headers: Headers = []  # of the latest client request, for the bridge's timers
        self.url = ""


class AskThru:
    """ASGI app: :class:`Forward` to ``url``, with a :class:`Bridge` on the MCP endpoint.

    ``options`` are :class:`Bridge` arguments (``always``, ``expire``, ``keep``,
    ``answer_tool``, ``quiet``, ``log``). ``client`` is an ``httpx.AsyncClient`` to use for
    the upstream server (tests pass one).
    """

    def __init__(self, url: str, *, client: Any = None, **options: Any) -> None:
        origin, self.path = split_url(url)
        self.forward = Forward(origin, client=client)
        self.options = options
        Bridge(**options)  # check the options now, not at the first request
        self.sessions: Dict[bytes, _Session] = {}
        self.stateless: Optional[_Session] = None
        self._tasks: set = set()  # strong references, so background reads aren't collected
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("method") == "DELETE":
            self.sessions.pop(_header(scope, SESSION) or b"", None)
        if (scope["type"] != "http" or scope.get("method") != "POST"
                or scope["path"].rstrip("/") != self.path.rstrip("/")):
            await self.forward(scope, receive, send)
            return
        self._loop = asyncio.get_running_loop()
        body, gone = await _read_body(receive)
        if gone:
            return
        try:
            msg = json.loads(body)
        except ValueError:
            msg = None
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            await self.forward(scope, _replay(body, receive), send)  # batches, junk: untouched
            return
        headers = upstream_headers(scope)
        session = self._session(scope, msg)
        session.headers, session.url = headers, self.forward.url(scope)
        if "id" in msg and "method" in msg:
            await self._request(session, scope, receive, send, msg, headers)
        else:
            await self._message(session, scope, receive, send, msg, headers)

    # -- sessions -------------------------------------------------------------------------

    def _new_session(self) -> _Session:
        session = _Session(Bridge(**self.options))
        session.bridge.send_server = lambda msg: self._from_thread(session, msg)
        return session

    def _session(self, scope: Scope, msg: dict) -> _Session:
        sid = _header(scope, SESSION)
        if sid is not None:
            session = self.sessions.get(sid)
            if session is None:  # a session that began before askthru started: pass through
                session = self.sessions[sid] = self._new_session()
            return session
        if msg.get("method") == "initialize":
            return self._new_session()  # filed under its id once the server names it
        if self.stateless is None:
            self.stateless = self._new_session()
        return self.stateless

    def _from_thread(self, session: _Session, msg: dict) -> None:
        """``Bridge.send_server``: called from a timer thread when a question expires."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._later, session, msg)

    def _later(self, session: _Session, msg: dict) -> None:
        self._spawn(self._pump(session, msg, session.url, session.headers))

    def _spawn(self, coro: Any) -> "asyncio.Future[None]":
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # -- client -> server -----------------------------------------------------------------

    async def _request(self, session: _Session, scope: Scope, receive: Receive, send: Send,
                       msg: dict, headers: Headers) -> None:
        """A client request: wait for the reply with its id, wherever it comes from."""
        key = _key(msg["id"])
        queue: "asyncio.Queue[tuple]" = asyncio.Queue()
        session.waiters[key] = queue
        gone = asyncio.ensure_future(_wait_disconnect(receive))
        try:
            out, replies = session.bridge.to_server(msg)
            for reply in replies:
                self._deliver(session, reply, None)
            if out is not None:
                register = msg.get("method") == "initialize"
                self._spawn(self._pump(session, out, session.url, headers, owner=key,
                                       register=register))
            await self._respond(send, queue, gone, msg["id"])
        finally:
            gone.cancel()
            if session.waiters.get(key) is queue:
                del session.waiters[key]

    async def _message(self, session: _Session, scope: Scope, receive: Receive, send: Send,
                       msg: dict, headers: Headers) -> None:
        """A notification or a reply to a server request: pass on what the bridge keeps."""
        out, replies = session.bridge.to_server(msg)
        for reply in replies:
            self._deliver(session, reply, None)
        if out is None:
            await _respond(send, 202, [], b"")
            return
        await self.forward(scope, _replay(json.dumps(out).encode(), receive), send)

    async def _respond(self, send: Send, queue: "asyncio.Queue[tuple]",
                       gone: "asyncio.Future[None]", client_id: Any) -> None:
        head: Headers = []
        streaming = False
        while True:
            item = await _next(queue, gone)
            kind = item[0]
            if kind == "gone":
                return
            if kind == "head":
                head = item[1]
                continue
            if kind == "raw":  # not JSON-RPC (401, 404 session gone, ...): pass it on as is
                if not streaming:
                    await _respond(send, item[1], item[2], item[3])
                else:
                    await _chunk(send, b"", more=False)
                return
            if kind == "failed":
                if streaming:
                    await _chunk(send, _event(_error(client_id, item[1])), more=False)
                else:
                    await bad_gateway(send, item[1])
                return
            message = item[1]
            final = "method" not in message and _key(message.get("id")) == _key(client_id)
            if final and not streaming:
                await _respond_json(send, message, head)
                return
            if not streaming:
                out = [(k, v) for k, v in head if k not in (b"content-type", b"content-length")]
                out.append((b"content-type", SSE.encode()))
                await send({"type": "http.response.start", "status": 200, "headers": out})
                streaming = True
            await _chunk(send, _event(message), more=not final)
            if final:
                return

    # -- server -> client -----------------------------------------------------------------

    async def _pump(self, session: _Session, msg: dict, url: str, headers: Headers,
                    owner: Optional[str] = None, register: bool = False) -> None:
        """POST ``msg`` upstream and pass each message of the answer through the bridge."""
        bridge = session.bridge
        try:
            async with _post(self.forward._client(), url, headers, msg) as response:
                ctype = _ctype(response)
                if register:
                    sid = response.headers.get("mcp-session-id")
                    if sid:
                        self.sessions[sid.encode("latin-1")] = session
                if response.status_code != 200 or ctype not in (JSON, SSE):
                    data = await response.aread()
                    if owner is not None and response.status_code >= 300:
                        self._to(session, owner, ("raw", response.status_code,
                                                  _out_headers(response, len(data)), data))
                    elif response.status_code >= 300:
                        bridge._say(f"the server refused a message: HTTP "
                                    f"{response.status_code}")
                    else:
                        self._ended(session, msg, owner, "the server answered without a result")
                    return
                if owner is not None:
                    self._to(session, owner, ("head", _out_headers(response)))
                async for message in _messages(response, ctype):
                    if not isinstance(message, dict):
                        continue
                    out, replies = bridge.to_client(message)
                    for reply in replies:
                        self._spawn(self._pump(session, reply, url, headers))
                    if out is not None:
                        self._deliver(session, out, self._stream_owner(session, msg, owner))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # connection refused, reset, bad JSON, ...
            self._ended(session, msg, owner, f"upstream unavailable: {type(exc).__name__}")
            return
        self._ended(session, msg, owner, "the server ended the reply without a result")

    def _ended(self, session: _Session, msg: dict, owner: Optional[str], text: str) -> None:
        """The answer to ``msg`` is over: fail whoever still waits for its reply."""
        if "method" not in msg or "id" not in msg:
            return
        pid = msg["id"]
        if isinstance(pid, str) and pid.startswith(ID_PREFIX):
            with session.bridge._lock:
                call = session.bridge.calls.get(pid)
                if call is None:
                    return
                del session.bridge.calls[pid]
                waiter = call.waiter
                call.waiter = None
            if waiter is not None:
                self._to(session, _key(waiter), ("failed", text))
        elif owner is not None:
            self._to(session, owner, ("failed", text))

    @staticmethod
    def _stream_owner(session: _Session, msg: dict, owner: Optional[str]) -> Optional[str]:
        """The client request that gets notifications from the stream of ``msg``."""
        pid = msg.get("id")
        if isinstance(pid, str) and pid.startswith(ID_PREFIX) and "method" in msg:
            call = session.bridge.calls.get(pid)
            if call is not None and call.waiter is not None:
                return _key(call.waiter)
        return owner

    def _deliver(self, session: _Session, message: dict, owner: Optional[str]) -> None:
        if "method" not in message and "id" in message:  # a reply: to whoever waits for it
            self._to(session, _key(message["id"]), ("msg", message))
        elif owner is not None:
            self._to(session, owner, ("msg", message))

    @staticmethod
    def _to(session: _Session, key: str, item: tuple) -> None:
        queue = session.waiters.get(key)
        if queue is not None:
            queue.put_nowait(item)


def app(url: str, **options: Any) -> AskThru:
    """``askthru.remote.app(url, always=True)``: the ASGI app ``askthru http`` serves."""
    return AskThru(url, **options)


# -- helpers ------------------------------------------------------------------------------

class _post:
    """``async with _post(client, url, headers, msg) as response``: a streamed POST."""

    def __init__(self, client: Any, url: str, headers: Headers, msg: dict) -> None:
        data = json.dumps(msg).encode()
        headers = _routing(headers, msg)
        headers = [(k, v) for k, v in headers if k != b"content-type"]
        headers.append((b"content-type", JSON.encode()))
        self.client = client
        self.request = client.build_request("POST", url, headers=headers, content=data)
        self.response: Any = None

    async def __aenter__(self) -> Any:
        self.response = await self.client.send(self.request, stream=True,
                                               follow_redirects=True)
        return self.response

    async def __aexit__(self, *exc: Any) -> None:
        await self.response.aclose()


# 2026-07-28 servers check that these headers match the body; the bridge sends messages with
# a different method or tool name than the client request whose headers they borrow.
NAME_PARAM = {"tools/call": "name", "prompts/get": "name", "resources/read": "uri"}


def _routing(headers: Headers, msg: dict) -> Headers:
    """``headers`` with ``Mcp-Method`` and ``Mcp-Name`` set for ``msg``, if the client used them."""
    if not any(k == b"mcp-method" for k, _ in headers):
        return headers
    out = [(k, v) for k, v in headers if k not in (b"mcp-method", b"mcp-name")]
    method = msg.get("method")
    if isinstance(method, str):
        out.append((b"mcp-method", method.encode()))
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        name = params.get(NAME_PARAM.get(method, ""))
        if isinstance(name, str):
            out.append((b"mcp-name", name.encode()))
    return out


def _header(scope: Scope, name: bytes) -> Optional[bytes]:
    for k, v in scope.get("headers", []):
        if bytes(k).lower() == name:
            return bytes(v)
    return None


def _ctype(response: Any) -> str:
    return response.headers.get("content-type", "").split(";")[0].strip().lower()


def _out_headers(response: Any, length: Optional[int] = None) -> Headers:
    out = [(k.lower(), v) for k, v in response.headers.raw if k.lower() not in HOP_BY_HOP]
    if length is not None:
        out.append((b"content-length", str(length).encode()))
    return out


async def _messages(response: Any, ctype: str) -> AsyncIterator[Any]:
    """Each JSON-RPC message of an answer, whether a JSON body or an SSE stream."""
    if ctype == JSON:
        msg = json.loads(await response.aread())
        for one in (msg if isinstance(msg, list) else [msg]):
            yield one
        return
    buffer = b""
    async for chunk in response.aiter_raw():
        buffer += chunk.replace(b"\r\n", b"\n")
        while b"\n\n" in buffer:
            raw, buffer = buffer.split(b"\n\n", 1)
            data = b"\n".join(line[5:].lstrip(b" ") for line in raw.split(b"\n")
                              if line.startswith(b"data:"))
            if data.strip():  # comments, pings and priming events carry no message
                yield json.loads(data)


def _event(msg: Any) -> bytes:
    return b"event: message\ndata: " + json.dumps(msg).encode() + b"\n\n"


def _error(client_id: Any, text: str) -> dict:
    return {"jsonrpc": "2.0", "id": client_id, "error": {"code": -32000, "message": text}}


async def _next(queue: "asyncio.Queue[tuple]", gone: "asyncio.Future[None]") -> tuple:
    if not queue.empty():
        return queue.get_nowait()
    getter = asyncio.ensure_future(queue.get())
    done, _ = await asyncio.wait({getter, gone}, return_when=asyncio.FIRST_COMPLETED)
    if getter in done:
        return getter.result()
    getter.cancel()
    return ("gone",)


async def _read_body(receive: Receive) -> Tuple[bytes, bool]:
    chunks = []
    while True:
        msg = await receive()
        if msg["type"] == "http.disconnect":
            return b"", True
        chunks.append(msg.get("body", b""))
        if not msg.get("more_body", False):
            return b"".join(chunks), False


def _replay(body: bytes, receive: Receive) -> Receive:
    sent = False

    async def again() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return again


async def _wait_disconnect(receive: Receive) -> None:
    while True:
        msg = await receive()
        if msg.get("type") == "http.disconnect":
            return


async def _chunk(send: Send, data: bytes, more: bool = True) -> None:
    await send({"type": "http.response.body", "body": data, "more_body": more})


async def _respond(send: Send, status: int, headers: Headers, data: bytes) -> None:
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": data, "more_body": False})


async def _respond_json(send: Send, msg: Any, headers: Optional[Headers] = None) -> None:
    data = json.dumps(msg).encode()
    out = [(k, v) for k, v in (headers or [])
           if k not in (b"content-type", b"content-length")]
    out += [(b"content-type", JSON.encode()), (b"content-length", str(len(data)).encode())]
    await _respond(send, 200, out, data)

