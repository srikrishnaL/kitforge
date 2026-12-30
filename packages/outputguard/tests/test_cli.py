import json
import subprocess
import sys

TOOLS = {"tools": [
    {"name": "a", "inputSchema": {"type": "object"},
     "outputSchema": {"type": "object", "additionalProperties": False,
                      "properties": {"n": {"type": "integer"}}}},
    {"name": "b", "inputSchema": {"type": "object"},
     "outputSchema": {"type": "object", "required": ["x"]}},
    {"name": "c", "inputSchema": {"type": "object"}},
]}


def run(*args, stdin=""):
    return subprocess.run([sys.executable, "-m", "mcp_outputguard", *args], input=stdin,
                          capture_output=True, text=True)


def test_check_a_good_result(tmp_path):
    schema = tmp_path / "list.json"
    schema.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": TOOLS}))
    res = run("check", str(schema), "--tool", "a", stdin='{"n": 1}')
    assert res.returncode == 0 and res.stderr == ""
    assert json.loads(res.stdout) == {"n": 1}


def test_check_a_bad_result(tmp_path):
    schema = tmp_path / "tool.json"
    schema.write_text(json.dumps(TOOLS["tools"][0]))
    result = tmp_path / "result.json"
    result.write_text(json.dumps({"content": [{"type": "text", "text": "ok"}],
                                  "structuredContent": {"n": "1", "m": 2}}))
    res = run("check", str(schema), str(result))
    assert res.returncode == 2
    assert res.stderr.splitlines() == ["/n must be integer, got string",
                                       "(root) must NOT have additional properties ('m')"]
    out = json.loads(res.stdout)
    assert out["structuredContent"] == {"m": 2}
    assert out["content"][1]["text"] == '{"n": "1", "m": 2}'


def test_check_error_and_missing_results(tmp_path):
    schema = tmp_path / "s.json"
    schema.write_text(json.dumps(TOOLS["tools"][1]["outputSchema"]))
    res = run("check", str(schema), stdin='{"isError": true, "content": [], '
                                          '"structuredContent": {"error": 1}}')
    assert res.returncode == 2 and "isError result has structuredContent" in res.stderr
    assert "structuredContent" not in json.loads(res.stdout)
    res = run("check", str(schema), stdin='{"content": [{"type": "text", "text": "hi"}]}')
    assert res.returncode == 2
    assert res.stderr == "no structuredContent, but the tool has an output schema\n"


def test_check_needs_a_tool_when_several_have_schemas(tmp_path):
    schema = tmp_path / "list.json"
    schema.write_text(json.dumps(TOOLS))
    res = run("check", str(schema), stdin="{}")
    assert res.returncode == 2 and "pick one with --tool" in res.stderr and "a, b" in res.stderr
    res = run("check", str(schema), "--tool", "c", stdin="{}")
    assert "tool 'c' has no output schema" in res.stderr
    res = run("check", str(schema), "--tool", "zz", stdin="{}")
    assert "no tool named 'zz'" in res.stderr


def test_relax_command(tmp_path):
    res = run("relax", "--tool", "a", stdin=json.dumps(TOOLS))
    assert res.returncode == 0
    assert json.loads(res.stdout) == {"type": "object",
                                      "properties": {"n": {"type": ["integer", "null"]}}}
    res = run("relax", "--tool", "a", "--no-null", stdin=json.dumps(TOOLS))
    assert json.loads(res.stdout)["properties"]["n"] == {"type": "integer"}


def test_bad_input():
    assert "is not JSON" in run("relax", stdin="nope").stderr
    assert "needs the server command" in run("proxy").stderr
    assert run("--version").stdout.startswith("mcp-outputguard ")


def test_missing_server_command():
    res = run("proxy", "--", "no-such-command-outputguard")
    assert res.returncode == 127 and "can't start" in res.stderr


def test_http_needs_a_url_not_a_command():
    res = run("http", "https://mcp.example.com/mcp", "--", "npx", "server")
    assert res.returncode == 2 and "not a command after --" in res.stderr
    res = run("http", "mcp.example.com")
    assert res.returncode == 2 and "not an http(s) URL" in res.stderr
