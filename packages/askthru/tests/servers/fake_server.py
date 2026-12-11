"""A tiny stdio MCP server, no SDK: echoes the client's capabilities at initialize, and its
delete tool asks a yes/no question with elicitation/create, then returns the action."""

import json
import sys

pending = {}
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("method") == "initialize":
        out = {"jsonrpc": "2.0", "id": msg["id"], "result": {
            "protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake", "version": "1"},
            "seen_capabilities": msg["params"]["capabilities"]}}
    elif msg.get("method") == "tools/call":
        pending["ask-1"] = msg["id"]
        path = msg["params"]["arguments"]["path"]
        out = {"jsonrpc": "2.0", "id": "ask-1", "method": "elicitation/create", "params": {
            "message": f"Delete {path}?", "requestedSchema": {"type": "object", "properties": {}}}}
    elif msg.get("id") in pending and "result" in msg:
        out = {"jsonrpc": "2.0", "id": pending.pop(msg["id"]),
               "result": {"content": [{"type": "text", "text": msg["result"]["action"]}]}}
    else:
        continue
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()
