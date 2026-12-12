"""The official MCP Python SDK client, which reads only the page it asked for, sees every tool."""

import subprocess
import sys
from pathlib import Path

import pytest

from conftest import SERVER

mcp = pytest.importorskip("mcp")
anyio = pytest.importorskip("anyio")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402


async def list_tools(args):
    params = StdioServerParameters(command=sys.executable, args=args)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.list_tools()
            call = await session.call_tool("tool_6", {})
            return result, call


def cursor(result):
    return getattr(result, "nextCursor", None) or getattr(result, "next_cursor", None)


def test_sdk_client_without_allpages_sees_one_page():
    result, _ = anyio.run(list_tools, [SERVER])
    assert len(result.tools) == 3 and cursor(result) == "c1"


def test_sdk_client_with_allpages_sees_every_tool():
    result, call = anyio.run(list_tools, ["-m", "allpages", "proxy", "--quiet", "--",
                                          sys.executable, SERVER])
    assert [t.name for t in result.tools] == [f"tool_{i}" for i in range(7)]
    assert cursor(result) is None
    assert call.content[0].text == "tool_6"


HTTP_SERVER = str(Path(__file__).parent / "servers" / "paged_http.py")


def _free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_port(port, proc, timeout=30):
    import socket
    import time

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


async def _http_list_tools(url):
    from mcp import ClientSession

    try:
        from mcp.client.streamable_http import streamable_http_client as connect
    except ImportError:  # SDK before 1.24
        from mcp.client.streamable_http import streamablehttp_client as connect
    async with connect(url) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            result = await session.list_tools()
            call = await session.call_tool("tool_6", {})
            return result, call


@pytest.mark.parametrize("sse", [False, True])
def test_sdk_client_through_allpages_http_sees_every_tool(sse):
    pytest.importorskip("uvicorn")
    pytest.importorskip("httpx")
    up, local = _free_port(), _free_port()
    server = subprocess.Popen([sys.executable, HTTP_SERVER, str(up)] + (["--sse"] if sse else []),
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    proxy = subprocess.Popen([sys.executable, "-m", "allpages", "http",
                              f"http://127.0.0.1:{up}/mcp", "--port", str(local)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        _wait_port(up, server)
        _wait_port(local, proxy)
        direct, _ = anyio.run(_http_list_tools, f"http://127.0.0.1:{up}/mcp")
        assert len(direct.tools) == 3 and cursor(direct) == "c1"
        result, call = anyio.run(_http_list_tools, f"http://127.0.0.1:{local}/mcp")
        assert [t.name for t in result.tools] == [f"tool_{i}" for i in range(7)]
        assert cursor(result) is None
        assert call.content[0].text == "tool_6"
    finally:
        for proc in (proxy, server):
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
    assert "tools/list: joined 3 pages, 7 tools" in proxy.stderr.read().decode()
