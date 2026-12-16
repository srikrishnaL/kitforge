"""toolcap http in front of a Streamable HTTP server built with the MCP Python SDK, with the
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
pytest.importorskip("httpx")

from mcp import ClientSession  # noqa: E402

try:  # SDK 2.x
    from mcp.client.streamable_http import streamable_http_client as http_client
except ImportError:  # SDK 1.x
    from mcp.client.streamable_http import streamablehttp_client as http_client

SERVER = str(Path(__file__).parent / "servers" / "sdk_http.py")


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


@pytest.mark.parametrize("json_response", [False, True], ids=["sse", "json"])
def test_sdk_client_pages_a_big_result_through_toolcap_http(json_response):
    up, local = free_port(), free_port()
    server = subprocess.Popen([sys.executable, SERVER, str(up)]
                              + (["--json"] if json_response else []),
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    proxy = subprocess.Popen([sys.executable, "-m", "toolcap", "http",
                              f"http://127.0.0.1:{up}/mcp", "--port", str(local),
                              "--max-tokens", "2000"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    async def go():
        async with http_client(f"http://127.0.0.1:{local}/mcp") as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                tools = {t.name: t for t in (await session.list_tools()).tools}
                ids, cursor, pages = [], "", 0
                while True:
                    args = {"count": 400}
                    if cursor:
                        args["cursor"] = cursor
                    result = await session.call_tool("list_components", args)
                    doc = json.loads(result.content[0].text)
                    ids += [item["id"] for item in doc["items"]]
                    cursor = doc["page"]["next_cursor"]
                    pages += 1
                    if not cursor:
                        break
                ran = (await session.call_tool("calls", {})).content[0].text
                return tools, ids, pages, ran

    try:
        wait_port(up, server)
        wait_port(local, proxy)
        tools, ids, pages, ran = asyncio.run(asyncio.wait_for(go(), 60))
    finally:
        for proc in (proxy, server):
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
    schema = getattr(tools["list_components"], "input_schema", None) \
        or tools["list_components"].inputSchema
    assert "cursor" in schema["properties"]
    assert ids == [f"button-{i}" for i in range(400)] and pages > 3
    assert ran == "1"  # later pages came from toolcap's memory
    assert "list_components: result of about" in proxy.stderr.read().decode()
