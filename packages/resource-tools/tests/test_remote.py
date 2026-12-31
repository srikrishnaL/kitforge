"""resource_tools.remote.RemoteResourceTools around a fake Streamable HTTP server (an ASGI app),
driven directly over ASGI: no sockets, no dependencies."""

import asyncio
import json

import pytest

from resource_tools.remote import RemoteResourceTools

from servers_data import RESOURCES, TEMPLATES

STATELESS = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}


class FakeServer:
    """Answers JSON-RPC POSTs as JSON or SSE; records every request it gets."""

    def __init__(self, sse=False, tools=True, prompts=True, status=200):
        self.sse = sse
        self.caps = {"resources": {}}
        if tools:
            self.caps["tools"] = {}
        if prompts:
            self.caps["prompts"] = {}
        self.status = status
        self.seen = []  # (method, headers, body)

    def answer(self, msg):
        method, params, rid = msg.get("method"), msg.get("params") or {}, msg.get("id")
        if method in ("initialize", "server/discover"):
            return {"capabilities": self.caps, "serverInfo": {"name": "docs", "version": "1"}}
        if method == "tools/list" and "tools" in self.caps:
            return {"tools": [{"name": "search", "inputSchema": {"type": "object"}}]}
        if method == "tools/call":
            return {"content": [{"type": "text", "text": "server:" + params.get("name", "")}]}
        if method == "resources/list":
            return {"resources": RESOURCES}
        if method == "resources/templates/list":
            return {"resourceTemplates": TEMPLATES}
        if method == "resources/read":
            if params.get("uri") == "docs://guide/intro":
                return {"contents": [{"uri": "docs://guide/intro", "text": "# Intro"}]}
            return {"_error": {"code": -32002, "message": f"Resource not found: {params['uri']}"}}
        if method == "prompts/get":
            return {"messages": [{"role": "user", "content": {
                "type": "text", "text": f"Review {params['arguments']['path']}."}}]}
        return {"_error": {"code": -32601, "message": "Method not found"}}

    async def __call__(self, scope, receive, send):
        body = b""
        while True:
            m = await receive()
            body += m.get("body", b"")
            if not m.get("more_body"):
                break
        msg = json.loads(body)
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        self.seen.append((msg.get("method"), headers, msg))
        if self.status != 200:
            await send({"type": "http.response.start", "status": self.status, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        res = self.answer(msg)
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        if "_error" in res:
            reply["error"] = res["_error"]
        else:
            reply["result"] = res
        data = json.dumps(reply).encode()
        if self.sse:
            note = json.dumps({"jsonrpc": "2.0", "method": "notifications/message",
                               "params": {"level": "info", "data": "hi"}}).encode()
            out = b"event: message\ndata: " + note + b"\n\nevent: message\ndata: " + data + b"\n\n"
            ctype = b"text/event-stream"
        else:
            out, ctype = data, b"application/json"
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", ctype), (b"mcp-session-id", b"s1")]})
        await send({"type": "http.response.body", "body": out})


def post(app, msg, headers=None):
    """POST ``msg`` to ``app`` at /mcp; returns (status, headers, JSON-RPC messages)."""
    return asyncio.run(asyncio.wait_for(apost(app, msg, headers), 10))


async def apost(app, msg, headers=None):
    body = json.dumps(msg).encode()
    hdrs = [(b"content-type", b"application/json"),
            (b"accept", b"application/json, text/event-stream"),
            (b"content-length", str(len(body)).encode())]
    hdrs += [(k.encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {"type": "http", "method": "POST", "path": "/mcp", "raw_path": b"/mcp",
             "headers": hdrs, "query_string": b""}
    sent = []
    done = False

    async def receive():
        nonlocal done
        if not done:
            done = True
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.sleep(3600)

    async def send(m):
        sent.append(m)

    await app(scope, receive, send)
    start = sent[0]
    data = b"".join(m.get("body", b"") for m in sent[1:])
    rh = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    if rh.get("content-type", "").startswith("text/event-stream"):
        msgs = [json.loads(ln[6:]) for ln in data.decode().splitlines() if ln.startswith("data: ")]
    else:
        msgs = [json.loads(data)] if data else []
        if "content-length" in rh:
            assert int(rh["content-length"]) == len(data)
    return start["status"], rh, msgs


def rpc(rid, method, params=None):
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}


def tools_call(rid, name, arguments=None, meta=None):
    params = {"name": name, "arguments": arguments or {}}
    if meta:
        params["_meta"] = meta
    return rpc(rid, "tools/call", params)


def reply(msgs):
    return [m for m in msgs if "method" not in m][0]


def text(msg):
    return "\n".join(b["text"] for b in msg["result"]["content"] if b["type"] == "text")


INIT = rpc(0, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                             "clientInfo": {"name": "t", "version": "1"}})


@pytest.mark.parametrize("sse", [False, True], ids=["json", "sse"])
def test_tool_list_gets_the_added_tools(sse):
    server = FakeServer(sse=sse)
    app = RemoteResourceTools(server, quiet=True)
    post(app, INIT)
    status, headers, msgs = post(app, rpc(1, "tools/list"))
    assert status == 200 and headers["mcp-session-id"] == "s1"
    assert [t["name"] for t in reply(msgs)["result"]["tools"]] == [
        "search", "list_resources", "read_resource", "list_prompts", "get_prompt"]
    assert reply(msgs)["id"] == 1
    if sse:  # other events on the stream are passed on
        assert msgs[0]["method"] == "notifications/message"


@pytest.mark.parametrize("sse", [False, True], ids=["json", "sse"])
def test_read_resource_asks_the_server_with_the_clients_headers(sse):
    server = FakeServer(sse=sse)
    app = RemoteResourceTools(server, quiet=True)
    post(app, INIT)
    _, _, msgs = post(app, tools_call(7, "read_resource", {"uri": "docs://guide/intro"}),
                      headers={"mcp-session-id": "s1", "authorization": "Bearer t"})
    assert reply(msgs)["id"] == 7 and text(reply(msgs)) == "# Intro"
    method, headers, body = server.seen[-1]
    assert method == "resources/read" and body["params"] == {"uri": "docs://guide/intro"}
    assert headers["mcp-session-id"] == "s1" and headers["authorization"] == "Bearer t"
    assert int(headers["content-length"]) == len(json.dumps(body, separators=(",", ":")))


def test_max_chars_pages_long_text_and_offset_stays_local():
    server = FakeServer()
    app = RemoteResourceTools(server, quiet=True, max_chars=3)
    post(app, INIT)
    _, _, msgs = post(app, tools_call(8, "read_resource", {"uri": "docs://guide/intro",
                                                           "offset": 3}))
    assert text(reply(msgs)) == "ntr\n\n[characters 3-6 of 7. For the rest call " \
        'read_resource with uri "docs://guide/intro" and offset 6.]'
    assert server.seen[-1][2]["params"] == {"uri": "docs://guide/intro"}


def test_list_resources_sends_two_requests():
    server = FakeServer()
    app = RemoteResourceTools(server, quiet=True)
    _, _, msgs = post(app, tools_call(1, "list_resources"))
    out = text(reply(msgs))
    assert out.startswith("3 resources:") and "docs://guide/{topic}" in out
    assert [s[0] for s in server.seen] == ["resources/list", "resources/templates/list"]


def test_server_errors_become_tool_errors():
    app = RemoteResourceTools(FakeServer(), quiet=True)
    _, _, msgs = post(app, tools_call(1, "read_resource", {"uri": "docs://nope"}))
    assert reply(msgs)["result"]["isError"] is True
    assert "Resource not found: docs://nope" in text(reply(msgs))


def test_http_failure_becomes_a_tool_error():
    app = RemoteResourceTools(FakeServer(status=401), quiet=True)
    _, _, msgs = post(app, tools_call(1, "read_resource", {"uri": "docs://guide/intro"}))
    assert reply(msgs)["result"]["isError"] is True and "HTTP 401" in text(reply(msgs))


def test_bad_arguments_are_answered_without_the_server():
    server = FakeServer()
    app = RemoteResourceTools(server, quiet=True)
    _, _, msgs = post(app, tools_call(1, "read_resource", {}))
    assert reply(msgs)["result"]["isError"] is True and "uri is required" in text(reply(msgs))
    assert server.seen == []


def test_the_servers_own_tools_pass_through():
    server = FakeServer(sse=True)
    app = RemoteResourceTools(server, quiet=True)
    _, _, msgs = post(app, tools_call(3, "search"))
    assert text(reply(msgs)) == "server:search"
    assert [s[0] for s in server.seen] == ["tools/call"]


def test_server_without_tools_gets_a_tools_capability_and_our_list():
    server = FakeServer(tools=False)
    app = RemoteResourceTools(server, quiet=True)
    _, _, msgs = post(app, INIT)
    assert "tools" in reply(msgs)["result"]["capabilities"]
    _, _, msgs = post(app, rpc(1, "tools/list"))
    assert [t["name"] for t in reply(msgs)["result"]["tools"]] == [
        "list_resources", "read_resource", "list_prompts", "get_prompt"]
    assert [s[0] for s in server.seen] == ["initialize"]  # the list was ours alone


def test_only_and_prefix():
    app = RemoteResourceTools(FakeServer(), groups=["prompts"], prefix="docs_", quiet=True)
    post(app, INIT)
    _, _, msgs = post(app, rpc(1, "tools/list"))
    assert [t["name"] for t in reply(msgs)["result"]["tools"]] == [
        "search", "docs_list_prompts", "docs_get_prompt"]


def test_stateless_requests_carry_the_envelope_and_routing_headers():
    server = FakeServer()
    app = RemoteResourceTools(server, quiet=True)
    post(app, rpc(0, "server/discover", {"_meta": STATELESS}))
    _, _, msgs = post(app, tools_call("a", "get_prompt",
                                      {"name": "review", "arguments": {"path": "x.py"}},
                                      meta=dict(STATELESS, progressToken=5)),
                      headers={"mcp-method": "tools/call", "mcp-name": "get_prompt"})
    out = reply(msgs)
    assert out["id"] == "a" and out["result"]["resultType"] == "complete"
    assert text(out).endswith("[user]\nReview x.py.")
    method, headers, body = server.seen[-1]
    assert method == "prompts/get" and body["params"]["_meta"] == STATELESS
    assert headers["mcp-method"] == "prompts/get" and headers["mcp-name"] == "review"


def test_clients_using_the_same_ids_do_not_mix():
    server = FakeServer()
    app = RemoteResourceTools(server, quiet=True)

    async def both():
        return await asyncio.gather(
            apost(app, tools_call(1, "read_resource", {"uri": "docs://guide/intro"})),
            apost(app, tools_call(1, "list_resources")))

    a, b = asyncio.run(both())
    assert text(reply(a[2])) == "# Intro"
    assert text(reply(b[2])).startswith("3 resources:")
    ids = [s[2]["id"] for s in server.seen]
    assert len(set(ids)) == len(ids)


def test_other_paths_and_methods_pass_through():
    server = FakeServer()
    app = RemoteResourceTools(server, path="/mcp", quiet=True)

    async def go():
        sent = []

        async def receive():
            return {"type": "http.request", "body": json.dumps(tools_call(1, "read_resource", {
                "uri": "docs://guide/intro"})).encode()}

        async def send(m):
            sent.append(m)

        await app({"type": "http", "method": "POST", "path": "/other", "headers": []},
                  receive, send)
        return sent

    asyncio.run(go())
    assert [s[0] for s in server.seen] == ["tools/call"]  # not ours to answer on /other
