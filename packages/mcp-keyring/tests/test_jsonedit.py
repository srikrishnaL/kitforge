"""migrate edits JSON and JSONC configs in place: comments, layout and other keys stay."""

import json

import pytest

from mcp_keyring import configs, jsonedit
from mcp_keyring.cli import main

GH = "ghp_" + "a" * 36

VSCODE = """{
  // Servers for this workspace
  "inputs": [
    { "type": "promptString", "id": "x", "password": true },
  ],
  "servers": {
    /* GitHub, with a classic token */
    "github": {
      "type": "stdio",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"], // pinned below
      "env": {
        "GITHUB_PERSONAL_ACCESS_TOKEN": "%s", // TODO rotate
        "LOG_LEVEL": "debug",
      },
    },
    "docs": { "url": "https://example.com/mcp" }, // remote, no secrets
  },
}
""" % GH


def migrate(path, **kw):
    stored = {}
    plan = configs.plan_migration(path, launcher=["/opt/mcp-keyring"],
                                  store=lambda e, s: stored.__setitem__(e, s), **kw)
    return plan, stored


def test_vscode_jsonc_keeps_comments_and_trailing_commas(tmp_path):
    p = tmp_path / "mcp.json"
    p.write_text(VSCODE)
    plan, stored = migrate(p)
    assert stored == {"github/GITHUB_PERSONAL_ACCESS_TOKEN": GH}
    assert plan.text == VSCODE.replace(
        '"command": "npx"', '"command": "/opt/mcp-keyring"').replace(
        '["-y", "@modelcontextprotocol/server-github"]',
        '["run", "--", "npx", "-y", "@modelcontextprotocol/server-github"]').replace(
        '"%s"' % GH, '"keyring:github/GITHUB_PERSONAL_ACCESS_TOKEN"')


def test_missing_args_key_is_added_on_its_own_line(tmp_path):
    text = ('{\n  "mcpServers": {\n    "a": {\n      "command": "uvx",\n'
            '      "env": { "A_TOKEN": "abc123" } // note\n    }\n  }\n}\n')
    p = tmp_path / "c.json"
    p.write_text(text)
    plan, _ = migrate(p)
    assert plan.text == (
        '{\n  "mcpServers": {\n    "a": {\n      "command": "/opt/mcp-keyring",\n'
        '      "env": { "A_TOKEN": "keyring:a/A_TOKEN" },\n      "args": ["run", "--", "uvx"] // note\n'
        '    }\n  }\n}\n')
    assert json.loads(configs.strip_jsonc(plan.text)[0]) == plan.data


def test_zed_settings_nested_command(tmp_path):
    text = ('// Zed settings\n{\n  "theme": "One Dark", /* keep */\n  "context_servers": {\n'
            '    "linear": { "command": { "path": "npx", "env": { "LINEAR_API_KEY": "lin_x1" } } }\n'
            '  }\n}\n')
    p = tmp_path / "settings.json"
    p.write_text(text)
    plan, _ = migrate(p)
    assert plan.text.startswith('// Zed settings\n{\n  "theme": "One Dark", /* keep */\n')
    assert ('{ "path": "/opt/mcp-keyring", "env": { "LINEAR_API_KEY": "keyring:linear/LINEAR_API_KEY" }, '
            '"args": ["run", "--", "npx"] }') in plan.text
    assert json.loads(configs.strip_jsonc(plan.text)[0]) == plan.data


def test_plain_json_layout_and_unicode_kept(tmp_path):
    text = '{"mcpServers":{"a":{"command":"npx","args":["café"],"env":{"A_TOKEN":"abc123"}}},\n "other": 1}'
    p = tmp_path / "claude.json"
    p.write_text(text)
    plan, _ = migrate(p)
    assert plan.text == ('{"mcpServers":{"a":{"command":"/opt/mcp-keyring","args":["run", "--", "npx", "café"],'
                         '"env":{"A_TOKEN":"keyring:a/A_TOKEN"}}},\n "other": 1}')


def test_comment_markers_inside_strings_and_escapes(tmp_path):
    text = ('{"servers": {"a": {"command": "node", "args": ["https://x//y", "/*not*/", "q\\"//"],\n'
            ' "env": {"A_TOKEN": "t0k3n"}}}} // end\n')
    p = tmp_path / "mcp.json"
    p.write_text(text)
    plan, _ = migrate(p)
    assert plan.text.endswith("}}}} // end\n")
    assert json.loads(configs.strip_jsonc(plan.text)[0]) == plan.data


def test_duplicate_keys_edit_the_one_json_keeps(tmp_path):
    text = '{"mcpServers": {"a": {"command": "x", "env": {"A_TOKEN": "old1"}, "env": {"A_TOKEN": "new2"}}}}'
    p = tmp_path / "c.json"
    p.write_text(text)
    plan, stored = migrate(p)
    assert stored == {"a/A_TOKEN": "new2"}
    assert '"env": {"A_TOKEN": "old1"}' in plan.text
    assert json.loads(plan.text) == plan.data


def test_empty_object_insert_and_parse_errors():
    assert jsonedit.rewrite('{ } // c', {}, {"a": 1}) == '{"a": 1 } // c'
    for bad in ('{"a": 1', '{"a" 1}', '{"a": 1} x', '/* open', '{"a": [1 2]}', '{a: 1}'):
        with pytest.raises(jsonedit.JsonEditError):
            jsonedit.parse(bad)
    with pytest.raises(jsonedit.JsonEditError, match="remove"):
        jsonedit.rewrite('{"a": 1}', {"a": 1}, {})


def test_cli_migrates_jsonc_and_backs_up(fake_keyring, tmp_path, capsys):
    p = tmp_path / "mcp.json"
    p.write_text(VSCODE)
    assert main(["migrate", str(p), "--launcher", "/opt/mcp-keyring"]) == 0
    assert "Moved 1 secret(s)" in capsys.readouterr().out
    new = p.read_text()
    assert "// TODO rotate" in new and "/* GitHub, with a classic token */" in new
    assert GH not in new
    assert (tmp_path / "mcp.json.bak").read_text() == VSCODE
    assert main(["scan", str(p)]) == 0
