"""The message hooks of ``longcall proxy``: answer slow tool calls before the client gives up.

Every ``tools/call`` the client sends gets a deadline (``timeout``, or a per-tool value). The
call goes on to the server under an id of the proxy's own, so the proxy can answer the client
itself and still recognise the server's late reply.

* If the server answers before the deadline, the client gets that answer, unchanged except for
  its own request id.
* If the deadline passes first, in ``background`` mode (the default) the client gets a short
  result saying the call is still running, with a job id. The call keeps running on the
  server. The model fetches the real result later with an extra tool (``longcall_result``)
  that the proxy adds to the server's tool list. In ``error`` mode the client instead gets an
  error result that names the timeout, and the server is told to cancel the call.

Nothing else changes: every other message passes through as it is.
"""

from __future__ import annotations

import secrets
import sys
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, TextIO, Tuple

RESULT_TOOL = "longcall_result"
ID_PREFIX = "longcall-"
MODES = ("background", "error")
PROTOCOL_META = "io.modelcontextprotocol/protocolVersion"
STATELESS_SINCE = "2026-07-28"  # revisions from here on want resultType on every result

Send = Callable[[dict], None]


def _key(value: Any) -> str:
    return repr(value)  # ids may be numbers or strings; 1 and "1" are different requests


def _fmt(seconds: float) -> str:
    return f"{seconds:g}s"


class _Call:
    __slots__ = ("pid", "client_id", "name", "started", "timeout", "state", "job", "outcome",
                 "token", "stateless", "timer", "hard_timer", "waiters")

    def __init__(self, pid: str, client_id: Any, name: str, timeout: float,
                 token: Any, stateless: bool) -> None:
        self.pid = pid
        self.client_id = client_id
        self.name = name
        self.started = time.monotonic()
        self.timeout = timeout
        # waiting: the client is still waiting; background: the client got a job id;
        # done: the result is in (kept for longcall_result); dropped: nobody wants it.
        self.state = "waiting"
        self.job: Optional[str] = None
        self.outcome: Optional[dict] = None  # the server's response (result or error)
        self.token = token
        self.stateless = stateless
        self.timer: Optional[threading.Timer] = None
        self.hard_timer: Optional[threading.Timer] = None
        self.waiters: List["_Waiter"] = []


class _Waiter:
    __slots__ = ("client_id", "stateless", "timer")

    def __init__(self, client_id: Any, stateless: bool) -> None:
        self.client_id = client_id
        self.stateless = stateless
        self.timer: Optional[threading.Timer] = None


