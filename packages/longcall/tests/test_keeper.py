"""The Keeper's message logic, driven directly with short timeouts."""

import io
import queue
import threading

import pytest

from longcall import RESULT_TOOL, Keeper

TOOLS = {"tools": [{"name": "slow", "inputSchema": {"type": "object"}},
                   {"name": "typed", "inputSchema": {"type": "object"},
                    "outputSchema": {"type": "object"}}]}


class Wire:
    """A Keeper with what it sends on its own collected in queues."""

    def __init__(self, **options):
        self.client = queue.Queue()
        self.server = queue.Queue()
        self.log = io.StringIO()
        options.setdefault("timeout", 0.1)
        self.k = Keeper(send_client=self.client.put, send_server=self.server.put, log=self.log,
                        **options)

    def call(self, cid, name, arguments=None, meta=None):
        params = {"name": name, "arguments": arguments or {}}
        if meta:
            params["_meta"] = meta
        return self.k.to_server({"jsonrpc": "2.0", "id": cid, "method": "tools/call",
                                 "params": params})

    def list_tools(self, cid=99, result=TOOLS):
        fwd, _ = self.k.to_server({"jsonrpc": "2.0", "id": cid, "method": "tools/list"})
        assert fwd is not None
        out, _ = self.k.to_client({"jsonrpc": "2.0", "id": cid, "result": result})
        return out["result"]

    def from_server(self, pid, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": pid}
        msg.update({"error": error} if error else {"result": result})
        return self.k.to_client(msg)[0]

    def next_client(self, timeout=2):
        return self.client.get(timeout=timeout)


@pytest.fixture
def wire():
    made = []

    def make(**options):
        w = Wire(**options)
        made.append(w)
        return w

    yield make
    for w in made:
        w.k.close()


def text_of(result):
    return result["content"][0]["text"]


def test_fast_call_passes_through_with_the_client_id(wire):
    w = wire(timeout=5)
    fwd, replies = w.call(7, "slow", {"x": 1})
    assert replies == []
    assert fwd["id"].startswith("longcall-") and fwd["params"]["arguments"] == {"x": 1}
    out = w.from_server(fwd["id"], {"content": [{"type": "text", "text": "ok"}]})
    assert out == {"jsonrpc": "2.0", "id": 7, "result": {"content": [{"type": "text", "text": "ok"}]}}
    assert w.client.empty()


def test_slow_call_gets_a_job_and_the_result_comes_later(wire):
    w = wire()
    fwd, _ = w.call(1, "slow")
    placeholder = w.next_client()
    assert placeholder["id"] == 1
    job = placeholder["result"]["_meta"]["longcall"]["job_id"]
    assert job in text_of(placeholder["result"]) and RESULT_TOOL in text_of(placeholder["result"])
    assert "isError" not in placeholder["result"]
    # the server's late answer is kept, not sent to the client
    late = {"content": [{"type": "text", "text": "42 rows"}], "structuredContent": {"n": 42}}
    assert w.from_server(fwd["id"], late) is None
    assert w.client.empty()
    fetched, replies = w.call(2, RESULT_TOOL, {"job_id": job})
    assert fetched is None
    assert replies == [{"jsonrpc": "2.0", "id": 2, "result": late}]
    # asking again gives the same result
    assert w.call(3, RESULT_TOOL, {"job_id": job})[1][0]["result"] == late
    assert "still running after 0.1s; answered with job" in w.log.getvalue()
    assert "finished after" in w.log.getvalue()


def test_result_call_waits_for_a_running_job(wire):
    w = wire(timeout=0.1, wait=0.1)
    fwd, _ = w.call(1, "slow")
    job = w.next_client()["result"]["_meta"]["longcall"]["job_id"]
    assert w.call(2, RESULT_TOOL, {"job_id": job}) == (None, [])
    threading.Timer(0.03, w.from_server, (fwd["id"], {"content": []})).start()
    reply = w.next_client()
    assert reply == {"jsonrpc": "2.0", "id": 2, "result": {"content": []}}


def test_result_call_says_still_running_when_the_wait_ends(wire):
    w = wire(timeout=0.1)
    w.call(1, "slow")
    job = w.next_client()["result"]["_meta"]["longcall"]["job_id"]
    w.call(2, RESULT_TOOL, {"job_id": job, "wait_seconds": 0.05})
    reply = w.next_client()
    assert reply["id"] == 2
    assert "still running" in text_of(reply["result"])
    assert reply["result"]["_meta"]["longcall"] == {"job_id": job, "status": "running"}


def test_wait_zero_answers_at_once(wire):
    w = wire()
    w.call(1, "slow")
    job = w.next_client()["result"]["_meta"]["longcall"]["job_id"]
    _, replies = w.call(2, RESULT_TOOL, {"job_id": job, "wait_seconds": 0})
    assert "still running" in text_of(replies[0]["result"])


@pytest.mark.parametrize("wait", ["0", "soon", True, None, -5])
def test_odd_wait_values_are_tolerated(wire, wait):
    w = wire(timeout=0.1)
    fwd, _ = w.call(1, "slow")
    job = w.next_client()["result"]["_meta"]["longcall"]["job_id"]
    w.from_server(fwd["id"], {"content": []})
    _, replies = w.call(2, RESULT_TOOL, {"job_id": job, "wait_seconds": wait})
    assert replies[0]["result"] == {"content": []}


def test_wait_is_capped_at_the_timeout(wire):
    w = wire(timeout=0.1, wait=30)
    assert w.k.wait == 0.1


def test_unknown_job_is_an_error_naming_the_known_jobs(wire):
    w = wire()
    w.call(1, "slow")
    job = w.next_client()["result"]["_meta"]["longcall"]["job_id"]
    for args in ({"job_id": "job-nope"}, {}, None, {"job_id": 5}):
        _, replies = w.call(2, RESULT_TOOL, args)
        assert replies[0]["result"]["isError"] is True
        assert job in text_of(replies[0]["result"])


def test_server_error_reaches_the_model_as_an_error_result(wire):
    w = wire()
    fwd, _ = w.call(1, "slow")
    job = w.next_client()["result"]["_meta"]["longcall"]["job_id"]
    w.from_server(fwd["id"], error={"code": -32603, "message": "disk full"})
    result = w.call(2, RESULT_TOOL, {"job_id": job})[1][0]["result"]
    assert result["isError"] is True
    assert "disk full" in text_of(result) and "-32603" in text_of(result)


def test_fast_server_error_passes_through_unchanged(wire):
    w = wire(timeout=5)
    fwd, _ = w.call("a", "slow")
    out = w.from_server(fwd["id"], error={"code": -32602, "message": "bad"})
    assert out == {"jsonrpc": "2.0", "id": "a", "error": {"code": -32602, "message": "bad"}}


def test_tool_with_output_schema_gets_an_error_placeholder(wire):
    w = wire()
    w.list_tools()
    w.call(1, "typed")
    placeholder = w.next_client()["result"]
    assert placeholder["isError"] is True
    assert RESULT_TOOL in text_of(placeholder)


def test_result_tool_is_added_to_the_last_page_only(wire):
    w = wire()
    first = w.list_tools(1, {"tools": [{"name": "a"}], "nextCursor": "2"})
    assert [t["name"] for t in first["tools"]] == ["a"]
    last = w.list_tools(2, {"tools": [{"name": "b"}]})
    assert [t["name"] for t in last["tools"]] == ["b", RESULT_TOOL]
    tool = last["tools"][1]
    assert tool["annotations"]["readOnlyHint"] is True
    assert tool["inputSchema"]["required"] == ["job_id"]


def test_name_clash_adds_nothing_and_warns(wire):
    w = wire()
    result = w.list_tools(1, {"tools": [{"name": RESULT_TOOL}]})
    assert len(result["tools"]) == 1
    assert "--result-tool" in w.log.getvalue()
    # calls to that name go to the server's own tool
    fwd, replies = w.call(1, RESULT_TOOL, {"job_id": "x"})
    assert fwd is not None and replies == []
    w2 = wire(result_tool="jobs_get")
    assert w2.list_tools(1, {"tools": [{"name": RESULT_TOOL}]})["tools"][-1]["name"] == "jobs_get"


def test_server_responses_to_other_requests_are_untouched(wire):
    w = wire()
    msg = {"jsonrpc": "2.0", "id": 5, "result": {"tools": []}}
    assert w.k.to_client(msg)[0] is msg  # nobody asked tools/list with id 5 through us


def test_error_mode_cancels_and_explains(wire):
    w = wire(mode="error")
    fwd, _ = w.call(1, "slow")
    reply = w.next_client()
    assert reply["id"] == 1 and reply["result"]["isError"] is True
    assert "timed out after 0.1s" in text_of(reply["result"])
    cancel = w.server.get(timeout=2)
    assert cancel["method"] == "notifications/cancelled"
    assert cancel["params"]["requestId"] == fwd["id"]
    # a late answer is dropped, and no tool is added
    assert w.from_server(fwd["id"], {"content": []}) is None
    assert [t["name"] for t in w.list_tools()["tools"]] == ["slow", "typed"]


def test_error_mode_passes_result_tool_name_to_the_server(wire):
    w = wire(mode="error", timeout=5)
    fwd, replies = w.call(1, RESULT_TOOL)
    assert fwd is not None and replies == []


def test_per_tool_timeouts_and_off(wire):
    w = wire(timeout=0.1, tools={"quick": 0.05, "export": None})
    msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "export"}}
    assert w.k.to_server(msg) == (msg, [])  # untouched, same id
    assert w.k.timeout_for("quick") == 0.05 and w.k.timeout_for("other") == 0.1


