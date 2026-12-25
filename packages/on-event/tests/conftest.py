import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SERVERS = Path(__file__).parent / "servers"
sys.path.insert(0, str(SERVERS))

STDIO = [sys.executable, str(SERVERS / "events_stdio.py")]


class Env:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.events_file = tmp_path / "events.json"
        self.events_file.write_text("[]")
        self.state_dir = tmp_path / "state"
        self.log_file = tmp_path / "requests.jsonl"
        self.env = dict(os.environ)
        self.env.update({"FAKE_EVENTS": str(self.events_file), "FAKE_LOG": str(self.log_file),
                         "MCP_ON_EVENT_STATE_DIR": str(self.state_dir),
                         "PYTHONIOENCODING": "utf-8"})

    def add(self, *events):
        current = json.loads(self.events_file.read_text())
        for ev in events:
            current.append(ev if isinstance(ev, dict) else {"eventId": ev, "data": {"title": ev}})
        tmp = self.events_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(current))
        os.replace(tmp, self.events_file)

    def cli(self, *args, server=True, extra_env=None, timeout=60):
        env = dict(self.env)
        env.update(extra_env or {})
        argv = [sys.executable, "-m", "on_event", *args]
        if server is True:
            argv += ["--", *STDIO]
        return subprocess.run(argv, capture_output=True, text=True, env=env, timeout=timeout,
                              encoding="utf-8")

    def start(self, *args, server=True, extra_env=None):
        env = dict(self.env)
        env.update(extra_env or {})
        argv = [sys.executable, "-m", "on_event", *args]
        if server is True:
            argv += ["--", *STDIO]
        return subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=env, encoding="utf-8")

    def state(self):
        files = list(self.state_dir.glob("*.json"))
        assert len(files) == 1, files
        return json.loads(files[0].read_text())

    def requests(self):
        if not self.log_file.exists():
            return []
        return [json.loads(line) for line in self.log_file.read_text().splitlines()]


def wait_for(predicate, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)
