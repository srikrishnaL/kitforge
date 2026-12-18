import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

SERVER = str(Path(__file__).parent / "servers" / "fake_server.py")


class Client:
    """A line-based MCP client talking to ``mcp-ondemand run`` in a subprocess."""

    def __init__(self, env, *flags, server=None):
        cmd = [sys.executable, "-m", "ondemand", "run", "--quiet", *flags, "--",
               *(server or [sys.executable, SERVER])]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=env)
        self.inbox = queue.Queue()
        self.next_id = 0
        self.notes = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.inbox.put(json.loads(line))
        self.inbox.put(None)

    def write(self, msg):
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        self.proc.stdin.flush()

    def read(self, timeout=15):
        msg = self.inbox.get(timeout=timeout)
        assert msg is not None, self.proc.stderr.read().decode()
        return msg

    def request(self, method, params=None):
        self.next_id += 1
        self.write({"jsonrpc": "2.0", "id": self.next_id, "method": method,
                    "params": params or {}})
        return self.next_id

    def send(self, method, params=None, timeout=15):
        rid = self.request(method, params)
        while True:
            msg = self.read(timeout)
            if msg.get("id") == rid and "method" not in msg:
                return msg
            self.notes.append(msg)

    def init(self, version="2025-06-18"):
        reply = self.send("initialize", {"protocolVersion": version, "capabilities": {},
                                         "clientInfo": {"name": "t", "version": "0"}})
        self.write({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return reply

    def tools(self, params=None):
        return [t["name"] for t in self.send("tools/list", params)["result"]["tools"]]

    def call(self, name, **arguments):
        return self.send("tools/call", {"name": name, "arguments": arguments})

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        return self.proc.returncode


class Env:
    def __init__(self, tmp_path, monkeypatch):
        self.log = tmp_path / "server.log"
        self.tools_file = tmp_path / "tools.txt"
        self.cache = tmp_path / "cache"
        self.env = dict(__import__("os").environ, FAKE_LOG=str(self.log),
                        FAKE_TOOLS=str(self.tools_file), MCP_ONDEMAND_CACHE=str(self.cache))
        self.tools_file.write_text("echo\nslow\ncrash\nask\n")
        self.clients = []

    def client(self, *flags, **kw):
        c = Client(self.env, *flags, **kw)
        self.clients.append(c)
        return c

    def events(self):
        if not self.log.exists():
            return []
        return [line.split(" ")[0] if not line.startswith("initialize") else line.rsplit(" ", 1)[0]
                for line in self.log.read_text().splitlines()]

    def starts(self):
        return self.events().count("start")

    def wait_for(self, check, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if check():
                return True
            time.sleep(0.05)
        return check()


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    yield e
    for c in e.clients:
        if c.proc.poll() is None:
            c.close()
