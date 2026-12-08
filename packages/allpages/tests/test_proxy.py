"""allpages proxy end to end, in front of a real subprocess server that pages its lists."""

import json
import queue

import pytest


def init(p):
    reply = p.request(0, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "t", "version": "1"}})
    assert reply["result"]["serverInfo"]["name"] == "paged"
    p.send({"jsonrpc": "2.0", "method": "notifications/initialized"})


def test_client_gets_every_tool_in_one_reply(proxy):
    p = proxy()
    init(p)
    reply = p.request(1, "tools/list")
    assert reply["id"] == 1
    assert [t["name"] for t in reply["result"]["tools"]] == [f"tool_{i}" for i in range(7)]
    assert "nextCursor" not in reply["result"]
    assert reply["result"]["_meta"] == {"page": 0}
    # Tools from the last page are callable.
    call = p.request(2, "tools/call", {"name": "tool_6", "arguments": {}})
    assert call["result"]["content"][0]["text"] == "tool_6"
    assert "tools/list: joined 3 pages, 7 tools" in p.close()


@pytest.mark.parametrize("method,key,count", [
    ("prompts/list", "prompts", 5), ("resources/list", "resources", 4),
    ("resources/templates/list", "resourceTemplates", 1)])
def test_other_lists(proxy, method, key, count):
    p = proxy()
    init(p)
    assert len(p.request(1, method)["result"][key]) == count


def test_large_server(proxy):
    p = proxy(env={"TOOLS": "450", "PAGE": "50"})
    init(p)
    assert len(p.request("a", "tools/list")["result"]["tools"]) == 450


def test_quiet_and_only(proxy):
    p = proxy(["--quiet", "--only", "prompts/list"])
    init(p)
    assert p.request(1, "tools/list")["result"]["nextCursor"] == "c1"
    assert len(p.request(2, "prompts/list")["result"]["prompts"]) == 5
    assert p.close() == ""


def test_failing_later_page(proxy):
    p = proxy(env={"FAIL_PAGE": "2"})
    init(p)
    reply = p.request(1, "tools/list")
    assert len(reply["result"]["tools"]) == 3 and reply["result"]["nextCursor"] == "c1"
    assert "page 2 failed (bad cursor)" in p.close()


def test_server_that_loops(proxy):
    p = proxy(env={"LOOP": "1"})
    init(p)
    reply = p.request(1, "tools/list")
    assert len(reply["result"]["tools"]) == 6  # page 0 and page 1, then the cursor repeats
    assert "sent cursor 'c1' twice" in p.close()


def test_other_requests_flow_while_a_page_is_slow(proxy, tmp_path):
    p = proxy(env={"SLOW_PAGE": "2"})
    init(p)
    p.send({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    p.send({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    first = p.recv()
    second = p.recv()
    # The server answers in order, so ping comes back once page 2 is done; both arrive and
    # the list reply is still whole.
    replies = {first["id"]: first, second["id"]: second}
    assert len(replies[1]["result"]["tools"]) == 7 and replies[2]["result"] == {}


def test_cancel_reaches_the_follow_up(proxy, tmp_path):
    log = tmp_path / "server.log"
    p = proxy(env={"SLOW_PAGE": "2", "LOG": str(log)})
    init(p)
    p.send({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    import time

    time.sleep(0.8)  # page 1 answered, page 2 is sleeping in the server
    p.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}})
    p.send({"jsonrpc": "2.0", "id": 9, "method": "ping"})
    assert p.recv()["id"] == 9
    with pytest.raises(queue.Empty):
        p.recv(timeout=2.5)  # the cancelled page's late reply is not passed on
    p.close()
    seen = [json.loads(line) for line in log.read_text().splitlines()]
    cancel = [m for m in seen if m.get("method") == "notifications/cancelled"][0]
    follow_ids = [m["id"] for m in seen if m.get("method") == "tools/list" and m["id"] != 1]
    assert cancel["params"]["requestId"] in follow_ids
