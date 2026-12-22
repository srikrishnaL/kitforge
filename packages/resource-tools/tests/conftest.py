import json
import os
import subprocess
import sys
import threading
import queue
from pathlib import Path

import pytest

SERVER = str(Path(__file__).parent / "servers" / "raw_server.py")


class Proxy:
    """Runs `mcp-resource-tools proxy` in front of the raw test server and talks to it."""

    def __init__(self, args=(), env=None):
        e = dict(os.environ, **(env or {}))
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "resource_tools", "proxy", *args, "--", sys.executable, SERVER],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e)
        self.out: "queue.Queue[dict]" = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            if line.strip():
                self.out.put(json.loads(line))

    def send(self, msg):
        self.proc.stdin.write(json.dumps(msg).encode() + b"\n")
        self.proc.stdin.flush()

    def recv(self, timeout=10):
        return self.out.get(timeout=timeout)

    def request(self, rid, method, params=None):
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        return self.recv()

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        return self.proc.stderr.read().decode()


@pytest.fixture
def proxy():
    made = []

    def start(args=(), env=None):
        p = Proxy(args, env)
        made.append(p)
        return p

    yield start
    for p in made:
        if p.proc.poll() is None:
            p.proc.kill()
            p.proc.wait()
