"""migrate on Codex config.toml: only the migrated values change, comments and the rest stay."""

import sys

import pytest

from mcp_keyring import configs, tomledit

pytest.importorskip("tomllib" if sys.version_info >= (3, 11) else "tomli")
if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

GH = "ghp_" + "a" * 36

CODEX = f'''# Codex settings
model = "gpt-5.5"   # keep this comment
approval_policy = "on-request"

[profiles.fast]
model = "gpt-5.5-mini"

# GitHub, inline env
[mcp_servers.github]
command = "npx"
args = [
  "-y",                                  # comment inside the array
  "@modelcontextprotocol/server-github",
]
env = {{ GITHUB_PERSONAL_ACCESS_TOKEN = "{GH}", LOG_LEVEL = "info" }}
startup_timeout_sec = 20

# Brave: key in the args, env in its own table
[mcp_servers.brave]
command = "npx"
args = ["-y", "brave-search-mcp", "--api-key", "BSA123456789"]

[mcp_servers.brave.env]
# a comment in the env table
BRAVE_REGION = "us"
OTHER_TOKEN = 'literal-secret-1'   # trailing comment

[mcp_servers."time server"]
command = "uvx"
args = ["mcp-server-time"]

[mcp_servers.linear]
command = "npx"
env.LINEAR_API_KEY = "lin_api_{"b" * 32}"

[mcp_servers.remote]
url = "https://mcp.example.com/mcp"
http_headers = {{ Authorization = "Bearer abcdefghijkl" }}

[[skills]]
name = "x"
'''


def migrate(tmp_path, text, **kw):
    p = tmp_path / "config.toml"
    p.write_text(text)
    stored = {}
    plan = configs.plan_migration(p, launcher=["/opt/bin/mcp-keyring"],
                                  store=lambda e, s: stored.__setitem__(e, s), **kw)
    return p, plan, stored


def test_migrate_codex_config_in_place(tmp_path):
    p, plan, stored = migrate(tmp_path, CODEX)
    assert stored == {"github/GITHUB_PERSONAL_ACCESS_TOKEN": GH, "brave/api-key": "BSA123456789",
                      "brave/OTHER_TOKEN": "literal-secret-1",
                      "linear/LINEAR_API_KEY": "lin_api_" + "b" * 32}
    assert sorted(plan.wrapped) == ["brave", "github", "linear"]
    assert [(f.server, f.where) for f in plan.skipped] == [("remote", "header")]
    new = plan.text
    assert tomllib.loads(new) == plan.data
    # everything outside the migrated values is byte-for-byte the same
    for line in ("# Codex settings", 'model = "gpt-5.5"   # keep this comment',
                 "# a comment in the env table", 'BRAVE_REGION = "us"', "startup_timeout_sec = 20",
                 "[mcp_servers.\"time server\"]", 'args = ["mcp-server-time"]', "[[skills]]",
                 "OTHER_TOKEN = \"keyring:brave/OTHER_TOKEN\"   # trailing comment"):
        assert line in new, line
    s = tomllib.loads(new)["mcp_servers"]
    assert s["github"]["command"] == "/opt/bin/mcp-keyring"
    assert s["github"]["args"] == ["run", "--", "npx", "-y", "@modelcontextprotocol/server-github"]
    assert s["github"]["env"] == {"GITHUB_PERSONAL_ACCESS_TOKEN": "keyring:github/GITHUB_PERSONAL_ACCESS_TOKEN",
                                  "LOG_LEVEL": "info"}
    assert s["brave"]["args"][-2:] == ["--api-key", "${keyring:brave/api-key}"]
    assert s["linear"] == {"command": "/opt/bin/mcp-keyring",
                           "args": ["run", "--", "npx"],     # args line added after command
                           "env": {"LINEAR_API_KEY": "keyring:linear/LINEAR_API_KEY"}}
    assert s["time server"] == {"command": "uvx", "args": ["mcp-server-time"]}
    assert GH not in new and "BSA123456789" not in new and "literal-secret-1" not in new
    assert "Bearer abcdefghijkl" in new   # remote headers stay

    backup = configs.write_back(plan)
    assert backup.read_text() == CODEX and p.read_text() == new


def test_migrate_codex_one_server_and_nothing_to_do(tmp_path):
    p, plan, stored = migrate(tmp_path, CODEX, only=["linear"])
    assert list(stored) == ["linear/LINEAR_API_KEY"]
    assert tomllib.loads(plan.text)["mcp_servers"]["github"]["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == GH
    _, plan, stored = migrate(tmp_path, 'model = "o3"\n[mcp_servers.t]\ncommand = "uvx"\n')
    assert stored == {} and plan.text is None


def test_dotted_keys_at_root_and_quoted_names(tmp_path):
    text = ('mcp_servers.a.command = "npx"\nmcp_servers.a.env.A_TOKEN = "t0k3n-value"\n'
            '[mcp_servers."b.c"]\ncommand = \'b\'\nenv = { "B_API_KEY" = "k3y-value" }\n')
    _, plan, stored = migrate(tmp_path, text)
    assert stored == {"a/A_TOKEN": "t0k3n-value", "b.c/B_API_KEY": "k3y-value"}
    assert tomllib.loads(plan.text) == plan.data


def test_statements_handle_tricky_values():
    text = ('a = "x # not a comment"\nb = \'\'\'multi\nline\'\'\'\nc = [ "]" , [1, 2] ]  # c\n'
            'd = 1979-05-27 07:32:00\ne = { f = "}" }\n')
    paths = {p: text[s:e] for p, s, e, _ in tomledit.statements(text)}
    assert paths == {("a",): '"x # not a comment"', ("b",): "'''multi\nline'''",
                     ("c",): '[ "]" , [1, 2] ]', ("d",): "1979-05-27 07:32:00",
                     ("e",): '{ f = "}" }'}


def test_values_round_trip_through_tomllib():
    env = {"A": "quote \" backslash \\ tab \t ünïcode \x7f", "my key": "x"}
    assert tomllib.loads("env = " + tomledit.toml_value(env))["env"] == env
