"""A stdio MCP server whose tools take as long as the caller asks.

Each call runs on its own thread, so slow calls don't block fast ones. A call that gets
notifications/cancelled sends no reply. Tools are listed in two pages.
"""

import json
import sys
import threading
import time

PAGES = [
    [{"name": "echo", "description": "Echo text", "inputSchema": {"type": "object"}},
     {"name": "sleep", "description": "Sleep, then answer",
      "inputSchema": {"type": "object", "properties": {"seconds": {"type": "number"},
                                                       "text": {"type": "string"}}}},
     {"name": "report", "description": "Sleep, then return structured data",
      "inputSchema": {"type": "object", "properties": {"seconds": {"type": "number"}}},
      "outputSchema": {"type": "object", "properties": {"rows": {"type": "integer"}},
                       "required": ["rows"]}}],
    [{"name": "fail", "description": "Sleep, then fail", "inputSchema": {"type": "object"}},
     {"name": "progress", "description": "Sleep with progress", "inputSchema": {"type": "object"}},
     {"name": "cancelled", "description": "Request ids cancelled so far",
      "inputSchema": {"type": "object"}}],
]
lock = threading.Lock()
cancelled = []


def send(msg):
    with lock:
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()


def text(t, **extra):
    return dict({"content": [{"type": "text", "text": t}]}, **extra)


def call(msg):
    params = msg["params"]
    args = params.get("arguments") or {}
    name = params["name"]
    seconds = float(args.get("seconds", 0))
    token = (params.get("_meta") or {}).get("progressToken")
    end = time.monotonic() + seconds
    step = 0
    while time.monotonic() < end:
        time.sleep(0.02)
        with lock:
            if msg["id"] in cancelled:
                return
        if name == "progress" and token is not None:
            step += 1
            send({"jsonrpc": "2.0", "method": "notifications/progress",
                  "params": {"progressToken": token, "progress": step}})
    if name == "fail":
        send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32603, "message": "disk full"}})
        return
    if name == "report":
        result = text('{"rows": 3}', structuredContent={"rows": 3})
    elif name == "cancelled":
        with lock:
            result = text(json.dumps(cancelled))
    else:
        result = text(args.get("text", f"{name} done after {seconds:g}s"))
    send({"jsonrpc": "2.0", "id": msg["id"], "result": result})


def main():
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        method = msg.get("method")
        if method == "notifications/cancelled":
            with lock:
                cancelled.append(msg["params"]["requestId"])
            continue
        if "id" not in msg:
            continue
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {
                "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                "serverInfo": {"name": "slow", "version": "1.0"}}})
        elif method == "tools/list":
            page = int((msg.get("params") or {}).get("cursor") or 0)
            result = {"tools": PAGES[page]}
            if page + 1 < len(PAGES):
                result["nextCursor"] = str(page + 1)
            send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        elif method == "tools/call":
            threading.Thread(target=call, args=(msg,), daemon=True).start()
        else:
            send({"jsonrpc": "2.0", "id": msg["id"],
                  "error": {"code": -32601, "message": "Method not found"}})


main()
