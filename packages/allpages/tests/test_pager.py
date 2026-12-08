"""Pager unit tests: a fake server answers the Pager's follow-up requests in memory."""

import pytest

from allpages import Pager

TOOLS = [{"name": f"t{i}"} for i in range(7)]


def page(rid, items, key="tools", cursor=None, **extra):
    result = {key: items, **extra}
    if cursor is not None:
        result["nextCursor"] = cursor
    return {"jsonrpc": "2.0", "id": rid, "result": result}


class Harness:
    def __init__(self, **kw):
        self.sent = []
        self.pager = Pager(self.sent.append, quiet=True, **kw)

    def client(self, msg):
        return self.pager.to_server(msg)

    def server(self, msg):
        return self.pager.to_client(msg)


def test_joins_pages_into_one_reply():
    h = Harness()
    req = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert h.client(req) == (req, [])
    assert h.server(page(1, TOOLS[:3], cursor="a", ttl=60)) == (None, [])
    follow = h.sent[-1]
    assert follow["method"] == "tools/list" and follow["params"] == {"cursor": "a"}
    assert h.server(page(follow["id"], TOOLS[3:6], cursor="b")) == (None, [])
    follow2 = h.sent[-1]
    assert follow2["params"] == {"cursor": "b"} and follow2["id"] != follow["id"]
    out, back = h.server(page(follow2["id"], TOOLS[6:]))
    assert back == []
    assert out == {"jsonrpc": "2.0", "id": 1, "result": {"tools": TOOLS, "ttl": 60}}
    assert h.pager.stats["tools/list"] == (3, 7)


def test_unpaginated_reply_is_passed_on_as_is():
    h = Harness()
    h.client({"jsonrpc": "2.0", "id": "x", "method": "prompts/list"})
    reply = page("x", [{"name": "p"}], key="prompts")
    out, _ = h.server(reply)
    assert out is reply and h.sent == []


@pytest.mark.parametrize("method,key,field", [
    ("prompts/list", "prompts", "name"),
    ("resources/list", "resources", "uri"),
    ("resources/templates/list", "resourceTemplates", "uriTemplate"),
])
def test_every_list_method(method, key, field):
    h = Harness()
    items = [{field: f"v{i}"} for i in range(4)]
    h.client({"jsonrpc": "2.0", "id": 5, "method": method})
    h.server(page(5, items[:2], key=key, cursor="n"))
    out, _ = h.server(page(h.sent[-1]["id"], items[2:], key=key))
    assert out["result"][key] == items and out["id"] == 5


def test_keeps_meta_but_not_progress_token_on_follow_ups():
    h = Harness()
    meta = {"progressToken": 9, "io.modelcontextprotocol/protocolVersion": "2026-07-28"}
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": meta}})
    h.server(page(1, TOOLS[:3], cursor="a", resultType="complete"))
    assert h.sent[-1]["params"] == {
        "cursor": "a", "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}
    out, _ = h.server(page(h.sent[-1]["id"], TOOLS[3:], resultType="complete"))
    assert out["result"]["resultType"] == "complete"
    assert meta["progressToken"] == 9  # the client's own message is not changed


def test_drops_items_repeated_across_pages():
    h = Harness()
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    h.server(page(1, TOOLS[:3], cursor="a"))
    out, _ = h.server(page(h.sent[-1]["id"], TOOLS[2:5]))
    assert [t["name"] for t in out["result"]["tools"]] == ["t0", "t1", "t2", "t3", "t4"]


def test_error_on_first_page_passes_through():
    h = Harness()
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    err = {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "down"}}
    out, _ = h.server(err)
    assert out is err


def test_error_on_later_page_returns_pages_so_far_with_the_failed_cursor():
    h = Harness()
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    h.server(page(1, TOOLS[:3], cursor="a"))
    out, _ = h.server({"jsonrpc": "2.0", "id": h.sent[-1]["id"],
                       "error": {"code": -1, "message": "bad"}})
    assert out == {"jsonrpc": "2.0", "id": 1,
                   "result": {"tools": TOOLS[:3], "nextCursor": "a"}}


