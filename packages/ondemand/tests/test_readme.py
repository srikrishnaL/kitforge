"""The README matches the CLI and the code."""

import subprocess
import sys
from pathlib import Path

README = (Path(__file__).parent.parent / "README.md").read_text()


def test_readme_mentions_every_option():
    for cmd, flags in (("run", ("--idle", "--watch", "--name", "--cache-dir", "--start-timeout",
                                "--quiet", "--log", "--key-env")),
                       ("status", ("--json",)),
                       ("forget", ("--name", "--all", "--key-env"))):
        res = subprocess.run([sys.executable, "-m", "ondemand", cmd, "--help"],
                             capture_output=True, text=True)
        for flag in flags:
            assert flag in res.stdout
            assert f"`{flag}" in README


def test_install_name_matches_pyproject():
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert 'name = "mcp-ondemand"' in pyproject
    assert "pip install mcp-ondemand" in README


def test_log_lines_match_the_code():
    src = (Path(__file__).parent.parent / "src" / "ondemand" / "supervisor.py").read_text()
    assert 'f"started the server (pid {proc.pid}) for {reason}"' in src
    assert "mcp-ondemand: started the server (pid 48211) for tools/call" in README
    assert 'f"idle for {self.idle:g}s"' in src
    assert "mcp-ondemand: stopped the server (idle for 300s)" in README
