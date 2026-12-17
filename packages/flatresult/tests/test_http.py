"""flatresult http in front of a Streamable HTTP server built with the MCP Python SDK, with
the SDK's own HTTP client (1.x or 2.x). Needs Python 3.10+, httpx and uvicorn."""

import asyncio
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("mcp")
pytest.importorskip("uvicorn")
pytest.importorskip("httpx")

from mcp import ClientSession  # noqa: E402

try:  # SDK 2.x
    from mcp.client.streamable_http import streamable_http_client as http_client
except ImportError:  # SDK 1.x
    from mcp.client.streamable_http import streamablehttp_client as http_client

SERVER = str(Path(__file__).parent / "servers" / "sdk_http.py")
FRAME_TEXT = ('Resource: frame-1 <file:///design/frame-1.json> (application/json)\n\n'
              '{"width": 320, "height": 640}')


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


def dump(result):
    return [c.model_dump(exclude_none=True) for c in result.content]


@pytest.fixture(params=[False, True], ids=["sse", "json"])
def proxied(request):
    up, local = free_port(), free_port()
    server = subprocess.Popen([sys.executable, SERVER, str(up)]
                              + (["--json"] if request.param else []),
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    proxy = subprocess.Popen([sys.executable, "-m", "flatresult", "http",
                              f"http://127.0.0.1:{up}/mcp", "--port", str(local)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_port(up, server)
        wait_port(local, proxy)
        yield f"http://127.0.0.1:{local}/mcp", proxy
    finally:
        for proc in (proxy, server):
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


def test_session_client_through_flatresult_http(proxied):
    url, proxy = proxied

    async def go():
        async with http_client(url) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                return (dump(await session.call_tool("get_design", {})),
                        dump(await session.call_tool("get_notes", {})))

    design, notes = asyncio.run(asyncio.wait_for(go(), 60))
    assert design == [{"type": "text", "text": FRAME_TEXT}]
    assert notes == [{"type": "text", "text": "file:///notes.md (text/markdown):\n# Notes"}]
    proxy.terminate()
    proxy.wait(timeout=10)
    assert "resource_link -> inline contents" in proxy.stderr.read().decode()


def test_modern_client_through_flatresult_http(proxied):
    """SDK 2.x's Client speaks 2026-07-28 over HTTP: no sessions, routing headers."""
    client_mod = pytest.importorskip("mcp.client.client")
    url, _ = proxied

    async def go():
        async with client_mod.Client(url) as client:
            return dump(await client.call_tool("get_design", {}))

    assert asyncio.run(asyncio.wait_for(go(), 60)) == [{"type": "text", "text": FRAME_TEXT}]