class Keeper:
    """Keeps slow MCP tool calls from failing on the client's timeout.

    ``send_client`` and ``send_server`` are used for messages the proxy sends on its own
    (from a timer). :meth:`to_server` and :meth:`to_client` are the relay hooks.
    """

    def __init__(self, *, timeout: float = 50.0, tools: Optional[Dict[str, Optional[float]]] = None,
                 mode: str = "background", cancel_after: Optional[float] = None,
                 wait: Optional[float] = None, keep: int = 100, result_tool: str = RESULT_TOOL,
                 quiet: bool = False, log: Optional[TextIO] = None,
                 send_client: Optional[Send] = None, send_server: Optional[Send] = None) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be more than 0 seconds")
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        if cancel_after is not None and cancel_after <= 0:
            raise ValueError("cancel_after must be more than 0 seconds")
        if keep < 1:
            raise ValueError("keep must be at least 1")
        for name, value in (tools or {}).items():
            if value is not None and value <= 0:
                raise ValueError(f"timeout for {name} must be more than 0 seconds")
        self.timeout = float(timeout)
        self.tools = dict(tools or {})
        self.mode = mode
        self.cancel_after = cancel_after
        # longcall_result waits at most this long, so it never trips the client's timeout either
        self.wait = min(float(wait), self.timeout) if wait is not None else self.timeout
        self.keep = keep
        self.result_tool = result_tool
        self.quiet = quiet
        self.log = log or sys.stderr
        self.send_client: Send = send_client or (lambda msg: None)
        self.send_server: Send = send_server or (lambda msg: None)

        self.calls: Dict[str, _Call] = {}         # by proxy id, until the server answers
        self.by_client: Dict[str, str] = {}       # client id -> proxy id, while it waits
        self.jobs: "OrderedDict[str, _Call]" = OrderedDict()  # job id -> call
        self.output_schema: Dict[str, bool] = {}  # tool name -> declares an outputSchema
        self.waiting_lists: set = set()           # client tools/list ids
        self.result_waits: Dict[str, Tuple[_Call, _Waiter]] = {}  # client id -> wait
        self.backgrounded = 0
        self.clash = False  # the server has a tool with the result tool's name
        self._next = 0
        self._lock = threading.RLock()

    # -- configuration ------------------------------------------------------------------

    def timeout_for(self, name: str) -> Optional[float]:
        """The deadline for a tool, or None when its calls are passed through untouched."""
        if name in self.tools:
            return self.tools[name]
        return self.timeout

    # -- client -> server -----------------------------------------------------------------

    def to_server(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        method = msg.get("method")
        if method == "tools/list" and "id" in msg:
            with self._lock:
                self.waiting_lists.add(_key(msg["id"]))
            return msg, []
        if method == "notifications/cancelled":
            return self._client_cancelled(msg)
        if method != "tools/call" or "id" not in msg or not isinstance(msg.get("params"), dict):
            return msg, []
        params = msg["params"]
        name = params.get("name")
        if not isinstance(name, str):
            return msg, []
        stateless = _stateless(params)
        if name == self.result_tool and self.mode == "background" and not self.clash:
            return None, self._result_call(msg["id"], params.get("arguments"), stateless)
        timeout = self.timeout_for(name)
        if timeout is None:
            return msg, []
        meta = params.get("_meta")
        token = meta.get("progressToken") if isinstance(meta, dict) else None
        with self._lock:
            self._next += 1
            pid = f"{ID_PREFIX}{self._next}"
            call = _Call(pid, msg["id"], name, timeout, token, stateless)
            self.calls[pid] = call
            self.by_client[_key(msg["id"])] = pid
            call.timer = self._timer(timeout, self._deadline, pid)
        return dict(msg, id=pid), []

    def _client_cancelled(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        params = msg.get("params")
        if not isinstance(params, dict) or "requestId" not in params:
            return msg, []
        key = _key(params["requestId"])
        with self._lock:
            wait = self.result_waits.pop(key, None)
            if wait is not None:  # a longcall_result wait: the proxy owns it, the server never saw it
                call, waiter = wait
                _stop(waiter.timer)
                if waiter in call.waiters:
                    call.waiters.remove(waiter)
                return None, []
            pid = self.by_client.pop(key, None)
            if pid is None:
                return msg, []
            call = self.calls.get(pid)
            if call is not None and call.state == "waiting":
                call.state = "dropped"
                _stop(call.timer)
                self.calls.pop(pid, None)
            return dict(msg, params=dict(params, requestId=pid)), []

    # -- server -> client -----------------------------------------------------------------

    def to_client(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        """Returns (message for the client, messages for the server)."""
        if "method" in msg:
            if msg.get("method") == "notifications/progress":
                return self._progress(msg), []
            return msg, []
        if "id" not in msg:
            return msg, []
        msg_id = msg["id"]
        if isinstance(msg_id, str) and msg_id.startswith(ID_PREFIX):
            return self._call_answered(msg), []
        with self._lock:
            key = _key(msg_id)
            if key not in self.waiting_lists:
                return msg, []
            self.waiting_lists.discard(key)
            return self._tool_list(msg), []

    def _progress(self, msg: dict) -> Optional[dict]:
        params = msg.get("params")
        token = params.get("progressToken") if isinstance(params, dict) else None
        if token is None:
            return msg
        with self._lock:
            for call in self.calls.values():
                if call.token == token and call.state != "waiting":
                    return None  # the client already has its answer; the token is spent
        return msg

    def _call_answered(self, msg: dict) -> Optional[dict]:
        with self._lock:
            call = self.calls.pop(msg["id"], None)
            if call is None:
                return None
            _stop(call.timer)
            _stop(call.hard_timer)
            self.by_client.pop(_key(call.client_id), None)
            if call.state == "waiting":
                call.state = "done"
                return dict(msg, id=call.client_id)
            if call.state != "background":
                return None
            call.state = "done"
            call.outcome = msg
            took = time.monotonic() - call.started
            self._say(f"{call.name} finished after {_fmt(round(took, 1))} (job {call.job})")
            waiters, call.waiters = call.waiters, []
        for waiter in waiters:
            self._finish_wait(call, waiter)
        return None

    def _tool_list(self, msg: dict) -> dict:
        result = msg.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
            return msg
        tools = result["tools"]
        for tool in tools:
            if isinstance(tool, dict) and isinstance(tool.get("name"), str):
                self.output_schema[tool["name"]] = isinstance(tool.get("outputSchema"), dict)
        if self.mode != "background" or result.get("nextCursor"):
            return msg
        if any(isinstance(t, dict) and t.get("name") == self.result_tool for t in tools):
            self.clash = True
            self._say(f"the server already has a tool named {self.result_tool}; slow calls "
                      f"can't be fetched later until you pick another name with --result-tool")
            return msg
        return dict(msg, result=dict(result, tools=tools + [self.result_tool_definition()]))

    # -- deadlines ------------------------------------------------------------------------

    def _deadline(self, pid: str) -> None:
        with self._lock:
            call = self.calls.get(pid)
            if call is None or call.state != "waiting":
                return
            self.by_client.pop(_key(call.client_id), None)
            if self.mode == "error":
                call.state = "dropped"
                self.calls.pop(pid, None)
                self._say(f"{call.name} timed out after {_fmt(call.timeout)}; cancelled it")
                reply = self._answer(call.client_id, call.stateless, self.timeout_result(call))
                cancel = _cancel(pid, f"timed out after {_fmt(call.timeout)}")
            else:
                call.state = "background"
                call.job = self._new_job(call)
                self.backgrounded += 1
                self._say(f"{call.name} still running after {_fmt(call.timeout)}; "
                          f"answered with job {call.job}")
                reply = self._answer(call.client_id, call.stateless, self.running_result(call))
                cancel = None
                if self.cancel_after is not None:
                    left = max(self.cancel_after - (time.monotonic() - call.started), 0.0)
                    call.hard_timer = self._timer(left, self._give_up, pid)
        self.send_client(reply)
        if cancel is not None:
            self.send_server(cancel)

    def timeout_result(self, call: _Call) -> dict:
        """The error result a timed-out call gets in error mode."""
        return self._text(
            f"The tool {call.name} timed out after {_fmt(call.timeout)} and was "
            f"cancelled. It may have done part of its work. Try again with a smaller "
            f"request, or tell the user it takes too long.", error=True)

    def running_result(self, call: _Call) -> dict:
        """The "still running" result a call gets in background mode, naming its job."""
        return self._text(
            f"The tool {call.name} is still running (over {_fmt(call.timeout)}), so its "
            f"result is not here yet. Get it by calling the tool {self.result_tool} "
            f"with job_id \"{call.job}\". Each call waits up to {_fmt(self.wait)} for "
            f"the result; call it again if the job is still running. Don't start "
            f"{call.name} again for the same request.",
            # A result without structuredContent would fail the client's outputSchema
            # check, so for such tools the placeholder is marked as an error.
            error=self.output_schema.get(call.name, False),
            meta={"job_id": call.job, "status": "running"})

    def cancelled_outcome(self, call: _Call) -> dict:
        """What a job that ran past ``cancel_after`` returns."""
        text = (f"The tool {call.name} was cancelled after running for "
                f"{_fmt(self.cancel_after or 0)} without a result.")
        return {"jsonrpc": "2.0", "id": call.pid, "result": self._text(text, error=True)}

    def _give_up(self, pid: str) -> None:
        with self._lock:
            call = self.calls.pop(pid, None)
            if call is None or call.state != "background":
                return
            call.state = "done"
            call.outcome = self.cancelled_outcome(call)
            self._say(f"{call.name} (job {call.job}) cancelled after "
                      f"{_fmt(self.cancel_after or 0)}")
            waiters, call.waiters = call.waiters, []
        self.send_server(_cancel(pid, f"no result after {_fmt(self.cancel_after or 0)}"))
        for waiter in waiters:
            self._finish_wait(call, waiter)

    def _new_job(self, call: _Call) -> str:
        job = f"job-{secrets.token_hex(4)}"
        while job in self.jobs:
            job = f"job-{secrets.token_hex(4)}"
        self.jobs[job] = call
        # forget the oldest finished jobs; running ones are always kept
        finished = [j for j, c in self.jobs.items() if c.state == "done"]
        for old in finished[:max(len(finished) - self.keep, 0)]:
            del self.jobs[old]
        return job

    # -- longcall_result ------------------------------------------------------------------

    def result_tool_definition(self) -> dict:
        return {
            "name": self.result_tool,
            "title": "Get a delayed tool result",
            "description": (
                "Get the result of a tool call that was still running when it first answered. "
                "Such an answer says the tool is still running and gives a job_id; pass that "
                f"job_id here. Waits up to {_fmt(self.wait)} (or wait_seconds) for the result. "
                "If the job is still running after that, call this tool again."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string",
                               "description": "The job_id from the 'still running' answer."},
                    "wait_seconds": {"type": "number", "minimum": 0,
                                     "description": f"How long to wait for the result, at most "
                                                    f"{self.wait:g}. 0 checks without waiting."},
                },
                "required": ["job_id"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False,
                            "idempotentHint": True, "openWorldHint": False},
        }

    def _result_call(self, client_id: Any, arguments: Any, stateless: bool) -> List[dict]:
        job, wait = self.result_args(arguments)
        with self._lock:
            call = self.jobs.get(job) if isinstance(job, str) else None
            if call is None:
                return [self._answer(client_id, stateless, self.no_job_result(job))]
            if call.state == "done" or wait == 0:
                return [self._job_answer(call, client_id, stateless)]
            waiter = _Waiter(client_id, stateless)
            call.waiters.append(waiter)
            self.result_waits[_key(client_id)] = (call, waiter)
            waiter.timer = self._timer(wait, self._wait_over, call, waiter)
        return []

    def result_args(self, arguments: Any) -> Tuple[Any, float]:
        """The job id and the wait in seconds (clamped to ``wait``) of a result-tool call."""
        args = arguments if isinstance(arguments, dict) else {}
        wait = args.get("wait_seconds", self.wait)
        if isinstance(wait, str):
            try:
                wait = float(wait)
            except ValueError:
                wait = self.wait
        if not isinstance(wait, (int, float)) or isinstance(wait, bool):
            wait = self.wait
        return args.get("job_id"), min(max(float(wait), 0.0), self.wait)

    def no_job_result(self, job: Any) -> dict:
        known = ", ".join(self.jobs) or "none"
        return self._text(
            f"No job {job!r}. Jobs this proxy knows: {known}. Results are lost when the "
            f"MCP server restarts, and only the last {self.keep} finished jobs are kept.",
            error=True)

    def _wait_over(self, call: _Call, waiter: _Waiter) -> None:
        with self._lock:
            if waiter not in call.waiters:
                return
            call.waiters.remove(waiter)
        self._finish_wait(call, waiter)

    def _finish_wait(self, call: _Call, waiter: _Waiter) -> None:
        with self._lock:
            _stop(waiter.timer)
            if self.result_waits.pop(_key(waiter.client_id), None) is None:
                return  # already answered, or the client cancelled it
            reply = self._job_answer(call, waiter.client_id, waiter.stateless)
        self.send_client(reply)

    def _job_answer(self, call: _Call, client_id: Any, stateless: bool) -> dict:
        if call.state != "done" or call.outcome is None:
            running = time.monotonic() - call.started
            return self._answer(client_id, stateless, self._text(
                f"Job {call.job} ({call.name}) is still running ({_fmt(round(running))} so "
                f"far). Call {self.result_tool} again with job_id \"{call.job}\" to keep waiting.",
                meta={"job_id": call.job, "status": "running"}))
        outcome = call.outcome
        if isinstance(outcome.get("result"), dict):
            result = dict(outcome["result"])
            result.pop("resultType", None)
            return self._answer(client_id, stateless, result)
        error = outcome.get("error") if isinstance(outcome.get("error"), dict) else {}
        message = error.get("message") or "unknown error"
        return self._answer(client_id, stateless, self._text(
            f"The tool {call.name} failed: {message} (code {error.get('code')})", error=True))

    # -- helpers --------------------------------------------------------------------------

    def _text(self, text: str, *, error: bool = False, meta: Optional[dict] = None) -> dict:
        result: Dict[str, Any] = {"content": [{"type": "text", "text": text}]}
        if error:
            result["isError"] = True
        if meta:
            result["_meta"] = {"longcall": meta}
        return result

    @staticmethod
    def _answer(client_id: Any, stateless: bool, result: dict) -> dict:
        if stateless:
            result = dict(result, resultType="complete")
        return {"jsonrpc": "2.0", "id": client_id, "result": result}

    def _timer(self, seconds: float, fn: Callable[..., None], *args: Any) -> threading.Timer:
        timer = threading.Timer(seconds, fn, args)
        timer.daemon = True
        timer.start()
        return timer

    def _say(self, text: str) -> None:
        if not self.quiet:
            try:
                print(f"longcall: {text}", file=self.log, flush=True)
            except (OSError, ValueError):
                pass

    def close(self) -> None:
        """Stop every timer (for tests and shutdown)."""
        with self._lock:
            for call in list(self.calls.values()) + list(self.jobs.values()):
                _stop(call.timer)
                _stop(call.hard_timer)
                for waiter in call.waiters:
                    _stop(waiter.timer)


def _stateless(params: dict) -> bool:
    meta = params.get("_meta")
    version = meta.get(PROTOCOL_META) if isinstance(meta, dict) else None
    return isinstance(version, str) and version >= STATELESS_SINCE


def _cancel(pid: str, reason: str) -> dict:
    return {"jsonrpc": "2.0", "method": "notifications/cancelled",
            "params": {"requestId": pid, "reason": reason}}


def _stop(timer: Optional[threading.Timer]) -> None:
    if timer is not None:
        timer.cancel()
