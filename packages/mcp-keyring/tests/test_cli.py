import json
import os
import subprocess
import sys

import pytest

from mcp_keyring.cli import main

PRINT_ENV = ("import json, os, sys; print(json.dumps({'env': {k: os.environ.get(k) for k in "
             "['GH', 'AUTH', 'FROM_FILE', 'KEEP', 'HOME_DIR']}, 'argv': sys.argv[1:]}))")


def cli(*args, input=None, env=None):
    return subprocess.run([sys.executable, "-m", "mcp_keyring", *args], capture_output=True,
                          text=True, input=input, env=env, timeout=60)


def test_run_resolves_env_args_and_env_files(fake_keyring, tmp_path, monkeypatch):
    fake_keyring.put("github", "ghp_real")
    fake_keyring.put("openai", "sk-file")
    envfile = tmp_path / ".env"
    envfile.write_text("FROM_FILE=keyring:openai\nKEEP=from-file\n")
    env = dict(os.environ, GH="keyring:github", AUTH="Bearer ${keyring:github}", KEEP="client",
               HOME_DIR="${HOME}/x", HOME="/home/ann")
    res = cli("run", "--env-file", str(envfile), "--", sys.executable, "-c", PRINT_ENV,
              "--token=${keyring:github}", "${KEEP}", env=env)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["env"] == {"GH": "ghp_real", "AUTH": "Bearer ghp_real", "FROM_FILE": "sk-file",
                          "KEEP": "client", "HOME_DIR": "/home/ann/x"}
    assert out["argv"] == ["--token=ghp_real", "client"]
    assert "resolved 2 secret(s)" in res.stderr
    assert "ghp_real" not in res.stderr


def test_run_override_and_no_expand(tmp_path):
    envfile = tmp_path / "a.env"
    envfile.write_text("KEEP=from-file\n")
    env = dict(os.environ, KEEP="client", HOME_DIR="${HOME}/x", HOME="/h")
    res = cli("run", "-q", "--override", "--no-expand", "--env-file", str(envfile), "--",
              sys.executable, "-c", PRINT_ENV, env=env)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["env"]["KEEP"] == "from-file" and out["env"]["HOME_DIR"] == "${HOME}/x"
    assert res.stderr == ""


def test_run_passes_stdio_and_exit_code_through():
    code = "import sys; data = sys.stdin.read(); sys.stdout.write(data.upper()); sys.exit(7)"
    for extra in ([], ["--no-exec"]):
        res = cli("run", *extra, "--", sys.executable, "-c", code,
                  input='{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
        assert res.returncode == 7
        assert res.stdout == '{"JSONRPC":"2.0","ID":1,"METHOD":"PING"}\n'


def test_run_missing_secret_says_how_to_add_it(fake_keyring):
    env = dict(os.environ, GH="keyring:github", AUTH="${keyring:slack/bot token}")
    res = cli("run", "--", sys.executable, "-c", "print('started')", env=env)
    assert res.returncode == 2 and res.stdout == ""
    assert "missing from the OS keyring (service 'mcp-keyring'): 'github', 'slack/bot token'" in res.stderr
    assert "mcp-keyring set github" in res.stderr
    assert "mcp-keyring set 'slack/bot token'" in res.stderr


def test_run_service_option_and_env_var(fake_keyring):
    fake_keyring.put("github", "work-token", service="work")
    env = dict(os.environ, GH="keyring:github")
    res = cli("run", "--service", "work", "--", sys.executable, "-c", PRINT_ENV, env=env)
    assert json.loads(res.stdout)["env"]["GH"] == "work-token"
    env["MCP_KEYRING_SERVICE"] = "work"
    res = cli("run", "--", sys.executable, "-c", PRINT_ENV, env=env)
    assert json.loads(res.stdout)["env"]["GH"] == "work-token"


def test_run_errors(tmp_path):
    res = cli("run")
    assert res.returncode == 2 and "nothing to run" in res.stderr
    res = cli("run", "--", "definitely-not-a-command-xyz")
    assert res.returncode == 127 and "command not found: definitely-not-a-command-xyz" in res.stderr
    res = cli("run", "--env-file", str(tmp_path / "missing.env"), "--", sys.executable, "-c", "")
    assert res.returncode == 2 and "can't read env file" in res.stderr
    bad = tmp_path / "bad.env"
    bad.write_text("not a pair\n")
    res = cli("run", "--env-file", str(bad), "--", sys.executable, "-c", "")
    assert res.returncode == 2 and "line 1" in res.stderr


def test_set_get_delete(fake_keyring, capsys):
    res = cli("set", "github", input="ghp_from_stdin\n")
    assert res.returncode == 0, res.stderr
    assert '"keyring:github"' in res.stderr
    assert fake_keyring.all() == {"mcp-keyring\x00github": "ghp_from_stdin"}
    assert cli("get", "github").stdout == "ghp_from_stdin\n"
    assert cli("get", "github", "--masked").stdout == "ghp_…(14 chars)\n"
    assert cli("set", "x", input="").returncode == 2
    assert cli("delete", "github").returncode == 0
    assert cli("get", "github").returncode == 1
    assert cli("delete", "github").returncode == 1


def test_no_keyring_backend_is_explained(tmp_path):
    env = dict(os.environ, PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring",
               GH="keyring:github")
    res = cli("run", "--", sys.executable, "-c", "", env=env)
    assert res.returncode == 2 and "no OS keyring is available" in res.stderr
    res = cli("set", "github", input="x", env=env)
    assert res.returncode == 2 and "no OS keyring is available" in res.stderr


CONFIG = {"mcpServers": {
    "github": {"command": "npx", "args": ["-y", "server-github"],
               "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_" + "a" * 36}},
    "brave": {"command": "npx", "args": ["brave-mcp", "--api-key", "BSAxyz123456"]},
    "remote": {"url": "https://x/mcp", "headers": {"Authorization": "Bearer abcdefghijkl"}},
}}


