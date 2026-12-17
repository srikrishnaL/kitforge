import json
import subprocess
import sys


def run(*args, stdin=None):
    return subprocess.run([sys.executable, "-m", "flatresult", *args], input=stdin,
                          capture_output=True, text=True)


def test_check_rewrites_a_jsonrpc_response_from_stdin():
    res = run("check", stdin=json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
        "content": [], "structuredContent": {"ok": True}}}))
    assert res.returncode == 2
    assert res.stderr == "rewrote structuredContent: structuredContent -> text block (12 chars)\n"
    assert json.loads(json.loads(res.stdout)["content"][0]["text"]) == {"ok": True}


def test_check_exit_zero_when_nothing_to_do(tmp_path):
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"content": [{"type": "text", "text": "hi"}]}))
    res = run("check", str(path))
    assert res.returncode == 0 and res.stderr == ""


def test_errors_are_clear():
    assert "not JSON" in run("check", stdin="nope").stderr
    assert "can't read" in run("check", "/no/such/file").stderr
    assert "needs the server command after --" in run("proxy").stderr
    assert "--max-links must be 0 or more" in run("proxy", "--max-links", "-1", "--", "x").stderr


def test_a_missing_server_command_reports_127():
    res = run("proxy", "--", "flatresult-no-such-command-xyz", stdin="")
    assert res.returncode == 127 and "can't start" in res.stderr


def test_version():
    assert run("--version").stdout.startswith("flatresult 0.3.0")


def test_check_structured_always_and_bad_mode():
    doc = json.dumps({"content": [{"type": "text", "text": "1 row"}],
                      "structuredContent": {"rows": [1]}})
    assert run("check", stdin=doc).returncode == 0
    res = run("check", "--structured", "always", stdin=doc)
    assert res.returncode == 2
    assert json.loads(json.loads(res.stdout)["content"][1]["text"]) == {"rows": [1]}
    res = run("check", "--structured", "sometimes", stdin=doc)
    assert res.returncode == 2 and "invalid choice" in res.stderr


def test_http_needs_an_http_url():
    res = run("http", "mcp.example.com/mcp")
    assert res.returncode == 2 and "not an http(s) URL" in res.stderr


def test_http_takes_no_command():
    res = run("http", "https://mcp.example.com/mcp", "--", "node", "server.js")
    assert res.returncode == 2 and "takes the server's URL" in res.stderr


def test_build_app_wraps_a_forward():
    from flatresult.cli import build_app
    from flatresult.forward import Forward

    app = build_app("https://mcp.example.com/mcp", structured="always", max_links=2)
    assert app.path == "/mcp" and app.structured == "always" and app.max_links == 2
    assert isinstance(app.app, Forward) and app.app.upstream == "https://mcp.example.com"
