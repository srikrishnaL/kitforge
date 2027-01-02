"""The README matches the CLI and the code."""

import subprocess
import sys
from pathlib import Path

README = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")


def _help(*cmd):
    return subprocess.run([sys.executable, "-m", "on_event", *cmd, "--help"],
                          capture_output=True, text=True).stdout


def test_readme_mentions_every_option():
    for cmd in ("list", "watch", "run"):
        out = _help(cmd)
        import re
        flags = set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", out)) - {"--help"}
        assert flags, out
        for flag in flags:
            assert f"`{flag}" in README, flag


def test_install_name_matches_pyproject():
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert 'name = "mcp-on-event"' in pyproject
    assert "pip install mcp-on-event" in README


def test_environment_variables_match_the_code():
    src = (Path(__file__).parent.parent / "src" / "on_event" / "runner.py").read_text()
    for var in ("MCP_EVENT_ID", "MCP_EVENT_NAME", "MCP_EVENT_TIMESTAMP", "MCP_EVENT_DATA",
                "MCP_EVENT_SERVER", "MCP_EVENT_GAP", "MCP_EVENT_CURSOR"):
        assert f'"{var}"' in src
        assert f"`{var}" in README


def test_log_lines_match_the_code():
    src = (Path(__file__).parent.parent / "src" / "on_event" / "runner.py").read_text()
    assert "the push stream sent nothing" in (Path(__file__).parent.parent / "src" / "on_event" / "rpc.py").read_text()
    assert 'f"skipped event {event_id}: already handled"' in src


def test_run_file_keys_are_in_the_readme():
    from on_event.cli import SPEC_KEYS
    for key in SPEC_KEYS:
        assert f'`"{key}"`' in README, key
