"""The README matches the CLI."""

import subprocess
import sys
from pathlib import Path

README = (Path(__file__).parent.parent / "README.md").read_text()


def test_readme_mentions_every_proxy_option():
    res = subprocess.run([sys.executable, "-m", "longcall", "proxy", "--help"],
                         capture_output=True, text=True)
    for flag in ("--timeout", "--tool", "--mode", "--cancel-after", "--wait", "--keep",
                 "--result-tool", "--quiet", "--log"):
        assert flag in res.stdout
        assert f"`{flag}" in README


def test_readme_placeholder_text_matches_the_proxy():
    from longcall import Keeper

    sent = []
    k = Keeper(timeout=50, send_client=sent.append)
    k.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "run_report"}})
    k._deadline("longcall-1")
    k.close()
    text = sent[0]["result"]["content"][0]["text"]
    job = sent[0]["result"]["_meta"]["longcall"]["job_id"]
    flat = " ".join(README.split())
    assert " ".join(text.replace(job, "job-5f0c2a91").split()) in flat


def test_readme_python_example_options_exist():
    from longcall import Keeper

    Keeper(timeout=50, tools={"export": 600, "ping": None}).close()


def test_readme_mentions_the_http_options():
    res = subprocess.run([sys.executable, "-m", "longcall", "http", "--help"],
                         capture_output=True, text=True)
    for flag in ("--host", "--port", "--timeout", "--mode"):
        assert flag in res.stdout
        assert f"`{flag}" in README or f"{flag} " in README
    assert 'pip install "longcall[http]"' in README
