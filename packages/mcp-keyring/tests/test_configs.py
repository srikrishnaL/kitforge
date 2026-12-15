import json

import pytest

from mcp_keyring import configs

GH = "ghp_" + "a" * 36
SK = "sk-proj-" + "b" * 40


def write(tmp_path, data, name="mcp.json"):
    p = tmp_path / name
    p.write_text(json.dumps(data) if not isinstance(data, str) else data)
    return p


@pytest.mark.parametrize("name,value,secret", [
    ("GITHUB_PERSONAL_ACCESS_TOKEN", "abc123", True),
    ("OPENAI_API_KEY", "x" * 20, True),
    ("AWS_SECRET_ACCESS_KEY", "y" * 20, True),
    ("SMTP_PASS", "hunter2", True),
    ("BRAVE_APIKEY", "abc", True),
    ("WEIRD_NAME", SK, True),               # found by shape
    ("AWS_ACCESS_KEY_ID", "AKIA" + "A" * 16, True),  # shape wins over the _ID name
    ("API_KEY_ID", "1234", False),
    ("DB_PASSWORD_FILE", "/run/secrets/db", False),
    ("COMPAT_MODE", "on", False),
    ("PATH", "/usr/bin", False),
    ("LOG_LEVEL", "debug", False),
    ("GITHUB_TOKEN", "keyring:github", False),
    ("GITHUB_TOKEN", "${GITHUB_TOKEN}", False),
    ("GITHUB_TOKEN", "${input:github_token}", False),
    ("GITHUB_TOKEN", "", False),
])
def test_is_secret(name, value, secret):
    assert configs.is_secret(name, value) is secret


def test_scan_finds_env_args_headers_and_urls(tmp_path):
    p = write(tmp_path, {"mcpServers": {
        "github": {"command": "npx", "args": ["-y", "server-github"],
                   "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": GH, "LOG_LEVEL": "info"}},
        "brave": {"command": "npx", "args": ["brave-mcp", "--api-key", "BSAxyz123456"]},
        "docker": {"command": "docker", "args": ["run", "-i", "-e", "NOTION_TOKEN=ntn_" + "c" * 40, "mcp/notion"]},
        "remote": {"url": "https://mcp.example.com/mcp?api_key=abcdef123456",
                   "headers": {"Authorization": "Bearer abcdefghijkl", "Accept": "x"}},
        "safe": {"command": "mcp-keyring", "args": ["run", "--", "x"],
                 "env": {"GITHUB_TOKEN": "keyring:github"}},
    }})
    found = {(f.server, f.where, f.name, f.fixable) for f in configs.scan(p)}
    assert found == {
        ("github", "env", "GITHUB_PERSONAL_ACCESS_TOKEN", True),
        ("brave", "arg", "--api-key", True),
        ("docker", "arg", "NOTION_TOKEN", True),
        ("remote", "header", "Authorization", False),
        ("remote", "url", "api_key", False),
    }
    for f in configs.scan(p):
        assert GH not in f.masked and "abcdef123456" not in f.masked


def test_scan_never_prints_a_short_secret():
    assert configs.mask("hunter2") == "****"
    assert configs.mask(GH) == "ghp_…(40 chars)"


def test_scan_understands_every_client_shape(tmp_path):
    vscode = write(tmp_path, '{\n // VS Code allows comments\n "servers": {"a": {"type": "stdio", '
                             '"command": "x", "env": {"A_TOKEN": "t0k3n"},},},\n}', "vscode.json")
    opencode = write(tmp_path, {"mcp": {"b": {"type": "local", "command": ["npx", "b"],
                                              "environment": {"B_API_KEY": "k3y"}}}}, "opencode.json")
    zed = write(tmp_path, {"context_servers": {"c": {"command": {"path": "c", "args": [],
                                                                 "env": {"C_SECRET": "s"}}}}}, "zed.json")
    claude = write(tmp_path, {"mcpServers": {}, "projects": {"/work/app": {"mcpServers": {
        "d": {"command": "d", "env": {"D_TOKEN": "t"}}}}}}, "claude.json")
    codex = tmp_path / "config.toml"
    codex.write_text('[mcp_servers.e]\ncommand = "npx"\nargs = ["e"]\nenv = { E_API_KEY = "abc" }\n')
    labels = {}
    for p in (vscode, opencode, zed, claude, codex):
        try:
            labels[p.name] = [(f.server, f.name) for f in configs.scan(p)]
        except ValueError as e:  # TOML on Python < 3.11 without tomli
            pytest.skip(str(e))
    assert labels == {
        "vscode.json": [("a", "A_TOKEN")],
        "opencode.json": [("b", "B_API_KEY")],
        "zed.json": [("c", "C_SECRET")],
        "claude.json": [("/work/app › d", "D_TOKEN")],
        "config.toml": [("e", "E_API_KEY")],
    }


def test_strip_jsonc_keeps_slashes_inside_strings():
    text = '{"url": "https://x//y", /* c */ "a": [1, 2,], // end\n}'
    cleaned, changed = configs.strip_jsonc(text)
    assert changed and json.loads(cleaned) == {"url": "https://x//y", "a": [1, 2]}


def migrate(path, **kw):
    stored = {}
    plan = configs.plan_migration(path, launcher=["/opt/bin/mcp-keyring"],
                                  store=lambda e, s: stored.__setitem__(e, s), **kw)
    return plan, stored


