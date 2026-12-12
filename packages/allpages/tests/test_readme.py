"""The README matches the CLI and the code."""

import subprocess
import sys
from pathlib import Path

README = (Path(__file__).parent.parent / "README.md").read_text()


def test_readme_mentions_every_option():
    for cmd, flags in (("proxy", ("--max-pages", "--only", "--quiet", "--log")),
                       ("check", ("--timeout", "--json")),
                       ("http", ("--port", "--host", "--timeout", "--max-pages", "--only",
                                 "--quiet", "--log"))):
        res = subprocess.run([sys.executable, "-m", "allpages", cmd, "--help"],
                             capture_output=True, text=True)
        for flag in flags:
            assert flag in res.stdout
            assert f"`{flag}" in README or f"[{flag}" in README


def test_readme_report_lines_match_the_code():
    from allpages.check import describe

    text = describe({"server": "acme-gateway 2.4.0", "lists": {
        "tools/list": {"key": "tools", "pages": [50, 50, 37], "total": 137, "first_page": 50,
                       "note": ""},
        "prompts/list": {"key": "prompts", "pages": [4], "total": 4, "first_page": 4,
                         "note": ""}}})
    assert text in README
    assert "allpages: tools/list: joined 3 pages, 137 tools" in README


def test_install_name_matches_pyproject():
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert 'name = "mcp-allpages"' in pyproject
    assert "pip install mcp-allpages" in README
