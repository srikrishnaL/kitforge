"""A raw Streamable HTTP MCP server (ASGI) with tools that return too much, for tests.

``make_app(sse=False)``: the tools of big_server.py (``rows``, ``log``, ``own``, ``calls``).
With ``sse`` every reply comes as an SSE stream with a log notification before it.
``app.seen`` keeps every JSON-RPC message the server got. Run it on a port with
``python big_http.py PORT [--sse]``.
"""

import json
import sys

TOOLS = [
    {"name": "rows", "description": "List rows",
     "inputSchema": {"type": "object", "properties": {"n": {"type": "integer"}}},
     "outputSchema": {"type": "object"}},
    {"name": "log", "inputSchema": {"type": "object"}},
    {"name": "own", "description": "Pages itself",
     "inputSchema": {"type": "object", "properties": {"cursor": {"type": "string"}}}},
    {"name": "calls", "description": "Count calls", "inputSchema": {"type": "object"}},
]


def make_app(sse=False):
    state = {"calls": 0}

    def answer(msg):
        method, rid = msg.get("method"), msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "big-http", "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            state["calls"] += 1
            name, args = params["name"], params.get("arguments") or {}
            if name == "rows":
                rows = [{"id": i, "text": "x" * 50} for i in range(args.get("n", 100))]
                result = {"content": [{"type": "text", "text": json.dumps(rows, indent=2)}],
                          "structuredContent": {"rows": rows}}
            elif name == "log":
                text = "\n".join(f"line {i}: " + "y" * 40 for i in range(300))
                result = {"content": [{"type": "text", "text": text}]}
            elif name == "own":
                result = {"content": [{"type": "text", "text": "z" * 5000}]}
            elif name == "fail":
                return {"jsonrpc": "2.0", "id": rid,
                        "error": {"code": -32602, "message": "no such tool"}}
            else:
                result = {"content": [{"type": "text", "text": json.dumps(
                    {"calls": state["calls"], "args": args})}]}
        else:
            result = {}
        return {"jsonrpc": "2.0", "id": rid, "result": result}

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return
        body = b""
        while True:
            m = await receive()
            body += m.get("body", b"")
            if not m.get("more_body"):
                break
        if scope["method"] != "POST":
            await send({"type": "http.response.start", "status": 405, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        msg = json.loads(body)
        app.seen.append(msg)
        if "id" not in msg:
            await send({"type": "http.response.start", "status": 202, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        reply = answer(msg)
        headers = [(b"mcp-session-id", b"sess-1")]
        if sse:
            note = {"jsonrpc": "2.0", "method": "notifications/message",
                    "params": {"level": "info", "data": "working"}}
            await send({"type": "http.response.start", "status": 200,
                        "headers": headers + [(b"content-type", b"text/event-stream")]})
            # The reply event is split over two chunks, as a real stream may do.
            first = b"event: message\nid: ev-1\ndata: " + json.dumps(note).encode() + b"\n\n"
            second = b"event: message\nid: ev-2\ndata: " + json.dumps(reply).encode() + b"\n\n"
            await send({"type": "http.response.body", "body": first + second[:40],
                        "more_body": True})
            await send({"type": "http.response.body", "body": second[40:], "more_body": False})
        else:
            data = json.dumps(reply).encode()
            await send({"type": "http.response.start", "status": 200,
                        "headers": headers + [(b"content-type", b"application/json"),
                                              (b"content-length", str(len(data)).encode())]})
            await send({"type": "http.response.body", "body": data})

    app.seen = []
    app.state = state
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(make_app(sse="--sse" in sys.argv), host="127.0.0.1", port=int(sys.argv[1]),
                log_level="warning")
