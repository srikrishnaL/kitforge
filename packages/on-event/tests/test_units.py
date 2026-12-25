"""Pieces: state file, routing headers, SSE parsing, occurrence clean-up."""

import json

from on_event.rpc import _sse_messages, header_value, param_headers
from on_event.runner import event_env, occurrence
from on_event.state import SEEN_LIMIT, State, subscription_key


def test_subscription_key_is_stable_and_argument_order_free():
    a = subscription_key("srv", "item.created", {"a": 1, "b": 2})
    b = subscription_key("srv", "item.created", {"b": 2, "a": 1})
    assert a == b and a.startswith("item.created-")
    assert a != subscription_key("srv", "item.created", {"a": 2})
    assert a != subscription_key("other", "item.created", {"a": 1, "b": 2})
    assert "/" not in subscription_key("s", "a/b c", {})


def test_state_round_trip_and_seen_limit(tmp_path):
    path = tmp_path / "x.json"
    st = State(path, "srv", "n", {})
    assert not st.exists
    for i in range(SEEN_LIMIT + 10):
        st.mark_seen(f"e{i}")
    st.cursor = "c9"
    st.save()
    again = State(path, "srv", "n", {})
    assert again.cursor == "c9"
    assert len(again.seen) == SEEN_LIMIT
    assert not again.is_seen("e0") and again.is_seen(f"e{SEEN_LIMIT + 9}")
    assert list(tmp_path.iterdir()) == [path]  # no temp files left
    again.reset()
    assert not path.exists()


def test_bad_state_file(tmp_path):
    path = tmp_path / "x.json"
    path.write_text("not json")
    try:
        State(path, "s", "n", {})
    except ValueError as exc:
        assert "cannot read the state file" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_param_headers():
    schema = {"properties": {
        "region": {"type": "string", "x-mcp-header": "Region"},
        "n": {"type": "integer", "x-mcp-header": "N"},
        "flag": {"type": "boolean", "x-mcp-header": "Flag"},
        "obj": {"type": "object", "x-mcp-header": "Obj"},
        "plain": {"type": "string"},
    }}
    got = param_headers(schema, {"region": "us-west1", "n": 3, "flag": True, "obj": {}, "plain": "x"})
    assert got == {"Mcp-Param-Region": "us-west1", "Mcp-Param-N": "3", "Mcp-Param-Flag": "true"}
    assert param_headers(None, {"a": 1}) == {}


def test_header_value_base64_for_non_ascii():
    assert header_value("plain") == "plain"
    assert header_value("café").startswith("=?base64?")
    assert header_value(" padded") .startswith("=?base64?")


def test_sse_parsing():
    frames = [b"event: message\n", b"data: {\"jsonrpc\":\"2.0\",\"method\":\"a\"}\n", b"\n",
              b": comment\n", b"data:{\"jsonrpc\":\"2.0\",\n", b"data: \"method\":\"b\"}\n", b"\n",
              b"data: not json\n", b"\n"]
    assert [m["method"] for m in _sse_messages(iter(frames))] == ["a", "b"]


def test_occurrence_drops_subscription_id_only():
    occ = occurrence({"eventId": "e", "_meta": {"io.modelcontextprotocol/subscriptionId": 4}})
    assert "_meta" not in occ
    occ = occurrence({"eventId": "e", "_meta": {"io.modelcontextprotocol/subscriptionId": 4, "k": 1}})
    assert occ["_meta"] == {"k": 1}


def test_event_env():
    env = event_env({"eventId": "e1", "name": "n", "timestamp": "t", "data": {"a": "é"}}, "srv")
    assert env["MCP_EVENT_ID"] == "e1"
    assert json.loads(env["MCP_EVENT_DATA"]) == {"a": "é"}
    assert env["MCP_EVENT_SERVER"] == "srv"
