import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SERVER = str(Path(__file__).parent / "servers" / "fake_server.py")


class Session:
    def __init__(self, *flags, env=None):
        cmd = [sys.executable, "-m", "mcp_tool_overrides", "proxy", *flags, "--",
               sys.executable, SERVER]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=dict(os.environ, **(env or {})))
        self.next_id = 0

    def raw(self, method, params=None):
        self.next_id += 1
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.next_id,
                                           "method": method, "params": params or {}}) + "\n")
                              .encode())
        self.proc.stdin.flush()
        reply = json.loads(self.proc.stdout.readline())
        assert reply["id"] == self.next_id
        return reply

    def send(self, method, params=None):
        return self.raw(method, params)["result"]

    def call(self, name, **arguments):
        result = self.send("tools/call", {"name": name, "arguments": arguments})
        return json.loads(result["content"][0]["text"])

    def close(self):
        self.proc.stdin.close()
        code = self.proc.wait(timeout=30)
        log = self.proc.stderr.read().decode()
        assert code == 0, log
        return log


@pytest.fixture
def session():
    made = []

    def make(*flags, env=None):
        s = Session(*flags, env=env)
        made.append(s)
        s.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "t", "version": "0"}})
        return s

    yield make
    for s in made:
        if s.proc.poll() is None:
            s.proc.kill()
            s.proc.wait()


def test_hidden_renamed_and_fixed(session):
    s = session("--hide", "delete_*", "--rename", "search_issues=find_issues",
                "--fix", "search_issues.owner=acme", "--fix", 'search_issues.repo="web"',
                "--default", "search_issues.per_page=20")
    tools = {t["name"]: t for t in s.send("tools/list")["tools"]}
    assert sorted(tools) == ["create_issue", "find_issues", "get_me"]
    props = tools["find_issues"]["inputSchema"]["properties"]
    assert sorted(props) == ["per_page", "query"] and props["per_page"]["default"] == 20
    assert s.call("find_issues", query="bug", owner="x") == {
        "name": "search_issues",
        "arguments": {"owner": "acme", "per_page": 20, "query": "bug", "repo": "web"}}
    log = s.close()
    assert "mcp-tool-overrides: listing 3 of 5 tools (2 hidden)" in log
    assert 'find_issues: owner is fixed to "acme"; ignored "x"' in log


def test_a_call_to_a_hidden_tool_never_reaches_the_server(session):
    s = session("--hide", "delete_repo")
    s.send("tools/list")
    reply = s.raw("tools/call", {"name": "delete_repo", "arguments": {"owner": "a", "repo": "b"}})
    assert reply["error"] == {"code": -32602, "message": "Unknown tool: delete_repo"}
    assert s.call("get_me") == {"name": "get_me", "arguments": {}}
    assert "refused a call to hidden tool 'delete_repo'" in s.close()


def test_read_only_mode(session):
    s = session("--read-only")
    assert [t["name"] for t in s.send("tools/list")["tools"]] == ["search_issues", "get_me"]
    assert "error" in s.raw("tools/call", {"name": "create_issue", "arguments": {}})
    s.close()


def test_pages_are_rewritten_one_by_one(session):
    s = session("--prefix", "gh_", "--hide", "delete_branch", env={"FAKE_PAGE_SIZE": "2"})
    seen, cursor = [], None
    while True:
        page = s.send("tools/list", {"cursor": cursor} if cursor else {})
        seen += [t["name"] for t in page["tools"]]
        cursor = page.get("nextCursor")
        if not cursor:
            break
    assert seen == ["gh_search_issues", "gh_create_issue", "gh_delete_repo", "gh_get_me"]
    assert s.call("gh_get_me")["name"] == "get_me"
    assert "on the first page" in s.close()


def test_rules_file(session, tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"only": ["create_issue"], "tools": {"create_issue": {
        "description": "Open an issue in acme/web.", "fixed": {"owner": "acme", "repo": "web"},
        "params": {"title": {"description": "One line, no prefix"}}}}}))
    s = session("--rules", str(rules), "--quiet")
    [tool] = s.send("tools/list")["tools"]
    assert tool["description"] == "Open an issue in acme/web."
    assert tool["inputSchema"]["required"] == ["title"]
    assert s.call("create_issue", title="t")["arguments"] == {
        "owner": "acme", "repo": "web", "title": "t"}
    assert s.close() == ""


def test_other_messages_pass_through_unchanged(session):
    s = session("--hide", "*")
    assert s.send("ping") == {}
    assert s.raw("nope")["error"]["code"] == -32601
    assert s.send("tools/list")["tools"] == []
    s.close()


def test_bad_rules_exit_2_with_a_message(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text('{"tools": {"a_*": {"name": "b"}}}')
    res = subprocess.run([sys.executable, "-m", "mcp_tool_overrides", "proxy", "--rules",
                          str(rules), "--", sys.executable, SERVER],
                         capture_output=True, text=True, timeout=30)
    assert res.returncode == 2
    assert "a pattern can't rename tools" in res.stderr
