"""A raw stdio MCP server that pages every list, for tests.

Environment: TOOLS (number of tools, default 7), PAGE (page size, default 3),
FAIL_PAGE (answer this page number with an error), LOOP=1 (always send cursor "c1"),
DUP=1 (repeat the last item of a page at the start of the next), SLOW_PAGE (sleep 2s
before answering this page), LOG (file to append each received message to).
"""

import json
import os
import sys
import time

N = int(os.environ.get("TOOLS", "7"))
PAGE = int(os.environ.get("PAGE", "3"))
FAIL = int(os.environ.get("FAIL_PAGE", "0"))
SLOW = int(os.environ.get("SLOW_PAGE", "0"))
LOG = os.environ.get("LOG")

ITEMS = {
    "tools/list": ("tools", [{"name": f"tool_{i}", "description": f"Tool {i}",
                              "inputSchema": {"type": "object"}} for i in range(N)]),
    "prompts/list": ("prompts", [{"name": f"prompt_{i}"} for i in range(5)]),
    "resources/list": ("resources", [{"uri": f"file:///r{i}", "name": f"r{i}"}
                                     for i in range(4)]),
    "resources/templates/list": ("resourceTemplates",
                                 [{"uriTemplate": "file:///t/{id}", "name": "t"}]),
}


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    if not line.strip():
        continue
    msg = json.loads(line)
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps(msg) + "\n")
    method, rid = msg.get("method"), msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {"listChanged": True}, "prompts": {}, "resources": {}},
            "serverInfo": {"name": "paged", "version": "1.0"}}})
    elif method in ITEMS:
        key, items = ITEMS[method]
        cursor = params.get("cursor") or "c0"
        page = int(cursor[1:])
        if FAIL and page + 1 == FAIL:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "bad cursor"}})
            continue
        if SLOW and page + 1 == SLOW:
            time.sleep(2)
        start = page * PAGE
        chunk = items[start:start + PAGE]
        if os.environ.get("DUP") and page > 0:
            chunk = [items[start - 1]] + chunk
        result = {key: chunk, "_meta": {"page": page}}
        if start + PAGE < len(items):
            result["nextCursor"] = "c1" if os.environ.get("LOOP") else f"c{page + 1}"
        send({"jsonrpc": "2.0", "id": rid, "result": result})
    elif method == "tools/call":
        send({"jsonrpc": "2.0", "id": rid, "result": {
            "content": [{"type": "text", "text": params.get("name", "")}]}})
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": rid, "result": {}})
    elif rid is not None:
        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "no such method"}})
