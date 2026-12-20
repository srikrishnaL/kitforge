"""The README matches the CLI and what the commands really print."""

import json
import re
import subprocess
import sys
from pathlib import Path

from mcp_keyring.cli import main

README = (Path(__file__).parent.parent / "README.md").read_text()


def help_text(*cmd):
    return subprocess.run([sys.executable, "-m", "mcp_keyring", *cmd, "--help"],
                          capture_output=True, text=True).stdout


def test_every_option_is_documented():
    for cmd, flags in {
        "run": ["--env-file", "--override", "--no-expand", "--no-exec", "--quiet", "--service"],
        "get": ["--masked"],
        "scan": ["--json"],
        "migrate": ["--server", "--dry-run", "--launcher"],
    }.items():
        h = help_text(cmd)
        for flag in flags:
            assert flag in h, (cmd, flag)
            assert re.search(re.escape(flag) + r"(?![\w-])", README), (cmd, flag)


def test_readme_migrate_output_matches(fake_keyring, tmp_path, capsys):
    p = tmp_path / "claude_desktop_config.json"
    p.write_text(json.dumps({"mcpServers": {
        "github": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"],
                   "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_" + "x" * 36}},
        "brave": {"command": "npx", "args": ["-y", "brave-search-mcp", "--api-key", "BSA123456789"]},
    }}))
    assert main(["migrate", str(p)]) == 0
    out = capsys.readouterr().out.replace(str(tmp_path), "...")
    block = re.search(r"```text\n(github: env.*?)```", README, re.S).group(1)
    assert out == block


def test_readme_missing_message_matches(fake_keyring):
    import os

    res = subprocess.run([sys.executable, "-m", "mcp_keyring", "run", "--", sys.executable, "-c", ""],
                         capture_output=True, text=True, env=dict(os.environ, GH="keyring:github"))
    assert res.stderr in README


def test_readme_example_config_is_valid_json():
    blocks = re.findall(r"```json\n(\{.*?\})\n```", README, re.S)
    assert blocks
    for b in blocks:
        cfg = json.loads(b)
        srv = cfg["mcpServers"]["github"]
        assert srv["args"][:2] == ["run", "--"]
        assert srv["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "keyring:github"


def test_readme_codex_example_matches(tmp_path):
    import pytest

    pytest.importorskip("tomllib" if sys.version_info >= (3, 11) else "tomli")
    from mcp_keyring import configs

    before, after = re.findall(r"```toml\n(.*?)```", README, re.S)
    p = tmp_path / "config.toml"
    p.write_text(before)
    plan = configs.plan_migration(p, launcher=["/Users/ann/.local/bin/mcp-keyring"],
                                  store=lambda e, s: None)
    assert plan.text == after