def test_repeated_cursor_stops_the_walk():
    h = Harness()
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    h.server(page(1, TOOLS[:3], cursor="a"))
    out, _ = h.server(page(h.sent[-1]["id"], TOOLS[3:6], cursor="a"))
    assert len(h.sent) == 1
    assert out["result"] == {"tools": TOOLS[:6]}


def test_max_pages_keeps_the_next_cursor():
    h = Harness(max_pages=2)
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    h.server(page(1, TOOLS[:3], cursor="a"))
    out, _ = h.server(page(h.sent[-1]["id"], TOOLS[3:6], cursor="b"))
    assert out["result"] == {"tools": TOOLS[:6], "nextCursor": "b"}


def test_client_that_pages_itself_still_works():
    h = Harness(max_pages=1)
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    out, _ = h.server(page(1, TOOLS[:3], cursor="a"))
    assert out["result"]["nextCursor"] == "a"
    h.client({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"cursor": "a"}})
    out, _ = h.server(page(2, TOOLS[3:]))
    assert out["result"]["tools"] == TOOLS[3:] and h.sent == []


def test_only_limits_methods():
    h = Harness(methods=["prompts/list"])
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    reply = page(1, TOOLS[:3], cursor="a")
    out, _ = h.server(reply)
    assert out is reply and h.sent == []
    with pytest.raises(ValueError):
        Pager(print, methods=["tools/call"])
    with pytest.raises(ValueError):
        Pager(print, max_pages=0)


def test_cancel_during_follow_up_cancels_our_request_and_drops_the_reply():
    h = Harness()
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    h.server(page(1, TOOLS[:3], cursor="a"))
    ours = h.sent[-1]["id"]
    cancel = {"jsonrpc": "2.0", "method": "notifications/cancelled",
              "params": {"requestId": 1, "reason": "user"}}
    out, _ = h.client(cancel)
    assert out["params"] == {"requestId": ours, "reason": "user"}
    assert cancel["params"]["requestId"] == 1
    late = page(ours, TOOLS[3:])
    assert h.server(late) == (None, [])  # never reaches the client: it never sent that id


def test_cancel_before_first_page_passes_through():
    h = Harness()
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    cancel = {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}}
    assert h.client(cancel) == (cancel, [])


def test_other_traffic_is_untouched():
    h = Harness()
    for msg in ({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"}):
        assert h.client(msg) == (msg, [])
    for msg in ({"jsonrpc": "2.0", "id": 1, "result": {"content": [], "nextCursor": "z"}},
                {"jsonrpc": "2.0", "id": 7, "method": "roots/list"},
                {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}):
        assert h.server(msg) == (msg, [])


def test_same_id_number_and_float():
    h = Harness()
    h.client({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    h.server(page(3.0, TOOLS[:3], cursor="a"))
    assert h.sent, "1 and 1.0 are the same JSON-RPC id"


def test_concurrent_walks_stay_apart():
    h = Harness()
    h.client({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    h.client({"jsonrpc": "2.0", "id": 2, "method": "prompts/list"})
    h.server(page(1, TOOLS[:3], cursor="a"))
    t_follow = h.sent[-1]["id"]
    h.server(page(2, [{"name": "p0"}], key="prompts", cursor="q"))
    p_follow = h.sent[-1]["id"]
    out_p, _ = h.server(page(p_follow, [{"name": "p1"}], key="prompts"))
    out_t, _ = h.server(page(t_follow, TOOLS[3:]))
    assert out_p["id"] == 2 and len(out_p["result"]["prompts"]) == 2
    assert out_t["id"] == 1 and out_t["result"]["tools"] == TOOLS


def test_reports_on_log(tmp_path):
    log = (tmp_path / "log.txt").open("w")
    sent = []
    p = Pager(sent.append, log=log)
    p.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    p.to_client(page(1, TOOLS[:3], cursor="a"))
    p.to_client(page(sent[-1]["id"], TOOLS[3:]))
    log.close()
    assert "tools/list: joined 2 pages, 7 tools" in (tmp_path / "log.txt").read_text()
