"""A raw Streamable HTTP MCP server (ASGI) that pages every list, for tests.

``make_app(sse=False, tools=7, page=3, fail_page=0, loop=False, dup=False)``. Run it on a
port with ``python paged_http.py PORT [--sse]``. ``app.seen`` keeps every JSON-RPC message
and the headers it came with. Lists need the ``Mcp-Session-Id`` from ``initialize``.
"""

import json
import sys

SESSION = "sess-1"


def make_app(sse=False, tools=7, page=3, fail_page=0, loop=False, dup=False):
    items = {
        "tools/list": ("tools", [{"name": f"tool_{i}", "description": f"Tool {i}",
                                  "inputSchema": {"type": "object"}} for i in range(tools)]),
        "prompts/list": ("prompts", [{"name": f"prompt_{i}"} for i in range(5)]),
        "resources/list": ("resources", [{"uri": f"file:///r{i}", "name": f"r{i}"}
                                         for i in range(4)]),
        "resources/templates/list": ("resourceTemplates",
                                     [{"uriTemplate": "file:///t/{id}", "name": "t"}]),
    }

    def answer(msg, headers):
        method, rid = msg.get("method"), msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": True}, "prompts": {},
                                 "resources": {}},
                "serverInfo": {"name": "paged-http", "version": "1.0"}}}
        if method in items:
            if headers.get(b"mcp-session-id") != SESSION.encode():
                return {"jsonrpc": "2.0", "id": rid,
                        "error": {"code": -32000, "message": "no session"}}
            key, all_items = items[method]
            cursor = params.get("cursor") or "c0"
            n = int(cursor[1:])
            if fail_page and n + 1 == fail_page:
                return {"jsonrpc": "2.0", "id": rid,
                        "error": {"code": -32602, "message": "bad cursor"}}
            start = n * page
            chunk = all_items[start:start + page]
            if dup and n > 0:
                chunk = [all_items[start - 1]] + chunk
            result = {key: chunk, "_meta": {"page": n}}
            if start + page < len(all_items):
                result["nextCursor"] = "c1" if loop else f"c{n + 1}"
            return {"jsonrpc": "2.0", "id": rid, "result": result}
        if method == "tools/call":
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": params.get("name", "")}]}}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": rid, "result": {}}
        return {"jsonrpc": "2.0", "id": rid,
                "error": {"code": -32601, "message": "no such method"}}

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                m = await receive()
                if m["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                else:
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["method"] != "POST":
            await send({"type": "http.response.start", "status": 405, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        body = b""
        while True:
            m = await receive()
            body += m.get("body", b"")
            if not m.get("more_body"):
                break
        headers = dict((bytes(k).lower(), bytes(v)) for k, v in scope["headers"])
        msg = json.loads(body)
        app.seen.append((msg, headers))
        if "id" not in msg:  # a notification
            await send({"type": "http.response.start", "status": 202, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        reply = json.dumps(answer(msg, headers)).encode()
        out = [(b"mcp-session-id", SESSION.encode())]
        if sse:
            data = (b"event: message\nid: ev-1\ndata: "
                    + json.dumps({"jsonrpc": "2.0", "method": "notifications/message",
                                  "params": {"level": "info", "data": "hi"}}).encode()
                    + b"\n\nevent: message\nid: ev-2\ndata: " + reply + b"\n\n")
            out.append((b"content-type", b"text/event-stream"))
        else:
            data = reply
            out.append((b"content-type", b"application/json"))
        out.append((b"content-length", str(len(data)).encode()))
        await send({"type": "http.response.start", "status": 200, "headers": out})
        await send({"type": "http.response.body", "body": data})

    app.seen = []
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(make_app(sse="--sse" in sys.argv), host="127.0.0.1", port=int(sys.argv[1]),
                log_level="warning")
