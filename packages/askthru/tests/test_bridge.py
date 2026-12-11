"""The bridge's hooks, message by message, for both ways a server can ask."""

import time

import pytest

from askthru import Bridge, client_modes
from askthru.bridge import CAPS_META, PROTOCOL_META

FORM = {"type": "object", "properties": {"email": {"type": "string"}}, "required": ["email"]}
MODERN = {PROTOCOL_META: "2026-07-28"}


def init(caps):
    return {"jsonrpc": "2.0", "id": 0, "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": caps,
                       "clientInfo": {"name": "c", "version": "1"}}}


def call(cid, name, args=None, meta=None):
    params = {"name": name, "arguments": args or {}}
    if meta is not None:
        params["_meta"] = meta
    return {"jsonrpc": "2.0", "id": cid, "method": "tools/call", "params": params}


def answer(cid, qid, meta=None, **args):
    return call(cid, "askthru_answer", dict(question_id=qid, **args), meta)


def elicit(sid, message="Email?", schema=FORM, **extra):
    params = dict(message=message, requestedSchema=schema, **extra)
    return {"jsonrpc": "2.0", "id": sid, "method": "elicitation/create", "params": params}


def text(msg):
    return msg["result"]["content"][0]["text"]


def qids(msg):
    return [q["question_id"] for q in msg["result"]["_meta"]["askthru"]["questions"]]


@pytest.fixture
def bridge():
    b = Bridge(quiet=True)
    yield b
    b.close()


def session(b, caps=None):
    out, back = b.to_server(init(caps or {}))
    assert back == []
    return out


def test_client_modes():
    assert client_modes(None) == set()
    assert client_modes({"elicitation": {}}) == {"form"}  # the 2025-06-18 shape
    assert client_modes({"elicitation": {"url": {}}}) == {"url"}
    assert client_modes({"elicitation": {"form": {}, "url": {}}}) == {"form", "url"}


def test_initialize_claims_elicitation_for_a_client_without_it(bridge):
    out = session(bridge, {"roots": {}})
    assert out["params"]["capabilities"] == {"roots": {}, "elicitation": {"form": {}, "url": {}}}
    assert bridge.session_modes == {"form", "url"}


