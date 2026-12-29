"""End-to-end tests with real MCP Python SDK clients and servers (whichever SDK is installed).

The SDK client checks structuredContent against the cached outputSchema, as the TypeScript
SDK does, so it shows the errors users hit. The MCP SDK needs Python 3.10+.
"""

import asyncio
import os
import sys
from pathlib import Path

import pytest

mcp = pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

HERE = Path(__file__).parent
STRICT = str(HERE / "servers" / "strict_server.py")
SDK_SERVER = str(HERE / "servers" / "sdk_server.py")
ENV = dict(os.environ)


def proxied(server):
    return StdioServerParameters(command=sys.executable, env=ENV, args=[
        "-m", "mcp_outputguard", "proxy", "--quiet", "--", sys.executable, server])


def calls(params, names):
    async def go():
        out = {}
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                await session.list_tools()
                for name in names:
                    try:
                        result = await session.call_tool(name, {})
                        out[name] = (_get(result, "is_error", "isError"),
                                     _get(result, "structured_content", "structuredContent"))
                    except Exception as exc:  # what the SDK raises on a bad result
                        out[name] = ("raised", str(exc))
        return out
    return asyncio.run(go())


def _get(obj, new, old):
    """SDK 2.x renamed the camelCase attributes."""
    return getattr(obj, new) if hasattr(obj, new) else getattr(obj, old)


NAMES = ["update_issue", "search", "stats", "legacy"]


def test_without_the_proxy_the_sdk_client_rejects_the_results():
    direct = StdioServerParameters(command=sys.executable, args=[STRICT], env=ENV)
    out = calls(direct, NAMES)
    assert all(v[0] == "raised" and "structured content" in v[1].lower()
               for v in out.values()), out


def test_through_the_proxy_every_call_succeeds():
    out = calls(proxied(STRICT), NAMES + ["describe"])
    assert out == {
        "update_issue": (False, {"changes": {"status": "resolved", "priority": "high"}}),
        "search": (False, {"rows": [1, 2]}),
        "stats": (False, {"name": "x"}),
        "legacy": (False, {"ok": True}),
        "describe": (True, None),
    }


def test_sdk_server_through_the_proxy_is_unchanged():
    async def go():
        async with stdio_client(proxied(SDK_SERVER)) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                return tools, await session.call_tool("place_order", {"book": "dune"})

    tools, result = asyncio.run(go())
    assert _get(tools[0], "output_schema", "outputSchema")["type"] == "object"
    assert _get(result, "structured_content", "structuredContent") == {"order_id": "o-1", "total": 12.5, "tags": ["dune"],
                                        "note": None}


def test_modern_client_through_the_proxy():
    """SDK 2.x's Client speaks 2026-07-28: no initialize, an envelope in every request."""
    client_mod = pytest.importorskip("mcp.client.client")

    async def go():
        async with client_mod.Client(proxied(SDK_SERVER)) as client:
            return await client.call_tool("place_order", {"book": "dune"})

    result = asyncio.run(go())
    data = _get(result, "structured_content", "structuredContent")
    assert data["order_id"] == "o-1"
