import json
import subprocess
import sys
from pathlib import Path

SERVER = str(Path(__file__).parent / "servers" / "fake_server.py")


def run(*args):
    return subprocess.run([sys.executable, "-m", "mcp_tool_overrides", *args],
                          capture_output=True, text=True, timeout=60)


def test_list_shows_changes_and_tokens():
    res = run("list", "--hide", "delete_*", "--rename", "get_me=whoami",
              "--max-description", "120", "--fix", "search_issues.owner=acme",
              "--", sys.executable, SERVER)
    assert res.returncode == 0, res.stderr
    lines = res.stdout.splitlines()
    assert any("search_issues" in l and "description 2399 -> 106 chars" in l
               and "hides owner" in l for l in lines), res.stdout
    assert any("whoami" in l and "was get_me" in l for l in lines)
    assert any("hidden (delete_repo)" in l for l in lines)
    assert any("create_issue" in l and "unchanged" in l for l in lines)
    assert lines[-1].startswith("3 of 5 tools shown; tool definitions about ")


def test_list_json_is_what_the_client_gets():
    res = run("list", "--json", "--only", "get_me", "--append", "get_me=Cheap.",
              "--", sys.executable, SERVER)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["tools"][0]["description"] == "Who am I.\n\nCheap."


def test_list_reports_a_server_that_exits():
    res = run("list", "--", sys.executable, "-c", "pass")
    assert res.returncode == 1
    assert "exited before answering initialize" in res.stderr


def test_flag_errors():
    assert run("proxy", "--rename", "nope", "--", "x").returncode == 2
    assert "TOOL.ARG=VALUE" in run("proxy", "--fix", "a=1", "--", "x").stderr
    res = run("proxy", "--hide", "x")
    assert res.returncode == 2 and "needs the server command after --" in res.stderr


def test_version():
    res = run("--version")
    assert res.stdout.startswith("mcp-tool-overrides 0.1.0")
