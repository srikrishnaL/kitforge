"""AllPages (ASGI) and `allpages http` against a raw Streamable HTTP server that pages lists."""

import asyncio
import io
import json
import sys
from pathlib import Path

import pytest

httpx = pytest.importorskip("httpx")

sys.path.insert(0, str(Path(__file__).parent / "servers"))
from paged_http import make_app  # noqa: E402

from allpages.cli import build_app  # noqa: E402
from allpages.remote import AllPages, _events  # noqa: E402

HEADERS = {"accept": "application/json, text/event-stream", "mcp-session-id": "sess-1",
           "authorization": "Bearer t0k"}


def post(app, msg, headers=HEADERS, path="/mcp"):
    async def go():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            return await c.post(path, content=json.dumps(msg), headers=headers)

    return asyncio.run(go())


def reply_of(resp):
    if resp.headers["content-type"].startswith("text/event-stream"):
        msgs = [p for _, _, p in _events(resp.content) if isinstance(p, dict)]
        return [m for m in msgs if "id" in m][-1], msgs
    return resp.json(), [resp.json()]


def wrap(server, **kw):
    log = io.StringIO()
    return AllPages(server, log=log, **kw), log


@pytest.mark.parametrize("sse", [False, True])
def test_joins_every_page(sse):
    server = make_app(sse=sse)
    app, log = wrap(server)
    resp = post(app, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert resp.status_code == 200
    assert int(resp.headers["content-length"]) == len(resp.content)
    assert resp.headers["mcp-session-id"] == "sess-1"
    reply, msgs = reply_of(resp)
    assert reply["id"] == 1
    assert [t["name"] for t in reply["result"]["tools"]] == [f"tool_{i}" for i in range(7)]
    assert "nextCursor" not in reply["result"]
    assert reply["result"]["_meta"] == {"page": 0}
    assert "joined 3 pages, 7 tools" in log.getvalue()
    # Follow-ups carry the client's headers (session, credentials) and the cursor.
    follow = [(m, h) for m, h in server.seen if m["id"] != 1]
    assert [m["params"]["cursor"] for m, _ in follow] == ["c1", "c2"]
    assert all(h[b"authorization"] == b"Bearer t0k" for _, h in follow)
    if sse:  # the server's other events (and event ids) are kept
        assert msgs[0]["method"] == "notifications/message"
        assert b"id: ev-2\n" in resp.content


@pytest.mark.parametrize("method,key,count", [("prompts/list", "prompts", 5),
                                              ("resources/list", "resources", 4)])
def test_other_lists(method, key, count):
    app, _ = wrap(make_app())
    reply, _ = reply_of(post(app, {"jsonrpc": "2.0", "id": "a", "method": method}))
    assert len(reply["result"][key]) == count and reply["id"] == "a"


def test_unpaginated_reply_is_passed_through_byte_for_byte():
    server = make_app()
    app, log = wrap(server)
    direct = post(server, {"jsonrpc": "2.0", "id": 1, "method": "resources/templates/list"})
    resp = post(app, {"jsonrpc": "2.0", "id": 1, "method": "resources/templates/list"})
    assert resp.content == direct.content and log.getvalue() == ""


def test_other_requests_pass_through():
    server = make_app()
    app, _ = wrap(server)
    resp = post(app, {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                      "params": {"name": "tool_6"}})
    assert resp.json()["result"]["content"][0]["text"] == "tool_6"
    resp = post(app, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert resp.status_code == 202
    # --only: other lists are left alone
    only, _ = wrap(make_app(), methods=["prompts/list"])
    reply, _ = reply_of(post(only, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
    assert len(reply["result"]["tools"]) == 3 and reply["result"]["nextCursor"] == "c1"


def test_error_on_first_page_is_passed_on():
    app, _ = wrap(make_app())
    reply, _ = reply_of(post(app, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                             headers={"accept": "application/json"}))  # no session
    assert reply["error"]["message"] == "no session"


def test_failed_later_page_returns_pages_so_far():
    app, log = wrap(make_app(fail_page=3))
    reply, _ = reply_of(post(app, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
    assert len(reply["result"]["tools"]) == 6 and reply["result"]["nextCursor"] == "c2"
    assert "page 3 failed (bad cursor)" in log.getvalue()


def test_max_pages_keeps_cursor_and_loops_stop():
    app, _ = wrap(make_app(), max_pages=2)
    reply, _ = reply_of(post(app, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
    assert len(reply["result"]["tools"]) == 6 and reply["result"]["nextCursor"] == "c2"
    app, log = wrap(make_app(loop=True))
    reply, _ = reply_of(post(app, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
    assert "nextCursor" not in reply["result"] and "twice" in log.getvalue()


def test_repeated_items_dropped():
    app, log = wrap(make_app(dup=True))
    reply, _ = reply_of(post(app, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
    assert [t["name"] for t in reply["result"]["tools"]] == [f"tool_{i}" for i in range(7)]
    assert "2 repeated item(s) dropped" in log.getvalue()


def test_progress_token_not_sent_on_follow_ups():
    server = make_app()
    app, _ = wrap(server)
    post(app, {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
               "params": {"_meta": {"progressToken": 5, "x": 1}}})
    assert [m.get("params", {}).get("_meta") for m, _ in server.seen] == \
        [{"progressToken": 5, "x": 1}, {"x": 1}, {"x": 1}]


def test_path_limits_the_middleware():
    app, _ = wrap(make_app(), path="/mcp")
    reply, _ = reply_of(post(app, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                             path="/other"))
    assert len(reply["result"]["tools"]) == 3


@pytest.mark.parametrize("sse", [False, True])
def test_http_app_forwards_to_a_remote_server(sse):
    server = make_app(sse=sse)
    upstream = httpx.AsyncClient(transport=httpx.ASGITransport(app=server))
    app = build_app("https://mcp.example.com/mcp", client=upstream, quiet=True)
    reply, _ = reply_of(post(app, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
    assert len(reply["result"]["tools"]) == 7
    assert server.seen[-1][1][b"authorization"] == b"Bearer t0k"


def test_http_cli_rejects_a_command_and_bad_urls(capsys):
    from allpages.cli import main

    with pytest.raises(SystemExit):
        main(["http", "https://x.example/mcp", "--", "npx", "server"])
    assert "not a command after --" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["http", "ftp://x.example/mcp"])
    assert "not an http(s) URL" in capsys.readouterr().err
