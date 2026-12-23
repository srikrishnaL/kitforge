"""The README's examples, as written."""

import json
import subprocess
import sys

from flatresult import flatten


def test_readme_example():
    result = {"content": [], "structuredContent": {"temp": 21.5, "unit": "C"}}
    flat = flatten(result)
    assert flat.result["content"] == [{"type": "text", "text": '{"temp": 21.5, "unit": "C"}'}]
    assert [str(c) for c in flat.changes] == [
        "structuredContent: structuredContent -> text block (27 chars)"]


def test_readme_check_command():
    res = subprocess.run([sys.executable, "-m", "flatresult", "check"], input=json.dumps(
        {"content": [{"type": "resource_link", "uri": "file:///r.txt", "name": "report"}]}),
        capture_output=True, text=True)
    assert res.returncode == 2
    assert res.stderr == "rewrote content[0]: resource_link -> text line\n"
    assert json.loads(res.stdout)["content"] == [
        {"type": "text", "text": "Resource: report <file:///r.txt>"}]


def test_readme_binary_note():
    flat = flatten({"content": [{"type": "resource", "resource": {
        "uri": "file:///r.pdf", "mimeType": "application/pdf", "blob": "A" * 69484}}]})
    assert flat.result["content"][0]["text"] == \
        "[binary resource file:///r.pdf: application/pdf, 52,113 bytes, not shown]"


def test_readme_structured_always_command():
    res = subprocess.run([sys.executable, "-m", "flatresult", "check", "--structured", "always"],
                         input='{"content": [{"type": "text", "text": "2 items returned."}],\n'
                               '       "structuredContent": {"items": ["/a.txt", "/b.txt"]}}',
                         capture_output=True, text=True)
    assert res.returncode == 2
    assert res.stderr == "rewrote structuredContent: structuredContent -> text block (31 chars)\n"
    assert json.loads(res.stdout)["content"][1]["text"] == '{"items": ["/a.txt", "/b.txt"]}'


def test_readme_join_command():
    res = subprocess.run([sys.executable, "-m", "flatresult", "check", "--join"],
                         input='{"content": [{"type": "text", "text": "{\\"items\\": [1, 2]}"},\n'
                               '             {"type": "text", "text": "{\\"conversation_id\\": \\"01a2\\"}"}]}',
                         capture_output=True, text=True)
    assert res.returncode == 2
    assert res.stderr == "rewrote content: text -> 2 text blocks joined into one\n"
    assert json.loads(res.stdout)["content"] == [
        {"type": "text", "text": '{"items": [1, 2]}\n\n{"conversation_id": "01a2"}'}]
