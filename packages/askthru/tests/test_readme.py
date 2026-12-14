"""The README matches the CLI and the text the proxy really sends."""

import subprocess
import sys
from pathlib import Path

README = (Path(__file__).parent.parent / "README.md").read_text()
FLAT = " ".join(README.split())


def test_readme_mentions_every_proxy_option():
    res = subprocess.run([sys.executable, "-m", "askthru", "proxy", "--help"],
                         capture_output=True, text=True)
    for flag in ("--always", "--expire", "--keep", "--answer-tool", "--quiet", "--log"):
        assert flag in res.stdout
        assert f"`{flag}" in README


def test_readme_mentions_every_http_option():
    res = subprocess.run([sys.executable, "-m", "askthru", "http", "--help"],
                         capture_output=True, text=True)
    for flag in ("--host", "--port", "--always", "--expire"):
        assert flag in res.stdout
        assert f"`{flag}" in README
    assert "askthru http https://mcp.example.com/mcp" in README


def test_readme_question_text_matches_the_proxy():
    from askthru import Bridge

    b = Bridge(quiet=True)
    b.to_server({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                 "params": {"capabilities": {}}})
    b.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "signup", "arguments": {"name": "Ann"}}})
    schema = {"type": "object", "properties": {
        "email": {"type": "string", "title": "Email", "description": "Where to send the receipt"},
        "plan": {"type": "string", "title": "Plan", "enum": ["basic", "pro"], "default": "basic"},
        "seats": {"type": "integer", "title": "Seats", "minimum": 1, "maximum": 50,
                  "default": 1}}, "required": ["email"]}
    reply, _ = b.to_client({"jsonrpc": "2.0", "id": 9, "method": "elicitation/create",
                            "params": {"message": "Which email and plan should Ann use?",
                                       "requestedSchema": schema}})
    b.close()
    text = reply["result"]["content"][0]["text"]
    qid = reply["result"]["_meta"]["askthru"]["questions"][0]["question_id"]
    assert " ".join(text.replace(qid, "q-3f9a1c").split()) in FLAT


def test_readme_answer_example_is_accepted():
    from askthru import check

    schema = {"properties": {"email": {"type": "string"},
                             "plan": {"type": "string", "enum": ["basic", "pro"]},
                             "seats": {"type": "integer"}}, "required": ["email"]}
    value, problems = check(schema, {"email": "ann@example.com", "plan": "Pro", "seats": "3"})
    assert problems == [] and value == {"email": "ann@example.com", "plan": "pro", "seats": 3}