def test_cancel_after_gives_up_on_a_background_job(wire):
    w = wire(timeout=0.05, cancel_after=0.15)
    fwd, _ = w.call(1, "slow")
    job = w.next_client()["result"]["_meta"]["longcall"]["job_id"]
    cancel = w.server.get(timeout=2)
    assert cancel["params"]["requestId"] == fwd["id"]
    result = w.call(2, RESULT_TOOL, {"job_id": job})[1][0]["result"]
    assert result["isError"] is True and "cancelled after" in text_of(result)
    assert w.from_server(fwd["id"], {"content": []}) is None


def test_cancel_after_answers_a_waiting_result_call(wire):
    w = wire(timeout=0.1, cancel_after=0.2)
    w.call(1, "slow")
    job = w.next_client()["result"]["_meta"]["longcall"]["job_id"]
    w.call(2, RESULT_TOOL, {"job_id": job})
    reply = w.next_client()
    assert reply["id"] == 2 and "cancelled after" in text_of(reply["result"])


def test_client_cancel_while_waiting_is_forwarded_with_the_proxy_id(wire):
    w = wire(timeout=5)
    fwd, _ = w.call(1, "slow")
    out, _ = w.k.to_server({"jsonrpc": "2.0", "method": "notifications/cancelled",
                            "params": {"requestId": 1, "reason": "user"}})
    assert out["params"] == {"requestId": fwd["id"], "reason": "user"}
    assert w.from_server(fwd["id"], {"content": []}) is None


