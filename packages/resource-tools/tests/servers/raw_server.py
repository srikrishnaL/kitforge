"""A raw stdio MCP server with resources, resource templates and prompts, for tests.

Environment: NO_TOOLS=1 (no tools capability; tools/list is an unknown method),
NO_PROMPTS=1 (no prompts capability), NO_TEMPLATES=1 (resources/templates/list is unknown),
CLASH=1 (the server has a read_resource tool of its own), PAGE=N (page resources/list by N),
SLOW_READ=1 (sleep 2s before answering resources/read), LOG (file to append each message to).
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from servers_data import PNG, RESOURCES, TEMPLATES  # noqa: E402

LOG = os.environ.get("LOG")
PAGE = int(os.environ.get("PAGE", "0"))

CONTENTS = {
    "docs://guide/intro": [{"uri": "docs://guide/intro", "mimeType": "text/markdown",
                            "text": "# Intro\nInstall with pip."}],
    "docs://logo.png": [{"uri": "docs://logo.png", "mimeType": "image/png", "blob": PNG}],
    "docs://data.bin": [{"uri": "docs://data.bin", "mimeType": "application/octet-stream",
                         "blob": "AAECAwQF"}],
    "docs://pair": [{"uri": "docs://pair/a", "text": "first"},
                    {"uri": "docs://pair/b", "text": "second"}],
}


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def result(rid, params, body):
    meta = params.get("_meta") or {}
    if str(meta.get("io.modelcontextprotocol/protocolVersion", "")) >= "2026-07-28":
        body = dict(body, resultType="complete")
        if msg.get("method", "").endswith("/list") or msg.get("method") in (
                "server/discover", "resources/read"):
            body.setdefault("ttlMs", 0)
            body.setdefault("cacheScope", "private")
    send({"jsonrpc": "2.0", "id": rid, "result": body})


def error(rid, code, message):
    send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})


for line in sys.stdin:
    if not line.strip():
        continue
    msg = json.loads(line)
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps(msg) + "\n")
    method, rid = msg.get("method"), msg.get("id")
    params = msg.get("params") or {}
    caps = {"resources": {}}
    if not os.environ.get("NO_TOOLS"):
        caps["tools"] = {}
    if not os.environ.get("NO_PROMPTS"):
        caps["prompts"] = {}
    if method in ("initialize", "server/discover"):
        body = {"capabilities": caps, "serverInfo": {"name": "docs", "version": "1.0"}}
        if method == "initialize":
            body["protocolVersion"] = params.get("protocolVersion", "2025-06-18")
        else:
            body["supportedVersions"] = ["2026-07-28"]
        result(rid, params, body)
    elif method == "tools/list" and "tools" in caps:
        tools = [{"name": "search", "description": "Search the docs.",
                  "inputSchema": {"type": "object"}}]
        if os.environ.get("CLASH"):
            tools.append({"name": "read_resource", "description": "Server's own.",
                          "inputSchema": {"type": "object"}})
        result(rid, params, {"tools": tools})
    elif method == "tools/call" and "tools" in caps:
        result(rid, params, {"content": [{"type": "text",
                                          "text": "server:" + params.get("name", "")}]})
    elif method == "resources/list":
        items = RESOURCES
        out = {}
        if PAGE:
            start = int(params.get("cursor") or 0)
            items = RESOURCES[start:start + PAGE]
            if start + PAGE < len(RESOURCES):
                out["nextCursor"] = str(start + PAGE)
        out["resources"] = items
        result(rid, params, out)
    elif method == "resources/templates/list" and not os.environ.get("NO_TEMPLATES"):
        result(rid, params, {"resourceTemplates": TEMPLATES})
    elif method == "resources/read":
        if os.environ.get("SLOW_READ"):
            time.sleep(2)
        uri = params.get("uri")
        if uri in CONTENTS:
            result(rid, params, {"contents": CONTENTS[uri]})
        elif uri == "docs://empty":
            result(rid, params, {"contents": []})
        else:
            error(rid, -32002, f"Resource not found: {uri}")
    elif method == "prompts/list" and "prompts" in caps:
        result(rid, params, {"prompts": [
            {"name": "review", "description": "Review a file.",
             "arguments": [{"name": "path", "required": True, "description": "File to review"},
                           {"name": "depth"}]},
            {"name": "hello"}]})
    elif method == "prompts/get" and "prompts" in caps:
        args = params.get("arguments") or {}
        if params.get("name") == "hello":
            result(rid, params, {"messages": []})
        elif params.get("name") != "review":
            error(rid, -32602, f"Unknown prompt: {params.get('name')}")
        elif "path" not in args:
            error(rid, -32602, "Missing required argument: path")
        else:
            result(rid, params, {"description": "Code review", "messages": [
                {"role": "user", "content": {"type": "text",
                                             "text": f"Review {args['path']} at depth "
                                                     f"{args.get('depth', '1')}."}},
                {"role": "user", "content": {"type": "resource", "resource": {
                    "uri": "docs://guide/intro", "text": "# Intro"}}},
                {"role": "assistant", "content": {"type": "image", "data": PNG,
                                                  "mimeType": "image/png"}},
            ]})
    elif method == "ping":
        result(rid, params, {})
    elif rid is not None:
        error(rid, -32601, "Method not found")
