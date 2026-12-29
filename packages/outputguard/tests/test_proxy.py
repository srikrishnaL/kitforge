import io
import json
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

from mcp_outputguard.proxy import GuardProxy

SERVER = str(Path(__file__).parent / "servers" / "strict_server.py")
sys.path.insert(0, str(Path(__file__).parent / "servers"))
from strict_server import RESULTS, TOOLS  # noqa: E402


class Session:
    def __init__(self, *flags):
        cmd = [sys.executable, "-m", "mcp_outputguard", "proxy", *flags, "--",
               sys.executable, SERVER]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE)
        self.next_id = 0

    def send(self, method, params=None):
        self.next_id += 1
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.next_id,
                                           "method": method, "params": params or {}}) + "\n")
                              .encode())
        self.proc.stdin.flush()
        reply = json.loads(self.proc.stdout.readline())
        assert reply["id"] == self.next_id
        return reply["result"]

    def call(self, name):
        return self.send("tools/call", {"name": name, "arguments": {}})

    def close(self):
        self.proc.stdin.close()
        code = self.proc.wait(timeout=30)
        log = self.proc.stderr.read().decode()
        assert code == 0, log
        return log


@pytest.fixture
def session():
    made = []

    def make(*flags):
        s = Session(*flags)
        made.append(s)
        s.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "t", "version": "0"}})
        return s

    yield make
    for s in made:
        if s.proc.poll() is None:
            s.proc.kill()
            s.proc.wait()


def check(schema, value):
    jsonschema.validators.validator_for(schema)(schema).validate(value)


def test_every_result_matches_the_schema_the_client_got(session):
    s = session()
    tools = {t["name"]: t for t in s.send("tools/list")["tools"]}
    for name in RESULTS:
        result = s.call(name)
        schema = tools[name].get("outputSchema")
        if schema is not None and not result.get("isError"):
            check(schema, result["structuredContent"])
    log = s.close()
    assert "mcp-outputguard: relaxed the output schema of 5 tools" in log
    assert "update_issue" not in log  # the relaxed schema already takes the extra field


def test_rewrites(session):
    s = session()
    s.send("tools/list")
    assert s.call("update_issue")["structuredContent"] == {
        "changes": {"status": "resolved", "priority": "high"}}
    assert s.call("search")["structuredContent"] == {"rows": [1, 2]}
    assert s.call("describe") == {"isError": True, "content": [
        {"type": "text", "text": "Not a project."},
        {"type": "text", "text": '{"error": {"code": "NO_PROJECT", "message": "Not a project."}}'}]}
    assert s.call("stats")["structuredContent"] == {"name": "x"}
    assert s.call("legacy")["structuredContent"] == {"ok": True}
    assert s.call("echo") == RESULTS["echo"]
    log = s.close()
    assert "mcp-outputguard: describe: isError result: removed structuredContent" in log
    assert ("mcp-outputguard: stats: structuredContent: left out /count (/count must be "
            "integer or null, got string)") in log


def test_strip_removes_schemas(session):
    s = session("--schemas", "strip", "--quiet")
    tools = s.send("tools/list")["tools"]
    assert all("outputSchema" not in t for t in tools)
    assert s.call("stats")["structuredContent"] == {"count": "5", "name": "x"}
    assert "structuredContent" not in s.call("describe")
    assert s.close() == ""


def test_keep_leaves_schemas_and_repairs_against_them(session):
    s = session("--schemas", "keep")
    assert s.send("tools/list")["tools"] == TOOLS
    assert s.call("update_issue")["structuredContent"] == {"changes": {"status": "resolved"}}
    s.close()


def test_calls_before_any_listing_still_fix_error_results(session):
    s = session()
    assert "structuredContent" not in s.call("describe")
    assert s.call("stats") == RESULTS["stats"]  # no schema known: left alone
    s.close()


def test_hooks_ignore_other_messages():
    proxy = GuardProxy(quiet=True)
    note = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
    assert proxy.to_client(note) == (note, [])
    stray = {"jsonrpc": "2.0", "id": 9, "result": {}}
    assert proxy.to_client(stray) == (stray, [])
    proxy.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    odd = {"jsonrpc": "2.0", "id": 1, "result": {"tools": "nope"}}
    assert proxy.to_client(odd) == (odd, [])
    proxy.to_server({"jsonrpc": "2.0", "id": "1", "method": "tools/call",
                     "params": {"name": "x"}})
    err = {"jsonrpc": "2.0", "id": "1", "error": {"code": -1, "message": "x"}}
    assert proxy.to_client(err) == (err, [])


def test_list_pages_and_relisting_update_schemas():
    proxy = GuardProxy(log=io.StringIO())
    for i, schema in enumerate([{"type": "object", "required": ["a"]},
                                {"type": "object", "properties": {"a": {"type": "string"}}}]):
        proxy.to_server({"jsonrpc": "2.0", "id": i, "method": "tools/list"})
        msg, _ = proxy.to_client({"jsonrpc": "2.0", "id": i, "result": {
            "tools": [{"name": "t", "inputSchema": {}, "outputSchema": schema}],
            "nextCursor": "c", "ttlMs": 0}})
        assert msg["result"]["nextCursor"] == "c" and msg["result"]["ttlMs"] == 0
    assert proxy.client_schemas["t"]["properties"]["a"]["type"] == ["string", "null"]


def test_bad_mode():
    with pytest.raises(ValueError):
        GuardProxy(schemas="loose")
