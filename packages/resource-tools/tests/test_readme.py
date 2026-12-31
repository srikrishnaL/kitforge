"""The README matches the CLI and the code."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text()


def test_readme_mentions_every_option():
    res = subprocess.run([sys.executable, "-m", "resource_tools", "proxy", "--help"],
                         capture_output=True, text=True)
    for flag in ("--only", "--prefix", "--max-chars", "--quiet", "--log"):
        assert flag in res.stdout
        assert f"`{flag}" in README


def test_readme_mentions_every_http_option():
    res = subprocess.run([sys.executable, "-m", "resource_tools", "http", "--help"],
                         capture_output=True, text=True)
    for flag in ("--port", "--host", "--timeout", "--only", "--prefix", "--max-chars", "--quiet",
                 "--log"):
        assert flag in res.stdout
        assert flag in README
    assert 'pip install "mcp-resource-tools[http]"' in README


def test_readme_example_output_matches_the_code():
    from resource_tools.render import render_resource_list

    from servers_data import RESOURCES, TEMPLATES

    text = render_resource_list({"resources": RESOURCES},
                                {"resourceTemplates": TEMPLATES})["content"][0]["text"]
    assert text in README


def test_readme_report_line_matches_the_code(proxy):
    p = proxy()
    p.request(0, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "t", "version": "1"}})
    line = p.close().strip().splitlines()[0]
    assert line in README


def test_install_name_and_version_match():
    import resource_tools

    pyproject = (ROOT / "pyproject.toml").read_text()
    assert 'name = "mcp-resource-tools"' in pyproject
    assert f'version = "{resource_tools.__version__}"' in pyproject
    assert f"## {resource_tools.__version__} " in (ROOT / "CHANGELOG.md").read_text()
    assert "pip install mcp-resource-tools" in README


def test_readme_page_line_matches_the_code():
    from resource_tools.render import page_text, render_read

    body = {"contents": [{"uri": "docs://api/reference", "text": "x" * 182113}]}
    out = page_text(render_read("docs://api/reference", body), "docs://api/reference", 0,
                    40000, "read_resource")["content"][0]["text"]
    assert out.rpartition("\n\n")[2] in README
