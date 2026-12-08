"""The official MCP Python SDK client, which reads only the page it asked for, sees every tool."""

import sys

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
