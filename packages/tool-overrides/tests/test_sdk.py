"""End-to-end with a real MCP Python SDK client and server (whichever SDK is installed; the
SDK needs Python 3.10+)."""

import asyncio
import os
import sys
from pathlib import Path

import pytest

mcp = pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

SDK_SERVER = str(Path(__file__).parent / "servers" / "sdk_server.py")


def session_run(flags, work):
    params = StdioServerParameters(command=sys.executable, env=dict(os.environ), args=[
        "-m", "mcp_tool_overrides", "proxy", "--quiet", *flags, "--", sys.executable,
        SDK_SERVER])

    async def go():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await work(session)
    return asyncio.run(go())


def _text(result):
    return result.content[0].text


def _is_error(result):
    return result.is_error if hasattr(result, "is_error") else result.isError


def test_sdk_client_sees_the_overrides_and_the_server_gets_fixed_args():
    async def work(session):
        listed = await session.list_tools()
        tools = {t.name: t for t in listed.tools}
        made = await session.call_tool("new_issue", {"title": "Crash on start"})
        hidden = None
        try:
            hidden = await session.call_tool("delete_repo", {"owner": "a", "repo": "b"})
        except Exception as exc:  # SDK clients raise on a JSON-RPC error
            hidden = exc
        return tools, made, hidden

    tools, made, hidden = session_run(
        ["--hide", "delete_*", "--rename", "create_issue=new_issue",
         "--fix", "create_issue.owner=acme", "--fix", "create_issue.repo=web",
         "--default", "create_issue.labels=bug",
         "--append", "create_issue=Only for acme/web."], work)
    assert list(tools) == ["new_issue"]
    schema = tools["new_issue"].inputSchema if hasattr(tools["new_issue"], "inputSchema") \
        else tools["new_issue"].input_schema
    assert sorted(schema["properties"]) == ["labels", "title"]
    assert tools["new_issue"].description.endswith("\n\nOnly for acme/web.")
    assert not _is_error(made)
    assert _text(made) == "created in acme/web: Crash on start [bug]"
    if isinstance(hidden, Exception):
        assert "Unknown tool" in str(hidden)
    else:
        assert _is_error(hidden)
