"""The README's examples, as written."""

import json
import subprocess
import sys

from mcp_outputguard import guard, problems, relax


def test_readme_python_example():
    schema = {"type": "object", "additionalProperties": False,
              "properties": {"orderId": {"type": "string"}}}
    assert problems({"orderId": "o-1", "total": 12.5}, schema) == [
        "(root) must NOT have additional properties ('total')"]
    loose = relax(schema)
    assert guard({"content": [], "structuredContent": {"orderId": 7}}, loose).result == {
        "content": [{"type": "text", "text": '{"orderId": 7}'}], "structuredContent": {}}


def test_readme_check_example(tmp_path):
    schema = tmp_path / "schema.json"
    schema.write_text(json.dumps({"type": "object", "properties": {"changes": {
        "type": "object", "additionalProperties": False,
        "properties": {"status": {"type": "string"}}}}}))
    res = subprocess.run([sys.executable, "-m", "mcp_outputguard", "check", str(schema)],
                         input='{"changes": {"status": "resolved", "priority": "high"}}',
                         capture_output=True, text=True)
    assert res.returncode == 2
    assert res.stderr == "/changes must NOT have additional properties ('priority')\n"
