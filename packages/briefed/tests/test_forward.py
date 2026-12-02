"""``briefed http``: the forwarding proxy, against fake upstreams through httpx (no sockets)."""

import asyncio
import json

import pytest

httpx = pytest.importorskip("httpx")

from briefed.asgi import Briefed  # noqa: E402
from briefed.cli import build_app, main  # noqa: E402
from briefed.core import Brief  # noqa: E402
from briefed.forward import Forward, split_url  # noqa: E402
from test_asgi import CALL, INIT, INSTRUCTIONS, LIST, FakeApp, sse_messages  # noqa: E402


def request(app, body, path="/mcp"):
    """One POST through ``app``; the client stays connected (no early http.disconnect)."""
    incoming = [{"type": "http.request", "body": json.dumps(body).encode()}]
    sent = []

    async def receive():
        if incoming:
            return incoming.pop(0)
        await asyncio.sleep(3600)

    async def send(m):
        sent.append(m)

    scope = {"type": "http", "method": "POST", "path": path, "headers": []}
    asyncio.run(asyncio.wait_for(app(scope, receive, send), 10))
    start = sent[0]
    return start["status"], dict(start["headers"]), b"".join(m.get("body", b"") for m in sent[1:]), sent


def client_for(upstream_app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=upstream_app))


def messages(headers, data):
    if headers.get(b"content-type", b"").startswith(b"text/event-stream"):
        return sse_messages(data)
    return [json.loads(data)]


@pytest.mark.parametrize("style", ["json", "sse"])
def test_http_proxy_learns_from_the_upstream_and_folds(style):
    upstream = FakeApp(style)
    app = build_app("https://mcp.example.com/mcp", client=client_for(upstream))
    assert isinstance(app, Briefed) and isinstance(app.app, Forward) and app.path == "/mcp"

    status, headers, data, _ = request(app, INIT)
    assert status == 200
    assert messages(headers, data)[0]["result"]["instructions"] == INSTRUCTIONS
    assert headers[b"mcp-session-id"] == b"abc"

    status, headers, data, _ = request(app, LIST)
    tools = messages(headers, data)[0]["result"]["tools"]
    assert [t["name"] for t in tools] == ["search", "server_instructions"]
    assert "Call server_instructions once" in tools[0]["description"]

    status, headers, data, _ = request(app, CALL)  # answered by the proxy, never forwarded
    assert json.loads(data)["result"]["content"][0]["text"] == INSTRUCTIONS
    assert [m["method"] for m in upstream.seen] == ["initialize", "tools/list"]


def test_http_proxy_with_own_instructions_and_move():
    upstream = FakeApp("json")
    brief = Brief("Use search first.", extra="Team rule: read-only.")
    app = build_app("http://127.0.0.1:3000/mcp", brief, keep=False, client=client_for(upstream))
    _, _, data, _ = request(app, INIT)
    assert "instructions" not in json.loads(data)["result"]
    _, _, data, _ = request(app, CALL)
    text = json.loads(data)["result"]["content"][0]["text"]
    assert text == "Use search first.\n\nTeam rule: read-only."


def test_http_proxy_leaves_other_paths_alone():
    upstream = FakeApp("json")
    app = build_app("https://mcp.example.com/mcp", client=client_for(upstream))
    request(app, INIT)
    status, headers, data, _ = request(app, LIST, path="/other")
    assert [t["name"] for t in json.loads(data)["result"]["tools"]] == ["search"]


def test_forward_keeps_path_query_and_headers_but_not_hop_by_hop():
    seen = {}

    async def upstream(scope, receive, send):
        seen["path"], seen["qs"] = scope["path"], scope["query_string"]
        seen["headers"] = {k.decode(): v.decode() for k, v in scope["headers"]}
        await send({"type": "http.response.start", "status": 307,
                    "headers": [(b"location", b"http://upstream:3000/mcp/"), (b"x-up", b"1")]})
        await send({"type": "http.response.body", "body": b""})

    proxy = Forward("http://upstream:3000", client=client_for(upstream))
    scope = {"type": "http", "method": "GET", "path": "/.well-known/oauth-protected-resource",
             "query_string": b"a=1",
             "headers": [(b"upgrade", b"h2c"), (b"authorization", b"Bearer t"),
                         (b"accept-encoding", b"gzip"), (b"host", b"127.0.0.1:8080")]}
    sent = []
    incoming = [{"type": "http.request", "body": b""}]

    async def receive():
        if incoming:
            return incoming.pop(0)
        await asyncio.sleep(3600)

    async def send(m):
        sent.append(m)

    asyncio.run(asyncio.wait_for(proxy(scope, receive, send), 10))
    headers = dict(sent[0]["headers"])
    assert sent[0]["status"] == 307 and headers[b"location"] == b"/mcp/"
    assert headers[b"x-up"] == b"1"
    assert seen["path"] == "/.well-known/oauth-protected-resource" and seen["qs"] == b"a=1"
    assert seen["headers"]["authorization"] == "Bearer t"
    assert seen["headers"]["host"] == "upstream:3000"
    assert seen["headers"]["accept-encoding"] == "identity"  # so responses can be read
    assert "upgrade" not in seen["headers"]


def test_upstream_down_is_a_502():
    async def handler(req):
        raise httpx.ConnectError("connection refused", request=req)

    proxy = Forward("http://upstream:3000",
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    status, _, data, _ = request(Briefed(proxy), LIST)
    assert status == 502 and b"upstream unavailable: ConnectError" in data


def test_split_url_and_cli_errors(capsys):
    assert split_url("https://mcp.example.com/mcp") == ("https://mcp.example.com", "/mcp")
    assert split_url("http://127.0.0.1:3000") == ("http://127.0.0.1:3000", "/")
    with pytest.raises(ValueError):
        split_url("mcp.example.com/mcp")
    with pytest.raises(SystemExit):
        main(["http", "ftp://x/mcp"])
    assert "not an http(s) URL" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["http", "https://x/mcp", "--", "npx", "server"])
    assert "not a command" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["http", "--help"])
    out = capsys.readouterr().out
    assert "--port" in out and "--instructions" in out
