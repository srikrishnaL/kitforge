"""A raw stdio MCP server whose tool results break its own output schemas, the ways real
servers do (a field added to a closed schema, a required field dropped, an error object in an
isError result, no structuredContent at all, a number sent as a string)."""

import json
import sys

CLOSED = {"type": "object", "additionalProperties": False,
          "properties": {"status": {"type": "string"}}}
TOOLS = [
    {"name": "update_issue", "inputSchema": {"type": "object"},
     "outputSchema": {"type": "object", "additionalProperties": False,
                      "required": ["changes"], "properties": {"changes": CLOSED}}},
    {"name": "search", "inputSchema": {"type": "object"},
     "outputSchema": {"type": "object", "required": ["explanation", "rows"],
                      "properties": {"explanation": {"type": "string"},
                                     "rows": {"type": "array", "items": {"type": "integer"}}}}},
    {"name": "describe", "inputSchema": {"type": "object"},
     "outputSchema": {"type": "object", "required": ["command"],
                      "properties": {"command": {"type": "string"}}}},
    {"name": "stats", "inputSchema": {"type": "object"},
     "outputSchema": {"type": "object", "properties": {"count": {"type": "integer"},
                                                       "name": {"type": "string"}}}},
    {"name": "legacy", "inputSchema": {"type": "object"},
     "outputSchema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}},
    {"name": "echo", "inputSchema": {"type": "object"}},
]
RESULTS = {
    "update_issue": {"content": [{"type": "text", "text": "Issue updated."}],
                     "structuredContent": {"changes": {"status": "resolved", "priority": "high"}}},
    "search": {"content": [{"type": "text", "text": "2 rows"}],
               "structuredContent": {"rows": [1, 2]}},
    "describe": {"isError": True, "content": [{"type": "text", "text": "Not a project."}],
                 "structuredContent": {"error": {"code": "NO_PROJECT", "message": "Not a project."}}},
    "stats": {"content": [{"type": "text", "text": "{\"count\": \"5\", \"name\": \"x\"}"}],
              "structuredContent": {"count": "5", "name": "x"}},
    "legacy": {"content": [{"type": "text", "text": "{\"ok\": true}"}]},
    "echo": {"content": [{"type": "text", "text": "hi"}]},
}


def reply(msg_id, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        method, msg_id = msg.get("method"), msg.get("id")
        if msg_id is None:
            continue
        if method == "initialize":
            reply(msg_id, {"protocolVersion": msg["params"].get("protocolVersion", "2025-06-18"),
                           "capabilities": {"tools": {}},
                           "serverInfo": {"name": "strict", "version": "1"}})
        elif method == "tools/list":
            reply(msg_id, {"tools": TOOLS})
        elif method == "tools/call":
            reply(msg_id, RESULTS[msg["params"]["name"]])
        else:
            reply(msg_id, {})


if __name__ == "__main__":
    main()
