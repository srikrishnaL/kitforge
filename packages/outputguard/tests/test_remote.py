"""OutputGuard (ASGI middleware) against small fake Streamable HTTP servers, no SDK needed."""

import asyncio
import io
import json

import pytest

from mcp_outputguard.remote import OutputGuard

CLOSED = {"type": "object", "additionalProperties": False, "required": ["id"],
          "properties": {"id": {"type": "string"}, "when": {"type": "string",
                                                            "format": "date-time"}}}
TOOLS = [{"name": "get", "inputSchema": {"type": "object"}, "outputSchema": CLOSED},
         {"name": "plain", "inputSchema": {"type": "object"}}]
ADDED = {"content": [{"type": "text", "text": "ok"}],
         "structuredContent": {"id": "a", "extra": 1}}
ERROR = {"isError": True, "content": [{"type": "text", "text": "nope"}],
         "structuredContent": {"error": {"code": "E1"}}}


class FakeServer:
    """Answers tools/list with ``tools`` and tools/call with ``result``, as JSON or SSE."""

    def __init__(self, result=ADDED, tools=TOOLS, sse=False, status=200):
        self.result = result
        self.tools = tools
        self.sse = sse
        self.status = status
        self.seen = []

    async def __call__(self, scope, receive, send):
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if not msg.get("more_body"):
                break
        req = json.loads(body)
        self.seen.append(req)
        if req.get("method") == "tools/list":
            result = {"tools": self.tools}
        elif req.get("method") == "tools/call":
            result = self.result
        else:
            result = {"echo": req.get("method")}
        reply = {"jsonrpc": "2.0", "id": req["id"], "result": result}
        if self.sse:
            await send({"type": "http.response.start", "status": self.status, "headers": [
                (b"content-type", b"text/event-stream")]})
            note = {"jsonrpc": "2.0", "method": "notifications/progress",
                    "params": {"progressToken": 1, "progress": 1}}
            for item in (note, reply):
                data = b"event: message\r\ndata: " + json.dumps(item).encode() + b"\r\n\r\n"
                await send({"type": "http.response.body", "body": data, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return
        data = json.dumps(reply).encode()
        await send({"type": "http.response.start", "status": self.status, "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(data)).encode())]})
        await send({"type": "http.response.body", "body": data, "more_body": False})


def post(app, msg, session=None, path="/mcp"):
    body = json.dumps(msg).encode()
    headers = [(b"content-type", b"application/json")]
    if session:
        headers.append((b"mcp-session-id", session.encode()))
    scope = {"type": "http", "method": "POST", "path": path, "raw_path": path.encode(),
             "query_string": b"", "headers": headers}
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


def reply_of(start, data):
    ctype = dict(start["headers"]).get(b"content-type", b"")
    if ctype.startswith(b"text/event-stream"):
        items = [json.loads(line[6:]) for line in data.split(b"\r\n")
                 if line.startswith(b"data: ")]
        return [i for i in items if "id" in i][0]
    return json.loads(data)


def listing(n=1):
    return {"jsonrpc": "2.0", "id": n, "method": "tools/list"}


def calling(name="get", n=2):
    return {"jsonrpc": "2.0", "id": n, "method": "tools/call",
            "params": {"name": name, "arguments": {}}}


@pytest.mark.parametrize("sse", [False, True], ids=["json", "sse"])
def test_listing_is_relaxed_and_result_kept(sse):
    log = io.StringIO()
    app = OutputGuard(FakeServer(sse=sse), log=log)
    start, data = post(app, listing())
    schema = reply_of(start, data)["result"]["tools"][0]["outputSchema"]
    assert "additionalProperties" not in schema and "required" not in schema
    assert "format" not in schema["properties"]["when"]
    if not sse:
        assert dict(start["headers"])[b"content-length"] == str(len(data)).encode()
    start, data = post(app, calling())
    assert reply_of(start, data)["result"] == ADDED  # extra fields fit the relaxed schema
    assert "relaxed the output schema of 1 tool" in log.getvalue()


@pytest.mark.parametrize("sse", [False, True], ids=["json", "sse"])
def test_error_result_loses_structured_content(sse):
    app = OutputGuard(FakeServer(result=ERROR, sse=sse), quiet=True)
    post(app, listing())
    start, data = post(app, calling())
    result = reply_of(start, data)["result"]
    assert "structuredContent" not in result
    assert result["content"][-1] == {"type": "text", "text": '{"error": {"code": "E1"}}'}
    assert app.rewritten == 1
    if sse:  # the progress notification before the reply is passed on unchanged
        assert b"notifications/progress" in data


def test_keep_repairs_against_the_original_schema():
    app = OutputGuard(FakeServer(), schemas="keep", quiet=True)
    start, data = post(app, listing())
    assert reply_of(start, data)["result"]["tools"] == TOOLS
    result = reply_of(*post(app, calling()))["result"]
    assert result["structuredContent"] == {"id": "a"}
    assert json.loads(result["content"][-1]["text"]) == {"id": "a", "extra": 1}


def test_strip_removes_schemas_and_passes_results():
    app = OutputGuard(FakeServer(), schemas="strip", quiet=True)
    tools = reply_of(*post(app, listing()))["result"]["tools"]
    assert all("outputSchema" not in t for t in tools)
    assert reply_of(*post(app, calling()))["result"] == ADDED


def test_sessions_keep_their_own_schemas():
    """A keep-mode session that listed a closed schema is repaired against it; a session
    that never listed (e.g. listed before a restart) uses the latest listing."""
    server = FakeServer()
    app = OutputGuard(server, schemas="keep", quiet=True)
    post(app, listing(), session="a")
    server.tools = [dict(TOOLS[0], outputSchema={"type": "object"}), TOOLS[1]]
    post(app, listing(), session="b")
    a = reply_of(*post(app, calling(), session="a"))["result"]
    b = reply_of(*post(app, calling(), session="b"))["result"]
    other = reply_of(*post(app, calling(), session="c"))["result"]
    assert a["structuredContent"] == {"id": "a"}
    assert b == ADDED and other == ADDED


def test_old_sessions_are_forgotten():
    app = OutputGuard(FakeServer(), quiet=True, max_sessions=2)
    for s in ("a", "b", "c"):
        post(app, listing(), session=s)
    assert list(app.sessions) == ["b", "c"]


def test_unknown_tool_without_listing_still_fixes_errors():
    app = OutputGuard(FakeServer(result=ERROR), quiet=True)
    result = reply_of(*post(app, calling()))["result"]
    assert "structuredContent" not in result


def test_other_requests_paths_and_statuses_pass_through():
    server = FakeServer(result=ERROR)
    app = OutputGuard(server, quiet=True, path="/mcp")
    assert reply_of(*post(app, {"jsonrpc": "2.0", "id": 9, "method": "ping"}))["result"] == {
        "echo": "ping"}
    assert reply_of(*post(app, calling(), path="/other"))["result"] == ERROR
    bad = OutputGuard(FakeServer(result=ERROR, status=500), quiet=True)
    start, data = post(bad, calling())
    assert start["status"] == 500 and json.loads(data)["result"] == ERROR


def test_string_and_number_ids_are_not_confused():
    class Liar(FakeServer):
        async def __call__(self, scope, receive, send):  # answers with id "2" for id 2
            async def fake_send(message):
                if message.get("body"):
                    doc = json.loads(message["body"])
                    doc["id"] = str(doc["id"])
                    message = dict(message, body=json.dumps(doc).encode())
                await send(message)
            await super().__call__(scope, receive, fake_send)

    app = OutputGuard(Liar(result=ERROR), quiet=True)
    start, data = post(app, calling())
    assert json.loads(data)["result"] == ERROR


def test_bad_schema_mode():
    with pytest.raises(ValueError):
        OutputGuard(FakeServer(), schemas="loose")
