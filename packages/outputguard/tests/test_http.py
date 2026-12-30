"""mcp-outputguard http in front of Streamable HTTP servers, with the MCP Python SDK's own HTTP
client (1.x or 2.x), which checks structuredContent against the cached outputSchema. Needs
Python 3.10+, httpx and uvicorn."""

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

SERVERS = Path(__file__).parent / "servers"
NAMES = ["update_issue", "search", "stats", "legacy"]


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


def stop(*procs):
    for proc in procs:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def _get(obj, new, old):
    return getattr(obj, new) if hasattr(obj, new) else getattr(obj, old)


def calls(url, names):
    async def go():
        out = {}
        async with http_client(url) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                await session.list_tools()
                for name in names:
                    try:
                        result = await session.call_tool(name, {})
                        out[name] = (_get(result, "is_error", "isError"),
                                     _get(result, "structured_content", "structuredContent"))
                    except Exception as exc:
                        out[name] = ("raised", str(exc))
        return out
    return asyncio.run(asyncio.wait_for(go(), 60))


@pytest.fixture(params=[False, True], ids=["json", "sse"])
def strict(request):
    up, local = free_port(), free_port()
    server = subprocess.Popen([sys.executable, str(SERVERS / "strict_http.py"), str(up)]
                              + (["--sse"] if request.param else []),
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    proxy = subprocess.Popen([sys.executable, "-m", "mcp_outputguard", "http",
                              f"http://127.0.0.1:{up}/mcp", "--port", str(local)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_port(up, server)
        wait_port(local, proxy)
        yield f"http://127.0.0.1:{up}/mcp", f"http://127.0.0.1:{local}/mcp", proxy
    finally:
        stop(proxy, server)


def test_without_the_proxy_the_sdk_client_rejects_the_results(strict):
    direct, _, _ = strict
    out = calls(direct, NAMES)
    assert all(v[0] == "raised" and "structured content" in v[1].lower()
               for v in out.values()), out


def test_through_mcp_outputguard_http_every_call_succeeds(strict):
    _, url, proxy = strict
    out = calls(url, NAMES + ["describe"])
    assert out == {
        "update_issue": (False, {"changes": {"status": "resolved", "priority": "high"}}),
        "search": (False, {"rows": [1, 2]}),
        "stats": (False, {"name": "x"}),
        "legacy": (False, {"ok": True}),
        "describe": (True, None),
    }
    stop(proxy)
    assert "relaxed the output schema of 5 tools" in proxy.stderr.read().decode()


def test_modern_client_with_sdk_server():
    """SDK 2.x's Client speaks 2026-07-28 over HTTP: no sessions, routing headers."""
    client_mod = pytest.importorskip("mcp.client.client")
    up, local = free_port(), free_port()
    server = subprocess.Popen([sys.executable, str(SERVERS / "sdk_http.py"), str(up)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    proxy = subprocess.Popen([sys.executable, "-m", "mcp_outputguard", "http", "--quiet",
                              f"http://127.0.0.1:{up}/mcp", "--port", str(local)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_port(up, server)
        wait_port(local, proxy)

        async def go():
            async with client_mod.Client(f"http://127.0.0.1:{local}/mcp") as client:
                return await client.call_tool("place_order", {"book": "dune"})

        result = asyncio.run(asyncio.wait_for(go(), 60))
    finally:
        stop(proxy, server)
    assert _get(result, "structured_content", "structuredContent")["order_id"] == "o-1"
