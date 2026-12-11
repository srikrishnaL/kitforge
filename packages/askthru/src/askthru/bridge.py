"""The message hooks of ``askthru proxy``: let a server ask the user through the model.

Many MCP clients can't show an elicitation (a question the server asks the user in the middle
of a tool call), or say they can and then decline every one without showing it. Servers that
ask for a confirmation, a missing value or a sign-in link then fail.

The bridge tells the server the client can answer elicitations, and answers them through the
model instead:

* A question that arrives while a tool call is running ends that call early, from the client's
  side, with a result that shows the question, its fields, and a question id. The server keeps
  waiting.
* The model asks the user and calls the tool the bridge adds (``askthru_answer``) with the
  question id and the user's answer. The bridge checks the answer against the question's
  schema, hands it to the server, and the original tool's own result comes back as the result
  of that call (or the next question, if the server asks another).

Both ways servers ask are covered: the ``elicitation/create`` request of session-based
connections (protocol 2025-06-18 and 2025-11-25), and the ``input_required`` result of
2026-07-28, where the bridge retries the call with ``inputResponses`` and ``requestState``.
Everything else passes through unchanged. Clients that can answer elicitations themselves
keep doing so, unless ``always`` is set.
"""

from __future__ import annotations

import secrets
import sys
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Set, TextIO, Tuple

from .forms import check, describe

ANSWER_TOOL = "askthru_answer"
ID_PREFIX = "askthru-"
MODES = ("form", "url")
ACTIONS = ("accept", "decline", "cancel")
PROTOCOL_META = "io.modelcontextprotocol/protocolVersion"
CAPS_META = "io.modelcontextprotocol/clientCapabilities"
STATELESS_SINCE = "2026-07-28"  # from here on: no sessions, input_required, resultType

Send = Callable[[dict], None]


def _key(value: Any) -> str:
    return repr(value)  # ids may be numbers or strings; 1 and "1" are different requests


def client_modes(capabilities: Any) -> Set[str]:
    """The elicitation modes a client's capabilities declare (``{}`` means form only)."""
    caps = capabilities if isinstance(capabilities, dict) else {}
    elicitation = caps.get("elicitation")
    if not isinstance(elicitation, dict):
        return set()
    modes = {m for m in MODES if m in elicitation}
    return modes or {"form"}


class _Call:
    __slots__ = ("pid", "name", "arguments", "meta", "stateless", "modes", "started", "waiter",
                 "waiter_stateless", "outcome", "round")

    def __init__(self, pid: str, name: str, arguments: Any, meta: Any, stateless: bool,
                 modes: Set[str], client_id: Any) -> None:
        self.pid = pid
        self.name = name
        self.arguments = arguments
        self.meta = meta
        self.stateless = stateless
        self.modes = modes
        self.started = time.monotonic()
        # the client request waiting for this call's result: the original tools/call, or an
        # askthru_answer call once a question was answered. None while a question is open.
        self.waiter: Any = client_id
        self.waiter_stateless = stateless
        self.outcome: Optional[dict] = None  # the server's answer when nobody was waiting
        self.round: Optional[_Round] = None


class _Round:
    """The open questions of one 2026-07-28 ``input_required`` result."""

    __slots__ = ("keys", "answers", "state")

    def __init__(self, state: Any) -> None:
        self.keys: Dict[str, str] = {}      # input request key -> question id
        self.answers: Dict[str, dict] = {}  # input request key -> ElicitResult
        self.state = state


class _Question:
    __slots__ = ("qid", "call", "params", "server_id", "key", "timer")

    def __init__(self, qid: str, call: _Call, params: dict, *, server_id: Any = None,
                 key: Optional[str] = None) -> None:
        self.qid = qid
        self.call = call
        self.params = params
        self.server_id = server_id  # session: the id of the server's elicitation/create
        self.key = key              # 2026-07-28: the key in inputRequests
        self.timer: Optional[threading.Timer] = None

    @property
    def mode(self) -> str:
        mode = self.params.get("mode")
        return mode if mode in MODES else "form"