def test_a_client_that_can_answer_is_left_alone(bridge):
    msg = init({"elicitation": {"form": {}, "url": {}}})
    assert bridge.to_server(msg) == (msg, [])
    out, _ = bridge.to_server(call(1, "signup"))
    question = elicit(5)
    assert bridge.to_client(question) == (question, [])
    listing = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "signup"}]}}
    bridge.to_server({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert bridge.to_client(listing) == (listing, [])  # no answer tool added


def test_only_the_missing_mode_is_bridged(bridge):
    out = session(bridge, {"elicitation": {"form": {}}})
    assert out["params"]["capabilities"]["elicitation"] == {"form": {}, "url": {}}
    bridge.to_server(call(1, "login"))
    form = elicit(5)
    assert bridge.to_client(form) == (form, [])
    reply, back = bridge.to_client(elicit(6, "Sign in", None, mode="url",
                                          url="https://example.com/auth", elicitationId="e1"))
    assert back == [] and reply["id"] == 1
    assert "https://example.com/auth" in text(reply) and "don't open it yourself" in text(reply)


def test_always_relays_even_when_the_client_claims_support():
    b = Bridge(quiet=True, always=True)
    out, _ = b.to_server(init({"elicitation": {"form": {}, "url": {}}}))
    assert b.session_modes == {"form", "url"}
    b.to_server(call(1, "signup"))
    reply, _ = b.to_client(elicit(5))
    assert reply["id"] == 1 and "askthru_answer" in text(reply)
    b.close()


def test_session_question_round_trip(bridge):
    session(bridge)
    out, back = bridge.to_server(call(7, "signup", {"name": "ann"}))
    assert back == [] and out["id"] == "askthru-1" and out["params"]["arguments"] == {"name": "ann"}

    reply, back = bridge.to_client(elicit(50, "Which email should ann use?"))
    assert back == [] and reply["id"] == 7 and "isError" not in reply["result"]
    assert "Which email should ann use?" in text(reply)
    assert "- email (string, required)" in text(reply)
    qid = qids(reply)[0]
    assert qid in text(reply)

    # a bad answer stays with the model; nothing reaches the server
    out, back = bridge.to_server(answer(8, qid, content={}))
    assert out is None and back[0]["id"] == 8 and back[0]["result"]["isError"]
    assert "missing required field email" in text(back[0]) and qid in bridge.questions

    out, back = bridge.to_server(answer(9, qid, content={"email": "a@b.co"}))
    assert back == []
    assert out == {"jsonrpc": "2.0", "id": 50,
                   "result": {"action": "accept", "content": {"email": "a@b.co"}}}

    # the tool's own result goes to the answer call
    final = {"jsonrpc": "2.0", "id": "askthru-1",
             "result": {"content": [{"type": "text", "text": "done"}]}}
    reply, _ = bridge.to_client(final)
    assert reply == dict(final, id=9)
    assert bridge.calls == {} and bridge.by_client == {}

    # asking again for an answered question returns the same result
    out, back = bridge.to_server(answer(10, qid, content={"email": "x@y.z"}))
    assert out is None and back[0]["id"] == 10 and text(back[0]) == "done"


def test_decline_and_cancel_send_no_content(bridge):
    session(bridge)
    bridge.to_server(call(1, "delete"))
    reply, _ = bridge.to_client(elicit(5, "Delete x?", {"type": "object", "properties": {}}))
    assert "\"decline\" if they don't" in text(reply)
    out, _ = bridge.to_server(answer(2, qids(reply)[0], action="Decline", content={"x": 1}))
    assert out["result"] == {"action": "decline"}


def test_unknown_action_keeps_the_question_open(bridge):
    session(bridge)
    bridge.to_server(call(1, "delete"))
    reply, _ = bridge.to_client(elicit(5))
    out, back = bridge.to_server(answer(2, qids(reply)[0], action="maybe"))
    assert out is None and "action must be one of accept, decline, cancel" in text(back[0])
    assert qids(reply)[0] in bridge.questions


def test_unknown_question(bridge):
    session(bridge)
    out, back = bridge.to_server(answer(3, "q-nope"))
    assert out is None and back[0]["result"]["isError"]
    assert "no open question 'q-nope'" in text(back[0])


def test_a_question_outside_any_tool_call_is_cancelled(bridge):
    session(bridge)
    out, back = bridge.to_client(elicit(5))
    assert out is None
    assert back == [{"jsonrpc": "2.0", "id": 5, "result": {"action": "cancel"}}]


def test_the_oldest_waiting_call_gets_the_question(bridge):
    session(bridge)
    bridge.to_server(call(1, "first"))
    time.sleep(0.01)
    bridge.to_server(call(2, "second"))
    reply, _ = bridge.to_client(elicit(5))
    assert reply["id"] == 1
    reply, _ = bridge.to_client(elicit(6))
    assert reply["id"] == 2  # the first call is no longer waiting


def test_a_second_question_goes_to_the_answer_call(bridge):
    session(bridge)
    bridge.to_server(call(1, "wizard"))
    first, _ = bridge.to_client(elicit(5, "Step 1"))
    out, _ = bridge.to_server(answer(2, qids(first)[0], content={"email": "a@b.co"}))
    second, _ = bridge.to_client(elicit(6, "Step 2"))
    assert second["id"] == 2 and "Step 2" in text(second)
    out, _ = bridge.to_server(answer(3, qids(second)[0], content={"email": "c@d.ef"}))
    assert out["id"] == 6
    reply, _ = bridge.to_client({"jsonrpc": "2.0", "id": "askthru-1",
                                 "result": {"content": [{"type": "text", "text": "ok"}]}})
    assert reply["id"] == 3


def test_tools_with_an_output_schema_get_the_question_as_an_error_result(bridge):
    session(bridge)
    bridge.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    bridge.to_client({"jsonrpc": "2.0", "id": 1, "result": {"tools": [
        {"name": "typed", "inputSchema": {"type": "object"}, "outputSchema": {"type": "object"}}]}})
    bridge.to_server(call(2, "typed"))
    reply, _ = bridge.to_client(elicit(5))
    assert reply["result"]["isError"] is True and "waiting for the user" in text(reply)


def test_tool_list_gets_the_answer_tool_once(bridge):
    session(bridge)
    bridge.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    reply, _ = bridge.to_client({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "a"}]}})
    names = [t["name"] for t in reply["result"]["tools"]]
    assert names == ["a", "askthru_answer"]
    # not on a page that has more pages after it
    bridge.to_server({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    page = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "a"}], "nextCursor": "2"}}
    assert bridge.to_client(page) == (page, [])