def test_migrate_rewrites_env_and_args_and_wraps_once(tmp_path):
    p = write(tmp_path, {"other": True, "mcpServers": {
        "github": {"command": "npx", "args": ["-y", "server-github"],
                   "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": GH, "LOG_LEVEL": "info"}},
        "brave": {"command": "npx", "args": ["brave-mcp", "--api-key=BSAxyz123456"]},
        "plain": {"command": "uvx", "args": ["mcp-server-time"]},
        "done": {"command": "/opt/bin/mcp-keyring", "args": ["run", "--", "npx", "x"],
                 "env": {"X_TOKEN": "keyring:done/X_TOKEN", "Y_TOKEN": "new-plaintext"}},
    }})
    plan, stored = migrate(p)
    assert stored == {"github/GITHUB_PERSONAL_ACCESS_TOKEN": GH, "brave/api-key": "BSAxyz123456",
                      "done/Y_TOKEN": "new-plaintext"}
    servers = plan.data["mcpServers"]
    assert servers["github"] == {
        "command": "/opt/bin/mcp-keyring", "args": ["run", "--", "npx", "-y", "server-github"],
        "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "keyring:github/GITHUB_PERSONAL_ACCESS_TOKEN",
                "LOG_LEVEL": "info"}}
    assert servers["brave"]["args"] == ["run", "--", "npx", "brave-mcp",
                                        "--api-key=${keyring:brave/api-key}"]
    assert servers["plain"] == {"command": "uvx", "args": ["mcp-server-time"]}
    assert servers["done"]["args"] == ["run", "--", "npx", "x"]       # not wrapped twice
    assert servers["done"]["env"]["Y_TOKEN"] == "keyring:done/Y_TOKEN"
    assert plan.data["other"] is True
    assert sorted(plan.wrapped) == ["brave", "github"]


def test_migrate_separate_flag_value_and_docker_env(tmp_path):
    p = write(tmp_path, {"mcpServers": {
        "brave": {"command": "npx", "args": ["brave-mcp", "--api-key", "BSAxyz123456", "--verbose"]},
        "notion": {"command": "docker", "args": ["run", "-e", "NOTION_TOKEN=secret-value-1", "mcp/notion"]},
    }})
    plan, stored = migrate(p)
    s = plan.data["mcpServers"]
    assert s["brave"]["args"][-3:] == ["--api-key", "${keyring:brave/api-key}", "--verbose"]
    assert s["notion"]["args"] == ["run", "--", "docker", "run", "-e",
                                   "NOTION_TOKEN=${keyring:notion/NOTION_TOKEN}", "mcp/notion"]
    assert stored["notion/NOTION_TOKEN"] == "secret-value-1"


def test_migrate_other_shapes_and_server_filter(tmp_path):
    p = write(tmp_path, {"mcp": {"b": {"type": "local", "command": ["npx", "b"],
                                       "environment": {"B_API_KEY": "k3y"}}},
                         "context_servers": {"c": {"command": {"path": "c", "args": ["-v"],
                                                               "env": {"C_SECRET": "s3"}}}}})
    plan, stored = migrate(p, only=["c"])
    assert stored == {"c/C_SECRET": "s3"}
    assert plan.data["context_servers"]["c"]["command"] == {
        "path": "/opt/bin/mcp-keyring", "args": ["run", "--", "c", "-v"],
        "env": {"C_SECRET": "keyring:c/C_SECRET"}}
    assert plan.data["mcp"]["b"]["environment"] == {"B_API_KEY": "k3y"}
    plan, stored = migrate(p)
    assert plan.data["mcp"]["b"]["command"] == ["/opt/bin/mcp-keyring", "run", "--", "npx", "b"]


def test_migrate_leaves_remote_headers_and_refuses_comments_and_toml(tmp_path):
    p = write(tmp_path, {"mcpServers": {"r": {"url": "https://x/mcp",
                                              "headers": {"Authorization": "Bearer abcdefghijkl"}}}})
    plan, stored = migrate(p)
    assert stored == {} and plan.moves == []
    assert [(f.server, f.where) for f in plan.skipped] == [("r", "header")]
    c = write(tmp_path, '{"servers": {} // note\n}', "c.json")
    with pytest.raises(ValueError, match="comments"):
        migrate(c)
    t = tmp_path / "config.toml"
    t.write_text("")
    with pytest.raises(ValueError, match="JSON configs only"):
        migrate(t)


def test_write_back_keeps_backups(tmp_path):
    p = write(tmp_path, {"mcpServers": {"a": {"command": "a", "env": {"A_TOKEN": "one"}}}})
    plan, _ = migrate(p)
    b1 = configs.write_back(plan)
    assert json.loads(b1.read_text())["mcpServers"]["a"]["env"]["A_TOKEN"] == "one"
    assert json.loads(p.read_text())["mcpServers"]["a"]["env"]["A_TOKEN"] == "keyring:a/A_TOKEN"
    plan2, _ = migrate(p)
    b2 = configs.write_back(plan2)
    assert b2 != b1 and b1.exists()


def test_entry_names_are_safe():
    assert configs.entry_name("my server", "--api-key") == "my server/api-key"
    assert configs.entry_name("s", "A B") == "s/A-B"


@pytest.mark.parametrize("cmd,args,wrapped", [
    ("/usr/local/bin/mcp-keyring", ["run"], True),
    ("C:\\Tools\\mcp-keyring.exe", ["run"], True),
    ("uvx", ["mcp-keyring", "run"], True),
    ("uvx", ["mcp-keyring==0.1.0", "run"], True),
    ("uvx", ["mcp-server-time"], False),
    ("npx", ["mcp-keyring-like"], False),
])
def test_is_wrapped(cmd, args, wrapped):
    assert configs.is_wrapped(cmd, args) is wrapped
