"""The official MCP Python SDK: an SDK server behind the proxy, used by an SDK client that only
calls tools. Runs with whichever SDK is installed (1.x or 2.x); needs Python 3.10+."""

import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

SERVER = str(Path(__file__).parent / "servers" / "sdk_server.py")
PARAMS = StdioServerParameters(
    command=sys.executable,
    args=["-m", "resource_tools", "proxy", "--quiet", "--", sys.executable, SERVER])


def texts(result):
    return "\n".join(b.text for b in result.content if getattr(b, "type", "") == "text")


async def use_tools(session):
    tools = [t.name for t in (await session.list_tools()).tools]
    listed = texts(await session.call_tool("list_resources", {}))
    intro = texts(await session.call_tool("read_resource", {"uri": "docs://guide/intro"}))
    topic = texts(await session.call_tool("read_resource", {"uri": "docs://guide/setup"}))
    prompts = texts(await session.call_tool("list_prompts", {}))
    prompt = texts(await session.call_tool("get_prompt",
                                           {"name": "review", "arguments": {"path": "a.py"}}))
    own = texts(await session.call_tool("search", {"query": "x"}))
    return tools, listed, intro, topic, prompts, prompt, own


def check(out):
    tools, listed, intro, topic, prompts, prompt, own = out
    assert tools == ["search", "list_resources", "read_resource", "list_prompts", "get_prompt"]
    assert "- docs://guide/intro" in listed and "docs://guide/{topic}" in listed
    assert intro == "# Intro\nInstall with pip."
    assert topic == "Guide for setup."
    assert "- review: Review a file.\n  Arguments: path (required)" in prompts
    assert prompt.endswith("[user]\nReview a.py.")
    assert own == "found x"


def test_session_client():
    async def go():
        async with stdio_client(PARAMS) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await use_tools(session)

    check(asyncio.run(asyncio.wait_for(go(), 60)))


def test_stateless_client():
    try:
        from mcp import Client
    except ImportError:
        pytest.skip("SDK 1.x has no 2026-07-28 client")

    async def go():
        async with Client(PARAMS) as client:
            return await use_tools(client)

    check(asyncio.run(asyncio.wait_for(go(), 60)))


def test_stateless_client_and_server_without_tools():
    try:
        from mcp import Client
    except ImportError:
        pytest.skip("SDK 1.x has no 2026-07-28 client")
    import os

    raw = str(Path(__file__).parent / "servers" / "raw_server.py")
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "resource_tools", "proxy", "--quiet", "--", sys.executable, raw],
        env=dict(os.environ, NO_TOOLS="1"))

    async def go():
        async with Client(params) as client:
            tools = [t.name for t in (await client.list_tools()).tools]
            read = await client.call_tool("read_resource", {"uri": "docs://guide/intro"})
            return tools, texts(read)

    tools, text = asyncio.run(asyncio.wait_for(go(), 60))
    assert tools == ["list_resources", "read_resource", "list_prompts", "get_prompt"]
    assert text == "# Intro\nInstall with pip."
