"""``longcall http``: the same deadlines for a remote (Streamable HTTP) MCP server.

:class:`Longcall` is an ASGI app that forwards everything to the upstream server, except that

* a ``tools/call`` POST gets a deadline. If the server answers first, the client gets that
  answer (and any notifications sent before it) as the server sent them. If the deadline comes
  first, the client gets the "still running" answer with a job id (background mode) and the
  proxy keeps reading the server's reply in the background, or an error result that names the
  timeout (error mode) and the server gets ``notifications/cancelled``;
* a ``longcall_result`` call is answered by the proxy itself, from the jobs it holds;
* a ``tools/list`` reply gets ``longcall_result`` added to it.

The proxy's own connection to the server has no read timeout, so a slow call never breaks the
client's session: the client only ever waits ``timeout`` seconds.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from .forward import (Forward, Message, Receive, Scope, Send, bad_gateway, split_url,
                      upstream_headers)
from .keeper import Keeper, _Call, _cancel, _fmt, _stateless

JSON = "application/json"
SSE = "text/event-stream"


class Longcall:
    """ASGI app: :class:`Forward` to ``url``, with :class:`Keeper`'s deadlines on tool calls.

    ``keeper`` holds the options (``Keeper(timeout=..., tools=..., mode=...)``); its
    ``send_client``/``send_server`` callbacks are not used here. ``client`` is an
    ``httpx.AsyncClient`` to use for the upstream server (tests pass one).
    """

    def __init__(self, url: str, keeper: Optional[Keeper] = None, *, client: Any = None) -> None:
        origin, self.path = split_url(url)
        self.forward = Forward(origin, client=client)
        self.keeper = keeper or Keeper()
        self._done: Dict[str, asyncio.Event] = {}  # job id -> set when its result is in
        self._next = 0
        self._tasks: set = set()  # strong references, so background reads aren't collected

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (scope["type"] != "http" or scope.get("method") != "POST"
                or scope["path"].rstrip("/") != self.path.rstrip("/")):
            await self.forward(scope, receive, send)
            return
        body, gone = await _read_body(receive)
        if gone:
            return
        try:
            msg = json.loads(body)
        except ValueError:
            msg = None
        method = msg.get("method") if isinstance(msg, dict) and "id" in msg else None
        params = msg.get("params") if isinstance(msg, dict) else None
        if method == "tools/call" and isinstance(params, dict) and isinstance(
                params.get("name"), str):
            await self._call(scope, receive, send, msg, params)
        elif method == "tools/list":
            await self._list(scope, receive, send, msg)
        else:
            await self.forward(scope, _replay(body, receive), send)

    def _spawn(self, coro: Any) -> "asyncio.Future[None]":
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # -- tools/call -----------------------------------------------------------------------

    async def _call(self, scope: Scope, receive: Receive, send: Send, msg: dict,
                    params: dict) -> None:
        keeper, name = self.keeper, params["name"]
        stateless = _stateless(params)
        if name == keeper.result_tool and keeper.mode == "background" and not keeper.clash:
            await self._result(send, msg["id"], params.get("arguments"), stateless)
            return
        timeout = keeper.timeout_for(name)
        if timeout is None:
            await self.forward(scope, _replay(json.dumps(msg).encode(), receive), send)
            return
        meta = params.get("_meta")
        token = meta.get("progressToken") if isinstance(meta, dict) else None
        self._next += 1
        call = _Call(f"http-{self._next}", msg["id"], name, timeout, token, stateless)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        queue: "asyncio.Queue[tuple]" = asyncio.Queue()
        headers = upstream_headers(scope)
        url = self.forward.url(scope)
        task = self._spawn(self._upstream(call, url, headers, msg, queue))
        gone = asyncio.ensure_future(_wait_disconnect(receive))
        streaming = False
        try:
            while True:
                item = await _next(queue, gone, deadline - loop.time())
                kind = item[0]
                if kind == "gone":  # the client hung up while it waited: so does the proxy
                    call.state = "dropped"
                    task.cancel()
                    return
                if kind == "deadline":
                    break
                if kind == "raw":  # not a JSON-RPC reply (401, 404 session gone, ...): pass it on
                    _, status, out, data = item
                    await _respond(send, status, out, data)
                    return
                if kind == "head":
                    _, out, ctype = item
                    if ctype == SSE:
                        await send({"type": "http.response.start", "status": 200,
                                    "headers": out})
                        streaming = True
                    continue
                if kind == "event":  # a notification or request before the reply
                    if streaming:
                        await _chunk(send, item[2])
                    continue
                if kind == "done":
                    _, reply, raw = item
                    call.state = "done"
                    if streaming:
                        await _chunk(send, raw, more=False)
                    else:
                        await _respond_json(send, reply)
                    return
                if kind == "failed":
                    call.state = "dropped"
                    if streaming:
                        await _chunk(send, b"", more=False)
                    else:
                        await bad_gateway(send, item[1])
                    return
            reply = self._deadline(call, task, url, headers)
            if streaming:
                await _chunk(send, _event(reply), more=False)
            else:
                await _respond_json(send, reply)
        finally:
            gone.cancel()

    def _deadline(self, call: _Call, task: "asyncio.Future[None]", url: str,
                  headers: List[Tuple[bytes, bytes]]) -> dict:
        keeper = self.keeper
        if keeper.mode == "error":
            call.state = "dropped"
            task.cancel()
            keeper._say(f"{call.name} timed out after {_fmt(call.timeout)}; cancelled it")
            note = _cancel(call.pid, f"timed out after {_fmt(call.timeout)}")
            note["params"]["requestId"] = call.client_id
            self._spawn(self._notify(url, headers, note))
            return keeper._answer(call.client_id, call.stateless, keeper.timeout_result(call))
        with keeper._lock:
            call.state = "background"
            call.job = keeper._new_job(call)
            keeper.backgrounded += 1
        for job in list(self._done):  # events of jobs the keeper has forgotten
            if job not in keeper.jobs:
                del self._done[job]
        self._done[call.job] = asyncio.Event()
        keeper._say(f"{call.name} still running after {_fmt(call.timeout)}; "
                    f"answered with job {call.job}")
        if keeper.cancel_after is not None:
            left = max(keeper.cancel_after - (time.monotonic() - call.started), 0.0)
            asyncio.get_running_loop().call_later(left, self._give_up, call, task, url, headers)
        return keeper._answer(call.client_id, call.stateless, keeper.running_result(call))

    def _give_up(self, call: _Call, task: "asyncio.Future[None]", url: str,
                 headers: List[Tuple[bytes, bytes]]) -> None:
        if call.state != "background":
            return
        task.cancel()
        self._finish(call, self.keeper.cancelled_outcome(call))
        self.keeper._say(f"{call.name} (job {call.job}) cancelled after "
                         f"{_fmt(self.keeper.cancel_after or 0)}")
        note = _cancel(call.pid, f"no result after {_fmt(self.keeper.cancel_after or 0)}")
        note["params"]["requestId"] = call.client_id
        self._spawn(self._notify(url, headers, note))

    def _finish(self, call: _Call, outcome: dict) -> None:
        call.state = "done"
        call.outcome = outcome
        event = self._done.get(call.job or "")
        if event is not None:
            event.set()

    async def _upstream(self, call: _Call, url: str, headers: List[Tuple[bytes, bytes]],
                        msg: dict, queue: "asyncio.Queue[tuple]") -> None:
        """Send the call upstream and read the reply, for the client or for the job."""
        reply = None
        try:
            async with _post(self.forward._client(), url, headers, msg) as response:
                ctype = _ctype(response)
                if response.status_code != 200 or ctype not in (JSON, SSE):
                    data = await response.aread()
                    queue.put_nowait(("raw", response.status_code,
                                      _out_headers(response, len(data)), data))
                    if call.state == "background":
                        self._finish(call, _error(call, f"HTTP {response.status_code}"))
                    return
                queue.put_nowait(("head", _out_headers(response), ctype))
                async for message, raw in _messages(response, ctype):
                    if isinstance(message, dict) and "method" not in message and \
                            message.get("id") == call.client_id:
                        reply = (message, raw)
                        break
                    if call.state == "waiting":
                        queue.put_nowait(("event", message, raw))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # connection refused, reset, bad JSON, ...
            if call.state == "background":
                self._finish(call, _error(call, f"upstream failed: {type(exc).__name__}"))
            else:
                queue.put_nowait(("failed", f"upstream unavailable: {type(exc).__name__}"))
            return
        if reply is None:
            if call.state == "background":
                self._finish(call, _error(call, "the server ended the reply without a result"))
            else:
                queue.put_nowait(("failed", "the server ended the reply without a result"))
            return
        if call.state == "background":
            self._finish(call, reply[0])
            took = time.monotonic() - call.started
            self.keeper._say(f"{call.name} finished after {_fmt(round(took, 1))} "
                             f"(job {call.job})")
        else:
            queue.put_nowait(("done", reply[0], reply[1]))

    async def _notify(self, url: str, headers: List[Tuple[bytes, bytes]], note: dict) -> None:
        try:
            async with _post(self.forward._client(), url, headers, note) as response:
                await response.aread()
        except Exception:
            pass  # best effort: the server may already be gone

    # -- longcall_result ------------------------------------------------------------------

    async def _result(self, send: Send, client_id: Any, arguments: Any, stateless: bool) -> None:
        keeper = self.keeper
        job, wait = keeper.result_args(arguments)
        call = keeper.jobs.get(job) if isinstance(job, str) else None
        if call is None:
            await _respond_json(send, keeper._answer(client_id, stateless,
                                                     keeper.no_job_result(job)))
            return
        event = self._done.get(job)
        if call.state != "done" and wait > 0 and event is not None:
            try:
                await asyncio.wait_for(event.wait(), wait)
            except asyncio.TimeoutError:
                pass
        await _respond_json(send, keeper._job_answer(call, client_id, stateless))

    # -- tools/list -----------------------------------------------------------------------

    async def _list(self, scope: Scope, receive: Receive, send: Send, msg: dict) -> None:
        url, headers = self.forward.url(scope), upstream_headers(scope)
        try:
            async with _post(self.forward._client(), url, headers, msg) as response:
                ctype = _ctype(response)
                if response.status_code != 200 or ctype not in (JSON, SSE):
                    data = await response.aread()
                    await _respond(send, response.status_code,
                                   _out_headers(response, len(data)), data)
                    return
                if ctype == JSON:
                    data = await response.aread()
                    reply = json.loads(data)
                    if isinstance(reply, dict) and reply.get("id") == msg["id"]:
                        reply = self.keeper._tool_list(reply)
                    await _respond_json(send, reply, _out_headers(response))
                    return
                await send({"type": "http.response.start", "status": 200,
                            "headers": _out_headers(response)})
                async for message, raw in _messages(response, SSE):
                    if isinstance(message, dict) and "method" not in message and \
                            message.get("id") == msg["id"]:
                        await _chunk(send, _event(self.keeper._tool_list(message)), more=False)
                        return
                    await _chunk(send, raw)
                await _chunk(send, b"", more=False)
        except Exception as exc:
            await bad_gateway(send, f"upstream unavailable: {type(exc).__name__}")


# -- helpers ------------------------------------------------------------------------------

class _post:
    """``async with _post(client, url, headers, msg) as response``: a streamed POST."""

    def __init__(self, client: Any, url: str, headers: List[Tuple[bytes, bytes]],
                 msg: dict) -> None:
        data = json.dumps(msg).encode()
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


def _ctype(response: Any) -> str:
    return response.headers.get("content-type", "").split(";")[0].strip().lower()


def _out_headers(response: Any, length: Optional[int] = None) -> List[Tuple[bytes, bytes]]:
    from .forward import HOP_BY_HOP

    out = [(k.lower(), v) for k, v in response.headers.raw if k.lower() not in HOP_BY_HOP]
    if length is not None:
        out.append((b"content-length", str(length).encode()))
    return out


async def _messages(response: Any, ctype: str) -> AsyncIterator[Tuple[Any, bytes]]:
    """Each JSON-RPC message of a reply, with the bytes of its SSE event (or the body)."""
    if ctype == JSON:
        data = await response.aread()
        msg = json.loads(data)
        for one in (msg if isinstance(msg, list) else [msg]):
            yield one, _event(one)
        return
    buffer = b""
    async for chunk in response.aiter_raw():
        buffer += chunk.replace(b"\r\n", b"\n")
        while b"\n\n" in buffer:
            raw, buffer = buffer.split(b"\n\n", 1)
            lines = [line[5:].lstrip(b" ") if line.startswith(b"data:") else None
                     for line in raw.split(b"\n")]
            data = b"\n".join(line for line in lines if line is not None)
            if not data.strip():
                yield None, raw + b"\n\n"  # comments, pings, priming events: passed on
                continue
            yield json.loads(data), raw + b"\n\n"


def _event(msg: Any) -> bytes:
    return b"event: message\ndata: " + json.dumps(msg).encode() + b"\n\n"


def _error(call: _Call, text: str) -> dict:
    return {"jsonrpc": "2.0", "id": call.client_id,
            "error": {"code": -32000, "message": text}}


async def _next(queue: "asyncio.Queue[tuple]", gone: "asyncio.Future[None]",
                left: float) -> tuple:
    if not queue.empty():
        return queue.get_nowait()
    getter = asyncio.ensure_future(queue.get())
    done, _ = await asyncio.wait({getter, gone}, timeout=max(left, 0.0),
                                 return_when=asyncio.FIRST_COMPLETED)
    if getter in done:
        return getter.result()
    getter.cancel()
    if gone in done:
        return ("gone",)
    return ("deadline",)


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


async def _respond(send: Send, status: int, headers: List[Tuple[bytes, bytes]],
                   data: bytes) -> None:
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": data, "more_body": False})


async def _respond_json(send: Send, msg: Any,
                        headers: Optional[List[Tuple[bytes, bytes]]] = None) -> None:
    data = json.dumps(msg).encode()
    out = [(k, v) for k, v in (headers or [])
           if k not in (b"content-type", b"content-length")]
    out += [(b"content-type", JSON.encode()), (b"content-length", str(len(data)).encode())]
    await _respond(send, 200, out, data)
