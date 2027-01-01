"""The README's examples, as written."""

import json
import re
from pathlib import Path

from mcp_tool_overrides import Overrides

README = (Path(__file__).parent.parent / "README.md").read_text()


def test_readme_python_example():
    server_tools = [{"name": "create_issue", "inputSchema": {"type": "object", "properties": {
        "repo": {"type": "string"}, "title": {"type": "string"}}}}]
    rules = Overrides(hide=["delete_*"], tools={"create_issue": {"fixed": {"repo": "web"}}})
    assert list(rules.tools(server_tools)[0]["inputSchema"]["properties"]) == ["title"]
    params, notes = rules.call({"name": "create_issue", "arguments": {"title": "Bug"}})
    assert params == {"name": "create_issue", "arguments": {"title": "Bug", "repo": "web"}}


def test_readme_rules_file_is_valid():
    block = re.search(r"## Rules file.*?```json\n(.*?)```", README, re.S).group(1)
    rules = Overrides.from_dict(json.loads(block))
    assert rules.public_name("search_issues") == "find_issues"
    assert not rules.visible("admin_users")


def test_readme_config_is_json():
    block = re.search(r"```json\n(.*?)```", README, re.S).group(1)
    assert json.loads(block)["mcpServers"]["github"]["args"][1] == "proxy"
