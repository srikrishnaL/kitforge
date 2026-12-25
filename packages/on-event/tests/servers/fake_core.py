"""A fake 2026-07-28 MCP server with the Events extension, shared by the stdio and HTTP fakes.

Events live in a JSON file (a list of {"eventId", "data", "label"?}) that tests append to;
the cursor is "c<N>": the number of events in the file already examined.
"""

import json
import os
import threading
import time

EXT = "io.modelcontextprotocol/events"
SUB = "io.modelcontextprotocol/subscriptionId"

EVENT_TYPES = [
    {
        "name": "item.created",
        "description": "Fires when an item is created",
        "delivery": ["poll", "push"],
        "inputSchema": {"type": "object", "properties": {
            "label": {"type": "string", "x-mcp-header": "Label"},
            "level": {"type": "string", "enum": ["low", "high"]},
        }},
        "payloadSchema": {"type": "object", "properties": {"title": {"type": "string"}}},
    },
    {
        "name": "repo.pushed",
        "description": "Fires on a push",
        "delivery": ["poll"],
        "inputSchema": {"type": "object", "properties": {"repo": {"type": "string"}},
                        "required": ["repo"]},
    },
    {"name": "webhook.only", "delivery": ["webhook"], "inputSchema": {"type": "object"}},
]


class RpcError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.error = {"code": code, "message": message}
        if data is not None:
            self.error["data"] = data


def config_from_env():
    return {
        "events_file": os.environ.get("FAKE_EVENTS", ""),
        "delivery": os.environ.get("FAKE_DELIVERY", "poll,push").split(","),
        "next_poll_ms": int(os.environ.get("FAKE_NEXT_POLL_MS", "10")),
        "page": int(os.environ.get("FAKE_PAGE", "2")),
        "forbid": os.environ.get("FAKE_FORBID") == "1",
        "no_events": os.environ.get("FAKE_NO_EVENTS") == "1",
        "legacy": os.environ.get("FAKE_LEGACY") == "1",
        "terminate_after": int(os.environ.get("FAKE_TERMINATE_AFTER", "0")),
        "exit_after": int(os.environ.get("FAKE_EXIT_AFTER", "0")),
        "exit_mark": os.environ.get("FAKE_EXIT_MARK", ""),
        "end_after": int(os.environ.get("FAKE_END_AFTER", "0")),
        "end_mark": os.environ.get("FAKE_END_MARK", ""),
        "heartbeat_ms": int(os.environ.get("FAKE_HEARTBEAT_MS", "50")),
        "log": os.environ.get("FAKE_LOG", ""),
        "stream_error": os.environ.get("FAKE_STREAM_ERROR") == "1",
    }


