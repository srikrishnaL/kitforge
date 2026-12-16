"""ToolCap (ASGI) and `toolcap http` against a raw Streamable HTTP server with big results."""

import asyncio
import io
import json
import sys
from pathlib import Path

import pytest

httpx = pytest.importorskip("httpx")

sys.path.insert(0, str(Path(__file__).parent / "servers"))
from big_http import make_app  # noqa: E402

from toolcap.cli import build_app, main  # noqa: E402
from toolcap.remote import MAX_SESSIONS, ToolCap  # noqa: E402

HEADERS = {"accept": "application/json, text/event-stream", "mcp-session-id": "sess-1",
           "authorization": "Bearer t0k"}


class Client:
    def __init__(self, app, headers=HEADERS):
        self.app = app
        self.headers = dict(headers)
        self.next_id = 0
        self.last = None

    def post(self, msg, path="/mcp"):
        async def go():
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
                return await c.post(path, content=json.dumps(msg), headers=self.headers)

        self.last = asyncio.run(go())
        return self.last

    def send(self, method, params=None):
        self.next_id += 1
        resp = self.post({"jsonrpc": "2.0", "id": self.next_id, "method": method,
                          "params": params or {}})
        assert resp.status_code == 200, resp.text
        reply = reply_of(resp)
        assert reply["id"] == self.next_id
        return reply.get("result", reply)

    def call(self, name, **args):
        return self.send("tools/call", {"name": name, "arguments": args})


def events(resp):
    out = []
    for block in resp.content.split(b"\n\n"):
        data = [ln[5:].strip() for ln in block.split(b"\n") if ln.startswith(b"data:")]
        if data:
            out.append(json.loads(b"\n".join(data)))
    return out


def reply_of(resp):
    if resp.headers["content-type"].startswith("text/event-stream"):
        return [m for m in events(resp) if "id" in m and "method" not in m][-1]
    return resp.json()


def text(result):
    return result["content"][-1]["text"]


def wrap(server, **kw):
    log = io.StringIO()
    return ToolCap(server, log=log, **kw), log


@pytest.mark.parametrize("sse", [False, True], ids=["json", "sse"])
def test_pages_come_from_memory(sse):
    server = make_app(sse=sse)
    app, log = wrap(server, max_tokens=1000)
    c = Client(app)
    tools = {t["name"]: t for t in c.send("tools/list")["tools"]}
    assert tools["rows"]["inputSchema"]["properties"]["cursor"]["type"] == "string"
    assert "next_cursor" in tools["rows"]["description"]
    assert "outputSchema" not in tools["rows"]
    assert tools["own"]["inputSchema"]["properties"] == {"cursor": {"type": "string"}}

    first = c.call("rows", n=100)
    assert "structuredContent" not in first
    doc = json.loads(text(first))
    assert doc["page"]["total"] == 100 and doc["items"][0]["id"] == 0
    if sse:  # the server's notification and event ids are kept
        assert c.last.content.count(b"id: ev-") == 2
        assert events(c.last)[0]["method"] == "notifications/message"
    else:
        assert int(c.last.headers["content-length"]) == len(c.last.content)
    seen, cursor = len(doc["items"]), doc["page"]["next_cursor"]
    while cursor:
        doc = json.loads(text(c.call("rows", n=100, cursor=cursor)))
        assert doc["items"][0]["id"] == seen
        seen += len(doc["items"])
        cursor = doc["page"]["next_cursor"]
    assert seen == 100
    assert server.state["calls"] == 1  # every later page came from the proxy
    assert "rows: result of about" in log.getvalue()
    assert all("cursor" not in (m.get("params") or {}).get("arguments", {})
               for m in server.seen)


