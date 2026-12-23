"""FlatResult (ASGI middleware) against small fake Streamable HTTP servers, no SDK needed."""

import asyncio
import json

import pytest

from flatresult.remote import FlatResult

FRAME = '{"width": 320, "height": 640}'
LINK = {"type": "resource_link", "uri": "file:///design/frame-1.json", "name": "frame-1",
        "mimeType": "application/json"}
FRAME_TEXT = ('Resource: frame-1 <file:///design/frame-1.json> (application/json)\n\n' + FRAME)


class FakeServer:
    """Answers tools/call with ``result`` and resources/read with FRAME, as JSON or SSE."""

    def __init__(self, result, sse=False, read_error=False, read_delay=0.0):
        self.result = result
        self.sse = sse
        self.read_error = read_error
        self.read_delay = read_delay
        self.requests = []  # (headers dict, body)

    async def __call__(self, scope, receive, send):
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if not msg.get("more_body"):
                break
        req = json.loads(body)
        headers = {bytes(k).lower(): bytes(v) for k, v in scope["headers"]}
        self.requests.append((headers, req))
        if req.get("method") == "tools/call":
            reply = {"jsonrpc": "2.0", "id": req["id"], "result": self.result}
            extra = [{"jsonrpc": "2.0", "method": "notifications/progress",
                      "params": {"progressToken": 1, "progress": 1}}]
        elif req.get("method") == "resources/read":
            if self.read_delay:
                await asyncio.sleep(self.read_delay)
            if self.read_error:
                reply = {"jsonrpc": "2.0", "id": req["id"],
                         "error": {"code": -32002, "message": "Resource not found"}}
            else:
                reply = {"jsonrpc": "2.0", "id": req["id"], "result": {"contents": [
                    {"uri": req["params"]["uri"], "mimeType": "application/json",
                     "text": FRAME}]}}
            extra = []
        else:
            reply = {"jsonrpc": "2.0", "id": req["id"], "result": {"tools": []}}
            extra = []
        if self.sse:
            await send({"type": "http.response.start", "status": 200, "headers": [
                (b"content-type", b"text/event-stream"), (b"mcp-session-id", b"s1")]})
            for item in extra + [reply]:
                data = b"event: message\r\ndata: " + json.dumps(item).encode() + b"\r\n\r\n"
                await send({"type": "http.response.body", "body": data, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return
        data = json.dumps(reply).encode()
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(data)).encode())]})
        await send({"type": "http.response.body", "body": data, "more_body": False})


def call(app, msg, headers=()):
    body = json.dumps(msg).encode()
    scope = {"type": "http", "method": "POST", "path": "/mcp", "raw_path": b"/mcp",
             "query_string": b"", "headers": [(b"content-type", b"application/json"),
                                               (b"content-length", str(len(body)).encode())]
             + list(headers)}
    sent = []
    first = True

    async def receive():
        nonlocal first
        if first:
            first = False
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.sleep(3600)

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    start = sent[0]
    data = b"".join(m.get("body", b"") for m in sent[1:])
    return start, data


def messages(start, data):
    ctype = dict(start["headers"]).get(b"content-type", b"")
    if ctype.startswith(b"application/json"):
        assert dict(start["headers"])[b"content-length"] == str(len(data)).encode()
        return [json.loads(data)]
    out = []
    for event in data.split(b"\r\n\r\n"):
        for line in event.split(b"\r\n"):
            if line.startswith(b"data: "):
                out.append(json.loads(line[6:]))
    return out


TOOLS_CALL = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
              "params": {"name": "get_design", "arguments": {}}}


