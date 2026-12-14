"""The command line: argument checks, and a whole session through the real proxy process."""

import json
import subprocess
import sys
from pathlib import Path

FAKE = str(Path(__file__).parent / "servers" / "fake_server.py")


def run(*args, input=None):
    return subprocess.run([sys.executable, "-m", "askthru", *args], input=input,
                          capture_output=True, text=True, timeout=30)


def test_proxy_needs_a_command():
    res = run("proxy")
    assert res.returncode == 2 and "needs the server command after --" in res.stderr


def test_bad_options_are_refused():
    assert run("proxy", "--expire", "-1", "--", "x").returncode == 2
    assert run("proxy", "--keep", "0", "--", "x").returncode == 2
    assert run("proxy", "--answer-tool", " ", "--", "x").returncode == 2


def test_http_wants_a_url_and_no_command():
    res = run("http", "https://mcp.example.com/mcp", "--", "npx", "x")
    assert res.returncode == 2 and "not a command after --" in res.stderr
    res = run("http", "mcp.example.com")
    assert res.returncode == 2 and "not an http(s) URL" in res.stderr


def test_version():
    from askthru import __version__

    assert run("--version").stdout.strip() == f"askthru {__version__}"


def test_missing_server_command_reports_and_exits():
    res = run("proxy", "--", "askthru-no-such-command-xyz", input="")
    assert res.returncode == 127 and "can't start" in res.stderr


def test_a_whole_session_through_the_process():
    lines = [
        {"jsonrpc": "2.0", "id": 0, "method": "initialize",
         "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                    "clientInfo": {"name": "t", "version": "1"}}},
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "delete", "arguments": {"path": "x"}}},
    ]
    proc = subprocess.Popen([sys.executable, "-m", "askthru", "proxy", "--", sys.executable, FAKE],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)
    try:
        for msg in lines:
            proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        init = json.loads(proc.stdout.readline())
        assert init["result"]["seen_capabilities"]["elicitation"] == {"form": {}, "url": {}}
        asked = json.loads(proc.stdout.readline())
        assert asked["id"] == 1 and "Delete x?" in asked["result"]["content"][0]["text"]
        qid = asked["result"]["_meta"]["askthru"]["questions"][0]["question_id"]
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "askthru_answer", "arguments": {"question_id": qid}}}) + "\n")
        proc.stdin.flush()
        done = json.loads(proc.stdout.readline())
        assert done == {"jsonrpc": "2.0", "id": 2,
                        "result": {"content": [{"type": "text", "text": "accept"}]}}
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)
    err = proc.stderr.read()
    proc.stderr.close()
    proc.stdout.close()
    assert "passed it to the model as" in err and "answered (accept)" in err