def test_a_server_tool_with_the_same_name_wins(bridge):
    session(bridge)
    bridge.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    listing = {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "askthru_answer"}]}}
    assert bridge.to_client(listing) == (listing, [])
    msg = call(2, "askthru_answer", {"question_id": "q"})
    out, back = bridge.to_server(msg)
    assert back == [] and out["params"] == msg["params"]  # goes to the server's own tool


def test_client_cancel_is_renamed_and_the_result_is_kept(bridge):
    session(bridge)
    bridge.to_server(call(1, "wizard"))
    reply, _ = bridge.to_client(elicit(5))
    qid = qids(reply)[0]
    bridge.to_server(answer(2, qid, content={"email": "a@b.co"}))
    out, back = bridge.to_server({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                  "params": {"requestId": 2, "reason": "timeout"}})
    assert out["params"]["requestId"] == "askthru-1"
    final = {"jsonrpc": "2.0", "id": "askthru-1",
             "result": {"content": [{"type": "text", "text": "late"}]}}
    assert bridge.to_client(final) == (None, [])
    out, back = bridge.to_server(answer(3, qid))
    assert text(back[0]) == "late" and back[0]["id"] == 3


def test_an_answer_call_that_gave_up_can_wait_again(bridge):
    session(bridge)
    bridge.to_server(call(1, "wizard"))
    reply, _ = bridge.to_client(elicit(5))
    qid = qids(reply)[0]
    bridge.to_server(answer(2, qid, content={"email": "a@b.co"}))
    bridge.to_server({"jsonrpc": "2.0", "method": "notifications/cancelled",
                      "params": {"requestId": 2}})
    out, back = bridge.to_server(answer(3, qid))
    assert out is None and back == []  # waits for the result
    reply, _ = bridge.to_client({"jsonrpc": "2.0", "id": "askthru-1",
                                 "result": {"content": [{"type": "text", "text": "ok"}]}})
    assert reply["id"] == 3


def test_unanswered_questions_expire_with_cancel():
    sent = []
    b = Bridge(quiet=True, expire=0.05, send_server=sent.append)
    b.to_server(init({}))
    b.to_server(call(1, "wizard"))
    reply, _ = b.to_client(elicit(5))
    time.sleep(0.3)
    assert sent == [{"jsonrpc": "2.0", "id": 5, "result": {"action": "cancel"}}]
    assert b.questions == {}
    out, back = b.to_server(answer(2, qids(reply)[0], content={"email": "a@b.co"}))
    assert out is None and "no open question" in text(back[0])
    b.close()


def test_server_errors_pass_through_to_the_answer_call(bridge):
    session(bridge)
    bridge.to_server(call(1, "wizard"))
    reply, _ = bridge.to_client(elicit(5))
    bridge.to_server(answer(2, qids(reply)[0], content={"email": "a@b.co"}))
    err = {"jsonrpc": "2.0", "id": "askthru-1", "error": {"code": -32603, "message": "boom"}}
    assert bridge.to_client(err) == (dict(err, id=2), [])


def test_other_traffic_is_untouched(bridge):
    session(bridge)
    for msg in ({"jsonrpc": "2.0", "id": 9, "method": "ping"},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 9, "method": "resources/list"}):
        assert bridge.to_server(msg) == (msg, [])
    for msg in ({"jsonrpc": "2.0", "id": 9, "result": {}},
                {"jsonrpc": "2.0", "method": "notifications/progress", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "sampling/createMessage", "params": {}}):
        assert bridge.to_client(msg) == (msg, [])


# -- 2026-07-28: input_required --------------------------------------------------------


def modern(caps=None):
    meta = dict(MODERN)
    if caps is not None:
        meta[CAPS_META] = caps
    return meta


def input_required(pid, requests, state="s1"):
    result = {"resultType": "input_required", "inputRequests": requests}
    if state is not None:
        result["requestState"] = state
    return {"jsonrpc": "2.0", "id": pid, "result": result}


def form_request(message="Email?"):
    return {"method": "elicitation/create",
            "params": {"mode": "form", "message": message, "requestedSchema": FORM}}