@pytest.mark.parametrize("sse", [False, True], ids=["json", "sse"])
def test_resource_link_is_read_and_put_inline(sse):
    server = FakeServer({"content": [LINK]}, sse=sse)
    app = FlatResult(server, quiet=True)
    start, data = call(app, TOOLS_CALL, [(b"mcp-session-id", b"s1"),
                                         (b"authorization", b"Bearer t")])
    msgs = messages(start, data)
    reply = msgs[-1]
    assert reply["id"] == 7
    assert reply["result"]["content"] == [{"type": "text", "text": FRAME_TEXT}]
    if sse:  # the progress notification before the reply is passed on as it was
        assert msgs[0]["method"] == "notifications/progress"
    read_headers, read = server.requests[1]
    assert read["method"] == "resources/read"
    assert read["params"] == {"uri": LINK["uri"]}
    assert read_headers[b"mcp-session-id"] == b"s1"  # read as the calling client
    assert read_headers[b"authorization"] == b"Bearer t"
    assert app.flattened == 1


def test_structured_only_result_gets_text_without_reads():
    result = {"content": [], "structuredContent": {"items": [1, 2]}}
    server = FakeServer(result)
    start, data = call(FlatResult(server, quiet=True), TOOLS_CALL)
    content = messages(start, data)[0]["result"]["content"]
    assert json.loads(content[0]["text"]) == {"items": [1, 2]}
    assert len(server.requests) == 1


def test_join_merges_text_blocks():
    result = {"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}
    start, data = call(FlatResult(FakeServer(result), quiet=True, join=True), TOOLS_CALL)
    assert messages(start, data)[0]["result"]["content"] == [{"type": "text", "text": "a\n\nb"}]


def test_plain_result_passes_byte_for_byte():
    result = {"content": [{"type": "text", "text": "hi"}]}
    server = FakeServer(result)
    start, data = call(FlatResult(server, quiet=True), TOOLS_CALL)
    assert json.loads(data) == {"jsonrpc": "2.0", "id": 7, "result": result}
    assert data == json.dumps({"jsonrpc": "2.0", "id": 7, "result": result}).encode()


def test_other_requests_pass_through():
    server = FakeServer({"content": [LINK]})
    start, data = call(FlatResult(server, quiet=True),
                       {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert json.loads(data)["result"] == {"tools": []}


def test_read_error_leaves_the_link_as_text(capsys):
    server = FakeServer({"content": [LINK]}, read_error=True)
    start, data = call(FlatResult(server), TOOLS_CALL)
    text = messages(start, data)[0]["result"]["content"][0]["text"]
    assert text.startswith("Resource: frame-1 <file:///design/frame-1.json>")
    assert FRAME not in text
    assert "can't read file:///design/frame-1.json" in capsys.readouterr().err


def test_slow_read_times_out():
    server = FakeServer({"content": [LINK]}, read_delay=2)
    start, data = call(FlatResult(server, quiet=True, timeout=0.2), TOOLS_CALL)
    text = messages(start, data)[0]["result"]["content"][0]["text"]
    assert text.startswith("Resource: frame-1") and FRAME not in text


def test_no_inline_reads_nothing():
    server = FakeServer({"content": [LINK]})
    start, data = call(FlatResult(server, quiet=True, inline=False), TOOLS_CALL)
    assert messages(start, data)[0]["result"]["content"][0]["type"] == "text"
    assert len(server.requests) == 1


def test_2026_07_28_envelope_and_routing_headers():
    """The read carries the client's envelope, and Mcp-Method/Mcp-Name match its body."""
    env = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "other": 1}
    msg = dict(TOOLS_CALL, params=dict(TOOLS_CALL["params"], _meta=env))
    server = FakeServer({"content": [LINK], "resultType": "complete"})
    call(FlatResult(server, quiet=True), msg,
         [(b"mcp-method", b"tools/call"), (b"mcp-name", b"get_design")])
    headers, read = server.requests[1]
    assert read["params"]["_meta"] == {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
    assert headers[b"mcp-method"] == b"resources/read"
    assert headers[b"mcp-name"] == LINK["uri"].encode()


def test_path_limits_the_middleware():
    server = FakeServer({"content": [LINK]})
    start, data = call(FlatResult(server, quiet=True, path="/other"), TOOLS_CALL)
    assert json.loads(data)["result"] == {"content": [LINK]}


def test_bad_structured_mode():
    with pytest.raises(ValueError):
        FlatResult(FakeServer({}), structured="sometimes")
