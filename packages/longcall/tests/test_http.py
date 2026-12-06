"""longcall http in front of a Streamable HTTP server built with the MCP Python SDK, with the
SDK's own HTTP client (1.x or 2.x). Needs Python 3.10+, httpx and uvicorn."""

import asyncio
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("mcp")
pytest.importorskip("uvicorn")
httpx = pytest.importorskip("httpx")

from mcp import ClientSession  # noqa: E402

try:  # SDK 2.x
    from mcp.client.streamable_http import streamable_http_client as http_client
except ImportError:  # SDK 1.x
    from mcp.client.streamable_http import streamablehttp_client as http_client

SERVER = str(Path(__file__).parent / "servers" / "sdk_server.py")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port, proc, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise RuntimeError(proc.stderr.read().decode(errors="replace"))
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return
        except OSError:
            time.sleep(0.2)
    raise TimeoutError(f"nothing listening on {port}")


@pytest.fixture
def proxy(request):
    """Start the SDK server and longcall http in front of it; yields the local URL."""
    procs = []

    def start(*flags, json_response=False):
        up, local = free_port(), free_port()
        server = subprocess.Popen(
            [sys.executable, SERVER, "--http", str(up)] + (["--json"] if json_response else []),
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        procs.append(server)
        wait_port(up, server)
        proc = subprocess.Popen(
            [sys.executable, "-m", "longcall", "http", f"http://127.0.0.1:{up}/mcp",
             "--port", str(local), *flags],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        procs.append(proc)
        wait_port(local, proc)
        return f"http://127.0.0.1:{local}/mcp"

    yield start
    for proc in reversed(procs):
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def attr(obj, camel, snake):
    return getattr(obj, snake) if hasattr(obj, snake) else getattr(obj, camel)


def is_error(result):
    return bool(attr(result, "isError", "is_error"))


def job(result):
    return attr(result, "_meta", "meta")["longcall"]["job_id"]


async def fetch(session, job_id):
    while True:
        result = await session.call_tool("longcall_result", {"job_id": job_id})
        if "still running" not in result.content[0].text:
            return result


async def session_run(url, fn):
    async with http_client(url) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await fn(session)


@pytest.mark.parametrize("json_response", [False, True], ids=["sse", "json"])
def test_slow_call_gets_a_job_then_the_result(proxy, json_response):
    url = proxy("--timeout", "0.5", "--quiet", json_response=json_response)

    async def go(session):
        tools = (await session.list_tools()).tools
        fast = await session.call_tool("sleep", {"seconds": 0, "text": "fast"})
        slow = await session.call_tool("sleep", {"seconds": 1.5, "text": "slow"})
        between = await session.call_tool("ping", {})  # the session still works meanwhile
        done = await fetch(session, job(slow))
        typed = await session.call_tool("report", {"seconds": 1.2})
        typed_done = await fetch(session, job(typed))
        return tools, fast, slow, between, done, typed, typed_done

    tools, fast, slow, between, done, typed, typed_done = asyncio.run(
        asyncio.wait_for(session_run(url, go), 60))
    assert [t.name for t in tools] == ["sleep", "report", "ping", "longcall_result"]
    assert fast.content[0].text == "fast" and not is_error(fast)
    assert "still running" in slow.content[0].text and not is_error(slow)
    assert between.content[0].text == "pong"
    assert done.content[0].text == "slow" and not is_error(done)
    assert is_error(typed) and "longcall_result" in typed.content[0].text
    assert attr(typed_done, "structuredContent", "structured_content") == {"rows": 3}


def _sdk_version():
    from importlib.metadata import version

    return tuple(int(p) for p in version("mcp").split(".")[:2] if p.isdigit())


@pytest.mark.skipif(_sdk_version() < (1, 25),
                    reason="old SDK servers (1.10 to 1.12 tested) stop after any cancelled request")
def test_error_mode_answers_with_a_timeout_error(proxy):
    url = proxy("--mode", "error", "--timeout", "0.3", "--quiet")

    async def go(session):
        tools = (await session.list_tools()).tools
        timed_out = await session.call_tool("sleep", {"seconds": 30, "text": "x"})
        after = await session.call_tool("ping", {})
        return tools, timed_out, after

    tools, timed_out, after = asyncio.run(asyncio.wait_for(session_run(url, go), 60))
    assert "longcall_result" not in [t.name for t in tools]
    assert is_error(timed_out) and "timed out after 0.3s" in timed_out.content[0].text
    assert after.content[0].text == "pong"


def test_per_tool_off_passes_the_call_through(proxy):
    url = proxy("--timeout", "0.3", "--tool", "sleep=off", "--quiet")

    async def go(session):
        return await session.call_tool("sleep", {"seconds": 1, "text": "waited"})

    result = asyncio.run(asyncio.wait_for(session_run(url, go), 60))
    assert result.content[0].text == "waited" and not is_error(result)


def test_raw_requests(proxy):
    """Unknown jobs, upstream errors and other methods, with a plain HTTP client."""
    url = proxy("--timeout", "0.5", "--quiet", json_response=True)
    headers = {"accept": "application/json, text/event-stream",
               "content-type": "application/json"}

    def call(client, msg, extra=None):
        return client.post(url, content=json.dumps(msg), headers=dict(headers, **(extra or {})),
                           follow_redirects=True)

    with httpx.Client(timeout=30) as client:
        # a session id the server doesn't know: the server's own status comes back
        gone = call(client, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "ping", "arguments": {}}},
                    {"mcp-session-id": "nope", "mcp-protocol-version": "2025-06-18"})
        assert gone.status_code in (400, 404)
        # longcall_result is answered by the proxy itself
        missing = call(client, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                "params": {"name": "longcall_result",
                                           "arguments": {"job_id": "job-x"}}})
        assert missing.status_code == 200
        body = missing.json()
        assert body["id"] == 2 and body["result"]["isError"] is True
        assert "No job 'job-x'" in body["result"]["content"][0]["text"]


def test_bad_arguments(capsys):
    from longcall.cli import main

    with pytest.raises(SystemExit):
        main(["http", "ftp://example.com/mcp"])
    assert "not an http(s) URL" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["http", "https://example.com/mcp", "--", "python", "server.py"])
    assert "not a command" in capsys.readouterr().err


def test_sdk2_client_on_the_stateless_protocol(proxy):
    """SDK 2.x's Client speaks 2026-07-28 (no sessions); results need resultType."""
    try:
        from mcp import Client
    except ImportError:
        pytest.skip("SDK 1.x has no 2026-07-28 Client")
    url = proxy("--timeout", "0.5", "--quiet")

    async def go():
        async with Client(url) as client:
            tools = (await client.list_tools()).tools
            slow = await client.call_tool("sleep", {"seconds": 1.5, "text": "slow"})
            while True:
                done = await client.call_tool("longcall_result", {"job_id": job(slow)})
                if "still running" not in done.content[0].text:
                    return tools, slow, done

    tools, slow, done = asyncio.run(asyncio.wait_for(go(), 60))
    assert [t.name for t in tools][-1] == "longcall_result"
    assert "still running" in slow.content[0].text
    assert done.content[0].text == "slow"
