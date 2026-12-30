"""strict_server.py's tools over Streamable HTTP, as a raw ASGI app (no SDK), so its results
break its own output schemas. ``python strict_http.py PORT [--sse]``."""

import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from strict_server import RESULTS, TOOLS  # noqa: E402


def make_app(sse=False):
    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["method"] != "POST":
            await send({"type": "http.response.start", "status": 405, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if not msg.get("more_body"):
                break
        req = json.loads(body)
        if "id" not in req:
            await send({"type": "http.response.start", "status": 202, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        headers = [(b"mcp-session-id", uuid.uuid4().hex.encode())]
        method = req.get("method")
        if method == "initialize":
            result = {"protocolVersion": req["params"].get("protocolVersion", "2025-06-18"),
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "strict-http", "version": "1"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            result = RESULTS[req["params"]["name"]]
        else:
            result = {}
        reply = json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}).encode()
        if sse:
            await send({"type": "http.response.start", "status": 200, "headers": headers + [
                (b"content-type", b"text/event-stream")]})
            await send({"type": "http.response.body", "more_body": False,
                        "body": b"event: message\ndata: " + reply + b"\n\n"})
            return
        await send({"type": "http.response.start", "status": 200, "headers": headers + [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(reply)).encode())]})
        await send({"type": "http.response.body", "body": reply})

    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(make_app(sse="--sse" in sys.argv), host="127.0.0.1", port=int(sys.argv[1]),
                log_level="warning")