def test_scan_text_and_json(tmp_path, capsys):
    p = tmp_path / "claude_desktop_config.json"
    p.write_text(json.dumps(CONFIG))
    assert main(["scan", str(p)]) == 1
    out = capsys.readouterr().out
    assert "github: env GITHUB_PERSONAL_ACCESS_TOKEN = ghp_…(40 chars)" in out
    assert "remote: header Authorization" in out and "a launcher can't set headers" in out
    assert f"fix: mcp-keyring migrate {p}" in out
    assert "3 plaintext secret(s) in 1 of 1 config file(s)" in out
    assert "a" * 36 not in out and "BSAxyz123456" not in out
    assert main(["scan", "--json", str(p)]) == 1
    data = json.loads(capsys.readouterr().out)
    assert len(data["findings"]) == 3 and data["errors"] == []
    clean = tmp_path / "clean.json"
    clean.write_text('{"mcpServers": {}}')
    assert main(["scan", str(clean)]) == 0
    assert "No plaintext secrets in 1 config file(s)." in capsys.readouterr().out


def test_scan_defaults_to_known_configs(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".cursor" / "mcp.json").write_text(json.dumps(CONFIG))
    assert main(["scan"]) == 1
    assert str(tmp_path / ".cursor" / "mcp.json") in capsys.readouterr().out


def test_scan_then_migrate_codex_toml(fake_keyring, tmp_path, capsys):
    pytest.importorskip("tomllib" if sys.version_info >= (3, 11) else "tomli")
    p = tmp_path / "config.toml"
    text = '# mine\n[mcp_servers.github]\ncommand = "npx"\nenv = { GITHUB_TOKEN = "abc123" }\n'
    p.write_text(text)
    assert main(["scan", str(p)]) == 1
    assert f"fix: mcp-keyring migrate {p}" in capsys.readouterr().out
    assert main(["migrate", str(p), "--launcher", "/opt/mcp-keyring"]) == 0
    assert "Moved 1 secret(s)" in capsys.readouterr().out
    assert p.read_text() == ('# mine\n[mcp_servers.github]\ncommand = "/opt/mcp-keyring"\n'
                             'args = ["run", "--", "npx"]\n'
                             'env = { GITHUB_TOKEN = "keyring:github/GITHUB_TOKEN" }\n')
    assert fake_keyring.all()
    assert (tmp_path / "config.toml.bak").read_text() == text


def test_migrate_end_to_end_then_run(fake_keyring, tmp_path, capsys):
    p = tmp_path / "claude_desktop_config.json"
    p.write_text(json.dumps(CONFIG))
    assert main(["migrate", str(p), "--dry-run", "--launcher", "/opt/mcp-keyring"]) == 0
    assert "Dry run: 2 secret(s) would move" in capsys.readouterr().out
    assert json.loads(p.read_text()) == CONFIG and fake_keyring.all() == {}

    assert main(["migrate", str(p), "--launcher", "/opt/mcp-keyring"]) == 0
    out = capsys.readouterr().out
    assert "github: env GITHUB_PERSONAL_ACCESS_TOKEN -> keyring:github/GITHUB_PERSONAL_ACCESS_TOKEN" in out
    assert "brave: arg --api-key -> keyring:brave/api-key" in out
    assert "remote: left header Authorization in place" in out
    assert "Moved 2 secret(s)" in out and ".bak" in out
    new = json.loads(p.read_text())
    assert "ghp_" not in p.read_text() and "BSAxyz" not in p.read_text()
    assert json.loads((tmp_path / "claude_desktop_config.json.bak").read_text()) == CONFIG
    assert fake_keyring.all()["mcp-keyring\x00brave/api-key"] == "BSAxyz123456"

    # What the client would now start resolves back to the original values.
    gh = new["mcpServers"]["github"]
    env = dict(os.environ, **gh["env"])
    args = gh["args"][gh["args"].index("--") + 1:]
    res = cli("run", "--", sys.executable, "-c",
              "import os; print(os.environ['GITHUB_PERSONAL_ACCESS_TOKEN'])", env=env)
    assert res.stdout.strip() == "ghp_" + "a" * 36 and args[0] == "npx"
    brave_args = new["mcpServers"]["brave"]["args"]
    res = cli("run", "--", sys.executable, "-c", "import sys; print(sys.argv[1:])",
              *brave_args[brave_args.index("--") + 3:])
    assert res.stdout.strip() == "['--api-key', 'BSAxyz123456']"

    # Running it again finds nothing left to move.
    assert main(["migrate", str(p)]) == 0
    assert "Nothing to move." in capsys.readouterr().out


def test_migrate_does_not_touch_the_file_when_the_keyring_fails(tmp_path, monkeypatch, capsys):
    import keyring
    from keyring.backends import fail

    keyring.set_keyring(fail.Keyring())
    p = tmp_path / "mcp.json"
    p.write_text(json.dumps(CONFIG))
    assert main(["migrate", str(p)]) == 2
    assert "was not changed" in capsys.readouterr().err
    assert json.loads(p.read_text()) == CONFIG
    assert not (tmp_path / "mcp.json.bak").exists()


def test_migrate_errors(tmp_path, capsys):
    assert main(["migrate", str(tmp_path / "nope.json")]) == 2
    c = tmp_path / "c.json"
    c.write_text('{"servers": {"a": {"command": "x", "env": {"A_TOKEN": "abc"}}}, // x\n')
    assert main(["migrate", str(c)]) == 2
    assert capsys.readouterr().err.strip()   # broken JSON: an error, not a traceback