def load_events(cfg):
    try:
        with open(cfg["events_file"], encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def log(cfg, entry):
    if cfg.get("log"):
        with open(cfg["log"], "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


def types(cfg):
    out = json.loads(json.dumps(EVENT_TYPES))
    out[0]["delivery"] = cfg["delivery"]
    return out


def occurrence(i, ev):
    return {"eventId": ev["eventId"], "name": "item.created",
            "timestamp": "2026-12-25T08:00:%02dZ" % (i % 60), "data": ev.get("data", {})}


def matches(ev, args):
    label = (args or {}).get("label")
    return label is None or ev.get("label") == label


def check_subscription(cfg, params, mode):
    name = params.get("name")
    etype = next((t for t in types(cfg) if t["name"] == name), None)
    if etype is None:
        raise RpcError(-32023, "NotFound", {"kind": "event"})
    if mode not in etype["delivery"]:
        raise RpcError(-32026, "Unsupported", {"feature": "deliveryMode", "value": mode})
    if cfg["forbid"]:
        raise RpcError(-32024, "Forbidden", {"reason": "Access revoked"})
    if etype["name"] == "repo.pushed" and "repo" not in (params.get("arguments") or {}):
        raise RpcError(-32602, "InvalidParams")
    return etype


def parse_cursor(cursor, total):
    """(position, truncated)"""
    if cursor is None:
        return total, False
    if isinstance(cursor, str) and cursor.startswith("c") and cursor[1:].isdigit():
        n = int(cursor[1:])
        if n <= total:
            return n, False
    return total, True


def handle(cfg, msg):
    """Answer one request (not events/stream). Returns the result dict."""
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "server/discover":
        if cfg["legacy"]:
            raise RpcError(-32601, "Method not found")
        caps = {"tools": {}}
        if not cfg["no_events"]:
            caps["extensions"] = {EXT: {}}
        return {"resultType": "complete", "supportedVersions": ["2026-07-28"],
                "capabilities": caps, "ttlMs": 0, "cacheScope": "private",
                "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "fake-events", "version": "1"}}}
    if method == "events/list":
        all_types = types(cfg)
        if params.get("cursor") == "p2":
            return {"resultType": "complete", "events": all_types[2:]}
        return {"resultType": "complete", "events": all_types[:2], "nextCursor": "p2"}
    if method == "events/poll":
        check_subscription(cfg, params, "poll")
        events = load_events(cfg)
        pos, truncated = parse_cursor(params.get("cursor"), len(events))
        if params.get("cursor") is None or truncated:
            return {"resultType": "complete", "events": [], "cursor": "c%d" % len(events),
                    "truncated": truncated, "hasMore": False, "nextPollMs": cfg["next_poll_ms"]}
        page = int(params.get("maxEvents") or cfg["page"])
        chunk = events[pos:pos + page]
        out = [occurrence(pos + i, ev) for i, ev in enumerate(chunk)
               if matches(ev, params.get("arguments"))]
        end = pos + len(chunk)
        return {"resultType": "complete", "events": out, "cursor": "c%d" % end,
                "truncated": False, "hasMore": end < len(events), "nextPollMs": cfg["next_poll_ms"]}
    raise RpcError(-32601, "Method not found: %s" % method)


def run_stream(cfg, msg, send, stop):
    """Push events for one events/stream request until ``stop`` is set.

    ``send(message)`` writes one JSON-RPC message; it returns False once the client is gone.
    Returns "terminated", "ended", "exit" or "stopped".
    """
    params = msg.get("params") or {}
    rid = msg["id"]
    meta = {SUB: rid}
    events = load_events(cfg)
    pos, truncated = parse_cursor(params.get("cursor"), len(events))
    hb = cfg["heartbeat_ms"]
    if not send({"jsonrpc": "2.0", "method": "notifications/events/active", "params": {
            "cursor": "c%d" % pos, "truncated": truncated, "heartbeatMs": hb, "_meta": meta}}):
        return "stopped"
    if cfg.get("silent"):
        stop.wait()
        return "stopped"
    if cfg["stream_error"]:
        send({"jsonrpc": "2.0", "method": "notifications/events/error", "params": {
            "error": {"code": -32603, "message": "UpstreamError", "data": {"reason": "503"}},
            "_meta": meta}})
    sent = 0
    last = time.monotonic()
    while not stop.is_set():
        events = load_events(cfg)
        while pos < len(events):
            ev = events[pos]
            pos += 1
            if not matches(ev, params.get("arguments")):
                continue
            occ = occurrence(pos - 1, ev)
            occ["cursor"] = "c%d" % pos
            occ["_meta"] = meta
            if not send({"jsonrpc": "2.0", "method": "notifications/events/event", "params": occ}):
                return "stopped"
            last = time.monotonic()
            sent += 1
            if cfg["terminate_after"] and sent >= cfg["terminate_after"]:
                send({"jsonrpc": "2.0", "method": "notifications/events/terminated", "params": {
                    "error": {"code": -32024, "message": "Forbidden",
                              "data": {"reason": "Access revoked"}}, "_meta": meta}})
                return "terminated"
            if cfg["exit_after"] and sent >= cfg["exit_after"] and not _marked(cfg["exit_mark"]):
                return "exit"
            if cfg["end_after"] and sent >= cfg["end_after"] and not _marked(cfg["end_mark"]):
                send({"jsonrpc": "2.0", "id": rid, "result": {"resultType": "complete", "_meta": meta}})
                return "ended"
        if (time.monotonic() - last) * 1000 >= hb:
            if not send({"jsonrpc": "2.0", "method": "notifications/events/heartbeat",
                         "params": {"cursor": "c%d" % pos, "_meta": meta}}):
                return "stopped"
            last = time.monotonic()
        stop.wait(0.02)
    return "stopped"


def _marked(path):
    """True if the mark exists; otherwise create it (so a crash happens only once)."""
    if not path:
        return False
    if os.path.exists(path):
        return True
    open(path, "w").close()
    return False


def new_stop():
    return threading.Event()
