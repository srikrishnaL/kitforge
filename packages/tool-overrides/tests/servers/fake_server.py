"""A raw stdio MCP server with GitHub-like tools. ``tools/call`` answers with the name and
arguments it got, so tests see exactly what reached the server. FAKE_PAGE_SIZE=N pages the
tool list by cursor."""

import json
import os
import sys

LONG = ("Search issues and pull requests across GitHub repositories. " * 40).strip()
TOOLS = [
    {"name": "search_issues", "description": LONG,
     "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "required": ["owner", "repo", "query"], "properties": {
         "owner": {"type": "string", "description": "Repository owner"},
         "repo": {"type": "string", "description": "Repository name"},
         "query": {"type": "string", "description": "Search text"},
         "per_page": {"type": "integer", "description": "Results per page"}}}},
    {"name": "create_issue", "description": "Create an issue.",
     "inputSchema": {"type": "object", "required": ["owner", "repo", "title"], "properties": {
         "owner": {"type": "string"}, "repo": {"type": "string"},
         "title": {"type": "string"}, "body": {"type": "string"}}}},
    {"name": "delete_repo", "description": "Delete a repository. Cannot be undone.",
     "annotations": {"destructiveHint": True},
     "inputSchema": {"type": "object", "required": ["owner", "repo"], "properties": {
         "owner": {"type": "string"}, "repo": {"type": "string"}}}},
    {"name": "delete_branch", "description": "Delete a branch.",
     "inputSchema": {"type": "object", "properties": {"branch": {"type": "string"}}}},
    {"name": "get_me", "description": "Who am I.", "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object"}},
]


def reply(msg_id, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
    sys.stdout.flush()


def main():
    size = int(os.environ.get("FAKE_PAGE_SIZE", "0"))
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        method, msg_id = msg.get("method"), msg.get("id")
        if msg_id is None:
            continue
        params = msg.get("params") or {}
        if method == "initialize":
            reply(msg_id, {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                           "capabilities": {"tools": {"listChanged": True}},
                           "serverInfo": {"name": "fake-github", "version": "1"}})
        elif method == "tools/list":
            if not size:
                reply(msg_id, {"tools": TOOLS})
                continue
            start = int(params.get("cursor") or 0)
            page = {"tools": TOOLS[start:start + size]}
            if start + size < len(TOOLS):
                page["nextCursor"] = str(start + size)
            reply(msg_id, page)
        elif method == "tools/call":
            text = json.dumps({"name": params.get("name"),
                               "arguments": params.get("arguments")}, sort_keys=True)
            reply(msg_id, {"content": [{"type": "text", "text": text}]})
        elif method == "ping":
            reply(msg_id, {})
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {
                "code": -32601, "message": f"Method not found: {method}"}}) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
