"""A raw stdio MCP server for tests. It appends "start <pid>" and "exit <pid>" to $FAKE_LOG,
reads its tool names from $FAKE_TOOLS (a file, one name per line, re-read at start), and
refuses tool calls that come before notifications/initialized (unless the client is a
2026-07-28 one, which sends no initialize)."""

import json
import os
import sys
import time

LOG = os.environ.get("FAKE_LOG")
TOOLS_FILE = os.environ.get("FAKE_TOOLS")
PAGE = int(os.environ.get("FAKE_PAGE", "0") or 0)


def note(text):
    if LOG:
        with open(LOG, "a") as f:
            f.write(f"{text} {os.getpid()}\n")


def tool_names():
    if TOOLS_FILE and os.path.exists(TOOLS_FILE):
        with open(TOOLS_FILE) as f:
            return [line.strip() for line in f if line.strip()]
    return ["echo", "slow", "crash", "ask"]


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def reply(rid, result):
    send({"jsonrpc": "2.0", "id": rid, "result": result})


def main():
    note("start")
    names = tool_names()
    initialized = False
    stateless = False
    level = None
    backlog = []

    def lines():
        while True:
            if backlog:
                yield backlog.pop(0)
                continue
            line = sys.stdin.readline()
            if not line:
                return
            yield line

    for line in lines():
        msg = json.loads(line)
        method, rid = msg.get("method"), msg.get("id")
        params = msg.get("params") or {}
        if VERSION in (params.get("_meta") or {}):
            stateless = True
        if method == "initialize":
            note("initialize " + params.get("protocolVersion", ""))
            reply(rid, {"protocolVersion": params.get("protocolVersion"),
                        "capabilities": {"tools": {}, "prompts": {}, "resources":
                                         {"subscribe": True}, "logging": {}},
                        "serverInfo": {"name": "fake", "version": "1.0"},
                        "instructions": "Use echo."})
        elif method == "notifications/initialized":
            initialized = True
            note("initialized")
        elif method == "logging/setLevel":
            level = params.get("level")
            note("level " + str(level))
            reply(rid, {})
        elif method == "server/discover":
            reply(rid, {"supportedVersions": ["2026-07-28"], "capabilities": {"tools": {}},
                        "serverInfo": {"name": "fake", "version": "1.0"},
                        "resultType": "complete"})
        elif method == "tools/list":
            tools = [{"name": n, "inputSchema": {"type": "object"}} for n in names]
            if PAGE:
                start = int(params.get("cursor") or 0)
                result = {"tools": tools[start:start + PAGE]}
                if start + PAGE < len(tools):
                    result["nextCursor"] = str(start + PAGE)
            else:
                result = {"tools": tools}
            if stateless:
                result["resultType"] = "complete"
            reply(rid, result)
        elif method == "prompts/list":
            reply(rid, {"prompts": [{"name": "hello"}]})
        elif method == "resources/list":
            reply(rid, {"resources": []})
        elif method == "resources/subscribe":
            reply(rid, {})
        elif method == "tools/call":
            if not (initialized or stateless):
                send({"jsonrpc": "2.0", "id": rid,
                      "error": {"code": -32002, "message": "not initialized"}})
                continue
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "crash":
                note("crash")
                sys.exit(3)
            if name == "slow":
                time.sleep(float(args.get("seconds", 1)))
            if name == "ask":
                send({"jsonrpc": "2.0", "id": "srv-1", "method": "roots/list"})
                while True:  # requests that come meanwhile wait their turn
                    answer = json.loads(sys.stdin.readline())
                    if answer.get("id") == "srv-1" and "method" not in answer:
                        break
                    backlog.append(json.dumps(answer))
                text = json.dumps(answer.get("result"))
            else:
                text = f"{name}:{args.get('text', '')}:{os.getpid()}"
            result = {"content": [{"type": "text", "text": text}]}
            if stateless:
                result["resultType"] = "complete"
            reply(rid, result)
        elif rid is not None:
            send({"jsonrpc": "2.0", "id": rid,
                  "error": {"code": -32601, "message": f"no method {method}"}})
    note("exit")


VERSION = "io.modelcontextprotocol/protocolVersion"

if __name__ == "__main__":
    main()