def test_client_cancel_of_a_result_wait_stays_in_the_proxy(wire):
    w = wire(timeout=0.2)
    w.call(1, "slow")
    job = w.next_client()["result"]["_meta"]["longcall"]["job_id"]
    w.call(2, RESULT_TOOL, {"job_id": job})
    out, _ = w.k.to_server({"jsonrpc": "2.0", "method": "notifications/cancelled",
                            "params": {"requestId": 2}})
    assert out is None
    with pytest.raises(queue.Empty):
        w.next_client(timeout=0.4)


def test_unknown_cancel_passes_through(wire):
    w = wire()
    msg = {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 9}}
    assert w.k.to_server(msg) == (msg, [])


def test_progress_passes_while_waiting_and_is_dropped_after(wire):
    w = wire()
    fwd, _ = w.call(1, "slow", meta={"progressToken": "p1"})
    note = {"jsonrpc": "2.0", "method": "notifications/progress",
            "params": {"progressToken": "p1", "progress": 1}}
    assert w.k.to_client(note)[0] is note
    w.next_client()
    assert w.k.to_client(note)[0] is None
    other = {"jsonrpc": "2.0", "method": "notifications/progress",
             "params": {"progressToken": "p2", "progress": 1}}
    assert w.k.to_client(other)[0] is other


def test_stateless_clients_get_result_type_on_proxy_answers(wire):
    w = wire()
    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
    fwd, _ = w.call(1, "slow", meta=meta)
    assert w.next_client()["result"]["resultType"] == "complete"
    w.from_server(fwd["id"], {"content": [], "resultType": "complete"})
    _, replies = w.call(2, RESULT_TOOL, {"job_id": next(iter(w.k.jobs))}, meta=meta)
    assert replies[0]["result"] == {"content": [], "resultType": "complete"}
    # an older client fetching the same job gets no resultType
    _, replies = w.call(3, RESULT_TOOL, {"job_id": next(iter(w.k.jobs))})
    assert replies[0]["result"] == {"content": []}


def test_only_the_last_finished_jobs_are_kept(wire):
    w = wire(timeout=0.05, keep=2)
    jobs = []
    for i in range(4):
        fwd, _ = w.call(i, "slow")
        jobs.append(w.next_client()["result"]["_meta"]["longcall"]["job_id"])
        w.from_server(fwd["id"], {"content": []})
    fwd, _ = w.call(9, "slow")  # starting a new job evicts old finished ones
    running = w.next_client()["result"]["_meta"]["longcall"]["job_id"]
    assert list(w.k.jobs) == jobs[2:] + [running]


def test_other_messages_pass_through(wire):
    w = wire()
    for msg in ({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call"},
                {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "slow"}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": 4}}):
        assert w.k.to_server(msg) == (msg, [])
    req = {"jsonrpc": "2.0", "id": 1, "method": "sampling/createMessage", "params": {}}
    assert w.k.to_client(req)[0] is req


@pytest.mark.parametrize("options", [
    {"timeout": 0}, {"timeout": -1}, {"mode": "later"}, {"cancel_after": 0}, {"keep": 0},
    {"tools": {"x": 0}},
])
def test_bad_options(options):
    with pytest.raises(ValueError):
        Keeper(**options)


def test_deadline_and_answer_racing_give_the_client_one_answer(wire):
    for _ in range(30):
        w = wire(timeout=0.01)
        fwd, _ = w.call(1, "slow")
        out = w.from_server(fwd["id"], {"content": []})
        sent = []
        try:
            sent.append(w.next_client(timeout=0.05))
        except queue.Empty:
            pass
        answers = ([out] if out is not None else []) + sent
        assert len(answers) == 1
