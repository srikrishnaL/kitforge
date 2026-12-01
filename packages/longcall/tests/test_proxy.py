"""`longcall proxy` around a real stdio server process."""

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

SERVER = str(Path(__file__).parent / "servers" / "slow_server.py")


class Session:
    def __init__(self, *flags, proxy=True):
        cmd = [sys.executable, SERVER]
        if proxy:
            cmd = [sys.executable, "-m", "longcall", "proxy", *flags, "--", *cmd]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE)
        self.next_id = 0

    def write(self, msg):
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        self.proc.stdin.flush()

    def read(self):
        line = self.proc.stdout.readline()
        assert line, self.proc.stderr.read().decode()
        return json.loads(line)

    def request(self, method, params=None):
        self.next_id += 1
        self.write({"jsonrpc": "2.0", "id": self.next_id, "method": method,
                    "params": params or {}})
        return self.next_id

    def send(self, method, params=None):
        rid = self.request(method, params)
        reply = self.read()
        assert reply["id"] == rid
        return reply

    def init(self):
        self.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "t", "version": "0"}})
        self.write({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def tools(self):
        names, cursor = [], None
        while True:
            result = self.send("tools/list", {"cursor": cursor} if cursor else {})["result"]
            names += [t["name"] for t in result["tools"]]
            cursor = result.get("nextCursor")
            if not cursor:
                return names

    def call(self, name, **arguments):
        return self.send("tools/call", {"name": name, "arguments": arguments})

    def close(self):
        self.proc.stdin.close()
        code = self.proc.wait(timeout=30)
        log = self.proc.stderr.read().decode()
        assert code == 0, log
        return log


@pytest.fixture
def session():
    made = []

    def make(*flags, **kw):
        s = Session(*flags, **kw)
        made.append(s)
        s.init()
        return s

    yield make
    for s in made:
        if s.proc.poll() is None:
            s.proc.kill()
            s.proc.wait()


def text(reply):
    return reply["result"]["content"][0]["text"]


def job_of(reply):
    return reply["result"]["_meta"]["longcall"]["job_id"]


def test_fast_calls_are_unchanged(session):
    plain = session(proxy=False)
    proxied = session("--timeout", "5")
    for s in (plain, proxied):
        assert s.call("echo", text="hi") == {"jsonrpc": "2.0", "id": s.next_id,
                                             "result": {"content": [{"type": "text", "text": "hi"}]}}
    plain.close()
    assert proxied.close() == ""


def test_tool_list_gets_the_result_tool_once_at_the_end(session):
    s = session()
    assert s.tools() == ["echo", "sleep", "report", "fail", "progress", "cancelled",
                         "longcall_result"]
    s.close()


def test_slow_call_becomes_a_job_and_its_result_is_fetched(session):
    s = session("--timeout", "0.3")
    started = time.monotonic()
    reply = s.call("sleep", seconds=1.2, text="all rows")
    assert time.monotonic() - started < 1.0
    assert "still running" in text(reply) and "longcall_result" in text(reply)
    job = job_of(reply)
    # meanwhile other calls work
    assert text(s.call("echo", text="still here")) == "still here"
    fetched = s.call("longcall_result", job_id=job)  # waits up to 0.3s
    while "still running" in text(fetched):
        fetched = s.call("longcall_result", job_id=job)
    assert text(fetched) == "all rows"
    log = s.close()
    assert f"sleep still running after 0.3s; answered with job {job}" in log
    assert f"(job {job})" in log.splitlines()[-1]


def test_structured_results_come_back_whole(session):
    s = session("--timeout", "0.2")
    s.tools()
    reply = s.call("report", seconds=0.5)
    assert reply["result"]["isError"] is True  # report has an outputSchema
    fetched = s.call("longcall_result", job_id=job_of(reply), wait_seconds=2)
    while "still running" in text(fetched):
        fetched = s.call("longcall_result", job_id=job_of(reply))
    assert fetched["result"] == {"content": [{"type": "text", "text": '{"rows": 3}'}],
                                 "structuredContent": {"rows": 3}}
    s.close()


def test_server_error_after_the_deadline(session):
    s = session("--timeout", "0.2")
    job = job_of(s.call("fail", seconds=0.4))
    fetched = s.call("longcall_result", job_id=job)
    while "still running" in text(fetched):
        fetched = s.call("longcall_result", job_id=job)
    assert fetched["result"]["isError"] is True and "disk full" in text(fetched)
    s.close()


def test_error_mode_cancels_on_the_server(session):
    s = session("--mode", "error", "--timeout", "0.2")
    reply = s.call("sleep", seconds=5)
    assert reply["result"]["isError"] is True
    assert "timed out after 0.2s" in text(reply)
    assert json.loads(text(s.call("cancelled"))) == ["longcall-1"]
    assert "longcall_result" not in s.tools()
    log = s.close()
    assert "sleep timed out after 0.2s; cancelled it" in log


def test_per_tool_off_passes_slow_calls_through(session):
    s = session("--timeout", "0.1", "--tool", "sleep=off")
    assert text(s.call("sleep", seconds=0.4)) == "sleep done after 0.4s"
    s.close()


def test_progress_reaches_the_client_while_it_waits(session):
    s = session("--timeout", "5")
    rid = s.request("tools/call", {"name": "progress", "arguments": {"seconds": 0.3},
                                   "_meta": {"progressToken": "tok"}})
    seen = []
    while True:
        msg = s.read()
        if msg.get("method") == "notifications/progress":
            seen.append(msg["params"]["progressToken"])
            continue
        assert msg["id"] == rid
        break
    assert seen and set(seen) == {"tok"}
    s.close()


def test_client_cancel_reaches_the_server_with_the_proxy_id(session):
    s = session("--timeout", "5")
    rid = s.request("tools/call", {"name": "sleep", "arguments": {"seconds": 5}})
    s.write({"jsonrpc": "2.0", "method": "notifications/cancelled",
             "params": {"requestId": rid, "reason": "user stopped"}})
    time.sleep(0.2)
    assert json.loads(text(s.call("cancelled"))) == ["longcall-1"]
    s.close()


def test_quiet_and_log_file(session, tmp_path):
    log = tmp_path / "longcall.log"
    s = session("--timeout", "0.1", "--log", str(log))
    s.call("sleep", seconds=0.3)
    time.sleep(0.4)
    assert s.close() == ""
    assert "answered with job" in log.read_text()
    q = session("--timeout", "0.1", "--quiet")
    q.call("sleep", seconds=0.2)
    assert q.close() == ""


def test_missing_server_command_reports_and_fails():
    res = subprocess.run([sys.executable, "-m", "longcall", "proxy", "--",
                          "no-such-mcp-server-xyz"], capture_output=True, text=True,
                         input="", timeout=30)
    assert res.returncode == 127
    assert "can't start no-such-mcp-server-xyz" in res.stderr