class Bridge:
    """Answers MCP elicitations through the model for clients that can't show them.

    ``send_client`` and ``send_server`` are used for messages the bridge sends on its own
    (from a timer). :meth:`to_server` and :meth:`to_client` are the relay hooks.
    """

    def __init__(self, *, always: bool = False, expire: Optional[float] = 600.0,
                 keep: int = 100, answer_tool: str = ANSWER_TOOL, quiet: bool = False,
                 log: Optional[TextIO] = None, send_client: Optional[Send] = None,
                 send_server: Optional[Send] = None) -> None:
        if expire is not None and expire <= 0:
            raise ValueError("expire must be more than 0 seconds")
        if keep < 1:
            raise ValueError("keep must be at least 1")
        self.always = always
        self.expire = expire
        self.keep = keep
        self.answer_tool = answer_tool
        self.quiet = quiet
        self.log = log or sys.stderr
        self.send_client: Send = send_client or (lambda msg: None)
        self.send_server: Send = send_server or (lambda msg: None)

        self.session_modes: Optional[Set[str]] = None  # bridged modes, from initialize
        self.calls: Dict[str, _Call] = {}            # by proxy id, until the server answers
        self.by_client: Dict[str, str] = {}          # waiting client id -> proxy id
        self.questions: "OrderedDict[str, _Question]" = OrderedDict()  # open, by question id
        self.answered: "OrderedDict[str, _Call]" = OrderedDict()       # question id -> call
        self.typed: Dict[str, bool] = {}             # tool name -> declares an outputSchema
        self.lists: Dict[str, bool] = {}             # client tools/list id -> add the tool
        self.clash = False  # the server has a tool with the answer tool's name
        self.asked = 0
        self._next = 0
        self._lock = threading.RLock()

    # -- which modes to answer ------------------------------------------------------------

    def bridged(self, capabilities: Any) -> Set[str]:
        """The modes the bridge answers for a client with these capabilities."""
        return set(MODES) if self.always else set(MODES) - client_modes(capabilities)

    def _modes(self, params: Any, stateless: bool) -> Set[str]:
        if stateless:
            meta = params.get("_meta") if isinstance(params, dict) else None
            caps = meta.get(CAPS_META) if isinstance(meta, dict) else None
            return self.bridged(caps)
        return set(self.session_modes or ())

    @staticmethod
    def _with_elicitation(caps: Any) -> dict:
        caps = dict(caps) if isinstance(caps, dict) else {}
        elicitation = caps.get("elicitation")
        elicitation = dict(elicitation) if isinstance(elicitation, dict) and elicitation else {}
        for mode in MODES:
            elicitation.setdefault(mode, {})
        caps["elicitation"] = elicitation
        return caps

    # -- client -> server -----------------------------------------------------------------

    def to_server(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        """Returns (message for the server, messages for the client)."""
        method = msg.get("method")
        params = msg.get("params")
        if method == "initialize" and isinstance(params, dict):
            return self._initialize(msg, params), []
        if method == "notifications/cancelled":
            return self._client_cancelled(msg), []
        if "id" not in msg or not isinstance(params, (dict, type(None))):
            return msg, []
        params = params or {}
        stateless = _stateless(params)
        if method == "tools/list":
            modes = self._modes(params, stateless)
            with self._lock:
                self.lists[_key(msg["id"])] = bool(modes)
            return self._augment(msg, params) if stateless and modes else msg, []
        if method != "tools/call" or not isinstance(params.get("name"), str):
            return msg, []
        name = params["name"]
        if name == self.answer_tool and not self.clash:
            return self._answer_call(msg["id"], params.get("arguments"), stateless)
        modes = self._modes(params, stateless)
        if stateless and modes:
            msg = self._augment(msg, params)
            params = msg["params"]
        with self._lock:
            pid = self._new_pid()
            call = _Call(pid, name, params.get("arguments"), params.get("_meta"), stateless,
                         modes, msg["id"])
            self.calls[pid] = call
            self.by_client[_key(msg["id"])] = pid
        return dict(msg, id=pid), []

    def _initialize(self, msg: dict, params: dict) -> dict:
        modes = self.bridged(params.get("capabilities"))
        with self._lock:
            self.session_modes = modes
        if not modes:
            return msg
        self._say("the client can't answer " + " or ".join(sorted(modes)) + " elicitations; "
                  f"the model will relay them with {self.answer_tool}")
        caps = self._with_elicitation(params.get("capabilities"))
        return dict(msg, params=dict(params, capabilities=caps))

    def _augment(self, msg: dict, params: dict) -> dict:
        meta = dict(params["_meta"]) if isinstance(params.get("_meta"), dict) else {}
        meta[CAPS_META] = self._with_elicitation(meta.get(CAPS_META))
        return dict(msg, params=dict(params, _meta=meta))

    def _client_cancelled(self, msg: dict) -> Optional[dict]:
        params = msg.get("params")
        if not isinstance(params, dict) or "requestId" not in params:
            return msg
        with self._lock:
            pid = self.by_client.pop(_key(params["requestId"]), None)
            if pid is None:
                return msg
            call = self.calls.get(pid)
            if call is not None:
                call.waiter = None
        return dict(msg, params=dict(params, requestId=pid))

    # -- askthru_answer -------------------------------------------------------------------

    def _answer_call(self, client_id: Any, arguments: Any,
                     stateless: bool) -> Tuple[Optional[dict], List[dict]]:
        args = arguments if isinstance(arguments, dict) else {}
        qid = args.get("question_id")
        action = args.get("action", "accept")
        action = action.strip().lower() if isinstance(action, str) else action
        with self._lock:
            question = self.questions.get(qid) if isinstance(qid, str) else None
            if question is None:
                late = self._late_answer(client_id, qid, stateless)
                return None, [late] if late is not None else []
            if action not in ACTIONS:
                return None, [self._reply(client_id, stateless, self._text(
                    f"action must be one of {', '.join(ACTIONS)}, not {action!r}. The question "
                    f"{qid} is still open.", error=True))]
            answer: Dict[str, Any] = {"action": action}
            if action == "accept" and question.mode == "form":
                value, problems = check(question.params.get("requestedSchema"),
                                        args.get("content"))
                if problems:
                    fields = describe(question.params.get("requestedSchema"))
                    return None, [self._reply(client_id, stateless, self._text(
                        f"That answer doesn't fit the question {qid}: " + "; ".join(problems)
                        + ". Nothing was sent to the server and the question is still open. "
                        + ("The fields are:\n" + "\n".join(fields) + "\n" if fields else "")
                        + f"Ask the user again if you need to, then call {self.answer_tool} "
                        f"again.", error=True))]
                answer["content"] = value
            self._close(question)
            call = question.call
            self._say(f"{call.name}: question {qid} answered ({action})")
            if question.server_id is not None:  # session: answer the waiting request
                self._wait(call, client_id, stateless)
                return {"jsonrpc": "2.0", "id": question.server_id, "result": answer}, []
            rnd = call.round
            assert rnd is not None and question.key is not None
            rnd.answers[question.key] = answer
            still = [q for k, q in rnd.keys.items() if k not in rnd.answers]
            if still:
                return None, [self._reply(client_id, stateless, self._text(
                    f"Recorded the answer to {qid}. {call.name} also needs answers to "
                    + ", ".join(still) + f"; call {self.answer_tool} for each. {call.name}'s "
                    "result comes back from the last one."))]
            return self._retry(call, client_id, stateless), []

    def _late_answer(self, client_id: Any, qid: Any, stateless: bool) -> Optional[dict]:
        call = self.answered.get(qid) if isinstance(qid, str) else None
        if call is not None and call.outcome is not None:  # asked again for a stored result
            return self._outcome(call, client_id, stateless)
        if (call is not None and call.waiter is None and call.round is None
                and self.calls.get(call.pid) is call):
            # the result isn't in yet and the earlier answer call gave up: wait again
            self._wait(call, client_id, stateless)
            return None
        if call is not None:
            return self._reply(client_id, stateless, self._text(
                f"The question {qid} was already answered; {call.name} is still working on it.",
                error=True))
        open_ids = ", ".join(self.questions) or "none"
        return self._reply(client_id, stateless, self._text(
            f"There is no open question {qid!r}. Open questions: {open_ids}. Questions close "
            f"when answered, when they expire, or when the MCP server restarts.", error=True))

    def _wait(self, call: _Call, client_id: Any, stateless: bool) -> None:
        call.waiter = client_id
        call.waiter_stateless = stateless
        self.by_client[_key(client_id)] = call.pid

    def _retry(self, call: _Call, client_id: Any, stateless: bool) -> dict:
        """Send a 2026-07-28 call again with the answers to its input requests."""
        rnd = call.round
        assert rnd is not None
        call.round = None
        pid = self._new_pid()
        call.pid = pid
        self.calls[pid] = call
        self._wait(call, client_id, stateless)
        params: Dict[str, Any] = {"name": call.name}
        if call.arguments is not None:
            params["arguments"] = call.arguments
        if call.meta is not None:
            params["_meta"] = call.meta
        params["inputResponses"] = rnd.answers
        if rnd.state is not None:
            params["requestState"] = rnd.state
        return {"jsonrpc": "2.0", "id": pid, "method": "tools/call", "params": params}

    # -- server -> client -----------------------------------------------------------------

    def to_client(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        """Returns (message for the client, messages for the server)."""
        if "method" in msg:
            if msg.get("method") == "elicitation/create" and "id" in msg:
                return self._server_asks(msg)
            return msg, []
        if "id" not in msg:
            return msg, []
        msg_id = msg["id"]
        if isinstance(msg_id, str) and msg_id.startswith(ID_PREFIX):
            return self._call_answered(msg), []
        with self._lock:
            add = self.lists.pop(_key(msg_id), None)
        if add is None:
            return msg, []
        return self._tool_list(msg, add), []

    def _server_asks(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        mode = params.get("mode") if params.get("mode") in MODES else "form"
        with self._lock:
            if mode not in (self.session_modes or ()):
                return msg, []  # the client answers these itself
            waiting = [c for c in self.calls.values() if not c.stateless and c.waiter is not None]
            if not waiting:
                self._say("the server asked a question outside a tool call; answered cancel")
                return None, [{"jsonrpc": "2.0", "id": msg["id"], "result": {"action": "cancel"}}]
            call = min(waiting, key=lambda c: c.started)  # the oldest call still waiting
            question = self._open(call, params, server_id=msg["id"])
            reply = self._asking(call, [question])
        return reply, []

    def _call_answered(self, msg: dict) -> Optional[dict]:
        with self._lock:
            call = self.calls.pop(msg["id"], None)
            if call is None:
                return None
            result = msg.get("result")
            if (call.stateless and call.modes and isinstance(result, dict)
                    and result.get("resultType") == "input_required"):
                requests = result.get("inputRequests")
                if self._can_relay(requests, call.modes) and call.waiter is not None:
                    rnd = _Round(result.get("requestState"))
                    call.round = rnd
                    opened = []
                    for key, request in requests.items():
                        question = self._open(call, request.get("params") or {}, key=key)
                        rnd.keys[key] = question.qid
                        opened.append(question)
                    return self._asking(call, opened)
            if call.waiter is None:
                if not (isinstance(result, dict) and result.get("resultType") == "input_required"):
                    call.outcome = msg  # kept for a later askthru_answer with the same id
                return None
            return self._outcome(call, call.waiter, call.waiter_stateless, msg)

    @staticmethod
    def _can_relay(requests: Any, modes: Set[str]) -> bool:
        if not isinstance(requests, dict) or not requests:
            return False
        for request in requests.values():
            if not isinstance(request, dict) or request.get("method") != "elicitation/create":
                return False  # sampling or roots: only the client can answer those
            params = request.get("params") if isinstance(request.get("params"), dict) else {}
            if (params.get("mode") if params.get("mode") in MODES else "form") not in modes:
                return False
        return True

    def _outcome(self, call: _Call, client_id: Any, stateless: bool,
                 msg: Optional[dict] = None) -> dict:
        msg = msg or call.outcome or {}
        self.by_client.pop(_key(client_id), None)
        if call.waiter == client_id:
            call.waiter = None
        call.outcome = msg
        out = dict(msg, id=client_id)
        result = out.get("result")
        if isinstance(result, dict):
            result = dict(result)
            if stateless:
                result.setdefault("resultType", "complete")
            elif result.get("resultType") == "complete":
                result.pop("resultType")
            out["result"] = result
        return out

    def _tool_list(self, msg: dict, add: bool) -> dict:
        result = msg.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
            return msg
        tools = result["tools"]
        with self._lock:
            for tool in tools:
                if isinstance(tool, dict) and isinstance(tool.get("name"), str):
                    self.typed[tool["name"]] = isinstance(tool.get("outputSchema"), dict)
            if any(isinstance(t, dict) and t.get("name") == self.answer_tool for t in tools):
                if not self.clash:
                    self._say(f"the server already has a tool named {self.answer_tool}; pick "
                              f"another name with --answer-tool")
                self.clash = True
                return msg
        if not add or result.get("nextCursor"):
            return msg
        return dict(msg, result=dict(result, tools=tools + [self.answer_tool_definition()]))

    # -- questions ------------------------------------------------------------------------

    def _open(self, call: _Call, params: dict, *, server_id: Any = None,
              key: Optional[str] = None) -> _Question:
        qid = f"q-{secrets.token_hex(3)}"
        while qid in self.questions or qid in self.answered:
            qid = f"q-{secrets.token_hex(3)}"
        question = _Question(qid, call, params, server_id=server_id, key=key)
        self.questions[qid] = question
        self.answered[qid] = call
        while len(self.answered) > self.keep + len(self.questions):
            old = next(iter(self.answered))
            if old in self.questions:
                break
            del self.answered[old]
        if self.expire is not None:
            question.timer = self._timer(self.expire, self._expired, qid)
        self.asked += 1
        self._say(f"{call.name} asked the user a question; passed it to the model as {qid}")
        return question

    def _close(self, question: _Question) -> None:
        self.questions.pop(question.qid, None)
        _stop(question.timer)

    def _expired(self, qid: str) -> None:
        with self._lock:
            question = self.questions.get(qid)
            if question is None:
                return
            self._close(question)
            self.answered.pop(qid, None)
            call = question.call
            self._say(f"question {qid} from {call.name} expired; answered cancel")
            if question.server_id is not None:
                msg: Optional[dict] = {"jsonrpc": "2.0", "id": question.server_id,
                                       "result": {"action": "cancel"}}
            else:  # 2026-07-28: the server keeps nothing; just forget the round
                msg = None
                rnd = call.round
                if rnd is not None:
                    for other in list(rnd.keys.values()):
                        q = self.questions.get(other)
                        if q is not None:
                            self._close(q)
                            self.answered.pop(other, None)
                    call.round = None
        if msg is not None:
            self.send_server(msg)

    def _asking(self, call: _Call, questions: List[_Question]) -> dict:
        """The result the waiting client request gets instead of the tool's own result."""
        client_id, stateless = call.waiter, call.waiter_stateless
        self.by_client.pop(_key(client_id), None)
        call.waiter = None
        return self._reply(client_id, stateless, self.question_result(call.name, questions,
                                                                      call.name))

    def question_result(self, tool: str, questions: List[_Question], name: str) -> dict:
        parts = [self.question_text(tool, q, numbered=len(questions) > 1) for q in questions]
        if len(questions) == 1:
            text = parts[0]
        else:
            text = (f"The tool {tool} is waiting for the user: the MCP server asked "
                    f"{len(questions)} questions. Ask the user all of them and wait for their "
                    f"replies; don't answer for them or guess. Then call {self.answer_tool} once "
                    f"per question.\n\n" + "\n\n".join(parts)
                    + f"\n\n{tool}'s own result comes back from the last answer.")
        meta = {"status": "input_required", "questions": [
            {"question_id": q.qid, "mode": q.mode} for q in questions]}
        # A result without structuredContent would fail the client's outputSchema check, so
        # for such tools the question is marked as an error.
        return self._text(text, error=self.typed.get(name, False), meta=meta)

    def question_text(self, tool: str, q: _Question, *, numbered: bool = False) -> str:
        message = q.params.get("message")
        message = message.strip() if isinstance(message, str) and message.strip() else None
        if q.mode == "url":
            url = q.params.get("url") if isinstance(q.params.get("url"), str) else "(no link)"
            body = (f"the MCP server asks the user to open this link and finish there:\n{url}"
                    + (f"\nIts message: {message}" if message else ""))
            how = (f"Give the user the link (don't open it yourself) and wait until they say "
                   f"they are done. Then call {self.answer_tool} with question_id "
                   f"\"{q.qid}\" and action \"accept\", or \"decline\" if they won't do it.")
        else:
            fields = describe(q.params.get("requestedSchema"))
            body = "the MCP server asked:\n" + (message or "(no message)")
            if fields:
                how = (f"Ask the user and wait for their reply; don't answer for them or guess. "
                       f"Then call {self.answer_tool} with question_id \"{q.qid}\", action "
                       f"\"accept\" and content with these fields:\n" + "\n".join(fields)
                       + "\nIf the user says no, use action \"decline\"; if they want to stop, "
                       "\"cancel\".")
            else:
                how = (f"Ask the user and wait for their reply; don't answer for them. Then call "
                       f"{self.answer_tool} with question_id \"{q.qid}\" and action \"accept\" "
                       f"if they agree, \"decline\" if they don't, or \"cancel\" to stop.")
        if numbered:
            return f"Question {q.qid}: {body}\n{how}"
        return (f"The tool {tool} is waiting for the user: {body}\n\n{how} {tool}'s own result "
                f"comes back from that call.")

    def answer_tool_definition(self) -> dict:
        return {
            "name": self.answer_tool,
            "title": "Answer a tool's question",
            "description": (
                "Send the user's answer to a question an MCP tool asked. When a tool's result "
                "says it is waiting for the user and gives a question_id, ask the user, then "
                "call this with that question_id and their answer. Returns the tool's own "
                "result, or its next question. Never answer on the user's behalf."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "question_id": {"type": "string",
                                    "description": "The question_id from the tool's question."},
                    "action": {"type": "string", "enum": list(ACTIONS), "default": "accept",
                               "description": "accept: the user answered or agreed; decline: "
                                              "the user said no; cancel: the user wants to "
                                              "stop."},
                    "content": {"type": "object",
                                "description": "With accept: the user's answer, one entry "
                                               "per field the question lists."},
                },
                "required": ["question_id"],
            },
            "annotations": {"readOnlyHint": False, "destructiveHint": False,
                            "idempotentHint": False, "openWorldHint": False},
        }

    # -- helpers --------------------------------------------------------------------------

    def _new_pid(self) -> str:
        self._next += 1
        return f"{ID_PREFIX}{self._next}"

    @staticmethod
    def _text(text: str, *, error: bool = False, meta: Optional[dict] = None) -> dict:
        result: Dict[str, Any] = {"content": [{"type": "text", "text": text}]}
        if error:
            result["isError"] = True
        if meta:
            result["_meta"] = {"askthru": meta}
        return result

    @staticmethod
    def _reply(client_id: Any, stateless: bool, result: dict) -> dict:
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
                print(f"askthru: {text}", file=self.log, flush=True)
            except (OSError, ValueError):
                pass

    def close(self) -> None:
        """Stop every timer (for tests and shutdown)."""
        with self._lock:
            for question in self.questions.values():
                _stop(question.timer)


def _stateless(params: dict) -> bool:
    meta = params.get("_meta")
    version = meta.get(PROTOCOL_META) if isinstance(meta, dict) else None
    return isinstance(version, str) and version >= STATELESS_SINCE


def _stop(timer: Optional[threading.Timer]) -> None:
    if timer is not None:
        timer.cancel()