def test_modern_call_claims_elicitation_per_request(bridge):
    out, _ = bridge.to_server(call(1, "signup", {"n": 1}, modern({"roots": {}})))
    caps = out["params"]["_meta"][CAPS_META]
    assert caps == {"roots": {}, "elicitation": {"form": {}, "url": {}}}
    assert out["params"]["_meta"][PROTOCOL_META] == "2026-07-28"


def test_modern_round_trip_retries_with_the_answers(bridge):
    bridge.to_server(call(1, "signup", {"n": 1}, modern({})))
    reply, _ = bridge.to_client(input_required("askthru-1", {"k1": form_request()}))
    assert reply["id"] == 1 and reply["result"]["resultType"] == "complete"
    qid = qids(reply)[0]
    out, back = bridge.to_server(answer(2, qid, MODERN, content={"email": "a@b.co"}))
    assert back == []
    assert out["id"] == "askthru-2" and out["method"] == "tools/call"
    params = out["params"]
    assert params["name"] == "signup" and params["arguments"] == {"n": 1}
    assert params["inputResponses"] == {"k1": {"action": "accept",
                                               "content": {"email": "a@b.co"}}}
    assert params["requestState"] == "s1"
    assert params["_meta"][CAPS_META]["elicitation"] == {"form": {}, "url": {}}
    final = {"jsonrpc": "2.0", "id": "askthru-2",
             "result": {"content": [{"type": "text", "text": "ok"}], "resultType": "complete"}}
    reply, _ = bridge.to_client(final)
    assert reply == dict(final, id=2)


def test_modern_round_with_two_questions_waits_for_both(bridge):
    bridge.to_server(call(1, "setup", None, modern({})))
    reply, _ = bridge.to_client(input_required("askthru-1", {
        "a": form_request("First?"), "b": form_request("Second?")}, state=None))
    first, second = qids(reply)
    assert "2 questions" in text(reply) and "First?" in text(reply) and "Second?" in text(reply)
    out, back = bridge.to_server(answer(2, second, MODERN, action="decline"))
    assert out is None and f"also needs answers to {first}" in text(back[0])
    out, back = bridge.to_server(answer(3, first, MODERN, content={"email": "a@b.co"}))
    assert out["params"]["inputResponses"] == {
        "a": {"action": "accept", "content": {"email": "a@b.co"}}, "b": {"action": "decline"}}
    assert "requestState" not in out["params"]


def test_modern_mixed_requests_pass_through(bridge):
    bridge.to_server(call(1, "x", None, modern({"sampling": {}})))
    ir = input_required("askthru-1", {"a": form_request(),
                                      "b": {"method": "sampling/createMessage", "params": {}}})
    reply, _ = bridge.to_client(ir)
    assert reply["id"] == 1 and reply["result"]["resultType"] == "input_required"
    assert bridge.questions == {}


def test_modern_client_with_elicitation_is_left_alone(bridge):
    caps = {"elicitation": {"form": {}, "url": {}}}
    msg = call(1, "x", None, modern(caps))
    out, _ = bridge.to_server(msg)
    assert out["params"] == msg["params"]
    ir = input_required(out["id"], {"a": form_request()})
    reply, _ = bridge.to_client(ir)
    assert reply["result"]["resultType"] == "input_required"


def test_modern_tool_list_gets_the_answer_tool(bridge):
    out, _ = bridge.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                               "params": {"_meta": modern({})}})
    assert out["params"]["_meta"][CAPS_META]["elicitation"]
    reply, _ = bridge.to_client({"jsonrpc": "2.0", "id": 1,
                                 "result": {"tools": [], "resultType": "complete"}})
    assert [t["name"] for t in reply["result"]["tools"]] == ["askthru_answer"]


def test_modern_round_expires_quietly():
    sent = []
    b = Bridge(quiet=True, expire=0.05, send_server=sent.append)
    b.to_server(call(1, "x", None, modern({})))
    reply, _ = b.to_client(input_required("askthru-1", {"a": form_request(),
                                                        "b": form_request()}))
    time.sleep(0.3)
    assert b.questions == {} and sent == []
    out, back = b.to_server(answer(2, qids(reply)[0], MODERN))
    assert "no open question" in text(back[0])
    b.close()


def test_options_are_checked():
    with pytest.raises(ValueError):
        Bridge(expire=0)
    with pytest.raises(ValueError):
        Bridge(keep=0)