def test_small_results_and_other_requests_pass_through_byte_for_byte():
    server = make_app()
    app, log = wrap(server, max_tokens=1000)
    direct = Client(server).post({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                  "params": {"name": "calls", "arguments": {"a": 1}}})
    via = Client(app).post({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                            "params": {"name": "calls", "arguments": {"a": 1}}})
    assert json.loads(via.content)["result"]["content"][0]["text"] == \
        '{"calls": 2, "args": {"a": 1}}'
    assert json.loads(direct.content)["result"]["content"][0]["text"] == \
        '{"calls": 1, "args": {"a": 1}}'
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    assert Client(app).post(init).content == Client(server).post(init).content
    assert log.getvalue() == ""


def test_long_result_of_an_unlisted_tool_is_trimmed():
    server = make_app()
    app, _ = wrap(server, max_tokens=1000)
    out = text(Client(app).call("log"))  # no tools/list first: no cursor parameter to offer
    assert len(out) < 300 * 49 and "line 0:" in out


def test_trim_and_per_tool_budgets():
    app, _ = wrap(make_app(), max_tokens=1000, trim=True, tools={"log": None})
    c = Client(app)
    tools = {t["name"]: t for t in c.send("tools/list")["tools"]}
    assert "cursor" not in tools["rows"]["inputSchema"]["properties"]
    assert tools["log"] == {"name": "log", "inputSchema": {"type": "object"}}  # untouched
    assert len(text(c.call("log"))) > 300 * 40
    assert "next_cursor" not in text(c.call("rows", n=100))


def test_sessions_do_not_share_pages():
    server = make_app()
    app, _ = wrap(server, max_tokens=1000)
    a = Client(app)
    a.send("tools/list")
    cursor = json.loads(text(a.call("rows", n=100)))["page"]["next_cursor"]
    b = Client(app, dict(HEADERS, **{"mcp-session-id": "sess-2"}))
    b.send("tools/list")
    b.call("rows", n=100, cursor=cursor)  # not in sess-2's memory: the server runs it again
    assert server.state["calls"] == 2
    assert len(app._sessions) == 2
    assert MAX_SESSIONS >= 2


def test_later_page_from_memory_gets_result_type_on_new_protocol():
    app, _ = wrap(make_app(), max_tokens=1000)
    c = Client(app, dict(HEADERS, **{"mcp-protocol-version": "2026-07-28"}))
    c.send("tools/list")
    cursor = json.loads(text(c.call("rows", n=100)))["page"]["next_cursor"]
    second = c.call("rows", n=100, cursor=cursor)
    assert second["resultType"] == "complete"
    assert c.last.headers["mcp-session-id"] == "sess-1"


def test_bad_cursor_is_a_tool_error():
    app, _ = wrap(make_app(), max_tokens=1000)
    c = Client(app)
    c.send("tools/list")
    result = c.call("rows", n=100, cursor="nonsense")
    assert result["isError"] is True


def test_server_errors_and_other_paths_pass_through():
    app, _ = wrap(make_app(), max_tokens=1000, path="/mcp")
    c = Client(app)
    c.send("tools/list")
    reply = c.send("tools/call", {"name": "fail", "arguments": {}})
    assert reply["error"]["message"] == "no such tool"
    other = c.post({"jsonrpc": "2.0", "id": 9, "method": "tools/list"}, path="/other")
    assert "cursor" not in json.loads(other.content)["result"]["tools"][0]["inputSchema"].get(
        "properties", {})


def test_build_app_forwards_to_the_upstream_url():
    server = make_app(sse=True)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=server))
    app = build_app("http://upstream.test/mcp", max_tokens=1000, client=client, quiet=True)
    c = Client(app)
    c.send("tools/list")
    doc = json.loads(text(c.call("rows", n=100)))
    assert doc["page"]["next_cursor"]


def test_cli_rejects_a_command_and_bad_urls(capsys):
    with pytest.raises(SystemExit):
        main(["http", "http://x/mcp", "--", "npx", "server"])
    with pytest.raises(SystemExit):
        main(["http", "ftp://x/mcp"])
    with pytest.raises(SystemExit):
        main(["http", "http://x/mcp", "--tool", "rows=lots"])
    assert "not a number" in capsys.readouterr().err
