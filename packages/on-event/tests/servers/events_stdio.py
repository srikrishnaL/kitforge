"""Fake stdio MCP server with MCP Events (see fake_core)."""

import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fake_core  # noqa: E402

cfg = fake_core.config_from_env()
lock = threading.Lock()
streams = {}


def send(msg):
    with lock:
        try:
            sys.stdout.write(json.dumps(msg) + "\n")
            sys.stdout.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False


def stream_thread(msg, stop):
    outcome = fake_core.run_stream(cfg, msg, send, stop)
    if outcome == "exit":
        os._exit(7)


print("fake events server starting (not JSON-RPC)", flush=True)  # stdout noise is skipped
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    fake_core.log(cfg, {"method": msg.get("method"), "params": msg.get("params")})
    method = msg.get("method")
    if method == "notifications/cancelled":
        stop = streams.pop((msg.get("params") or {}).get("requestId"), None)
        if stop:
            stop.set()
        continue
    if "id" not in msg:
        continue
    if method == "events/stream":
        try:
            fake_core.check_subscription(cfg, msg.get("params") or {}, "push")
        except fake_core.RpcError as exc:
            send({"jsonrpc": "2.0", "id": msg["id"], "error": exc.error})
            continue
        stop = fake_core.new_stop()
        streams[msg["id"]] = stop
        threading.Thread(target=stream_thread, args=(msg, stop), daemon=True).start()
        continue
    try:
        send({"jsonrpc": "2.0", "id": msg["id"], "result": fake_core.handle(cfg, msg)})
    except fake_core.RpcError as exc:
        send({"jsonrpc": "2.0", "id": msg["id"], "error": exc.error})
