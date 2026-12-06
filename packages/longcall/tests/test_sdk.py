"""The official MCP Python SDK's stdio client, talking through longcall to an SDK server with
slow tools. Runs with whichever SDK is installed (1.x or 2.x); needs Python 3.10+."""

import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

SERVER = str(Path(__file__).parent / "servers" / "sdk_server.py")


def proxied(*flags):
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "longcall", "proxy", "--quiet", *flags, "--", sys.executable, SERVER])


def attr(obj, camel, snake):
    """SDK 1.x names result fields like the wire (isError), 2.x in snake_case (is_error)."""
    return getattr(obj, snake) if hasattr(obj, snake) else getattr(obj, camel)


def is_error(result):
    return bool(attr(result, "isError", "is_error"))


def job(result):
    meta = attr(result, "_meta", "meta")
    return meta["longcall"]["job_id"]


async def fetch(session, job):
    while True:
        result = await session.call_tool("longcall_result", {"job_id": job})
        if "still running" not in result.content[0].text:
            return result


def test_sdk_client_gets_a_job_then_the_result():
    async def go():
        async with stdio_client(proxied("--timeout", "0.5")) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                fast = await session.call_tool("sleep", {"seconds": 0, "text": "fast"})
                slow = await session.call_tool("sleep", {"seconds": 1.5, "text": "slow"})
                done = await fetch(session, job(slow))
                typed = await session.call_tool("report", {"seconds": 1.2})
                typed_done = await fetch(session, job(typed))
                return tools, fast, slow, done, typed, typed_done

    tools, fast, slow, done, typed, typed_done = asyncio.run(asyncio.wait_for(go(), 60))
    assert [t.name for t in tools] == ["sleep", "report", "ping", "longcall_result"]
    assert fast.content[0].text == "fast" and not is_error(fast)
    assert "still running" in slow.content[0].text and not is_error(slow)
    assert done.content[0].text == "slow" and not is_error(done)
    # report declares an outputSchema, so its placeholder is an error result the client accepts
    assert is_error(typed) and "longcall_result" in typed.content[0].text
    assert attr(typed_done, "structuredContent", "structured_content") == {"rows": 3}


def _sdk_version():
    from importlib.metadata import version

    return tuple(int(p) for p in version("mcp").split(".")[:2] if p.isdigit())


@pytest.mark.skipif(_sdk_version() < (1, 25),
                    reason="old SDK servers (1.10 to 1.12 tested) stop after any cancelled request")
def test_sdk_server_gets_the_cancel_in_error_mode():
    async def go():
        async with stdio_client(proxied("--mode", "error", "--timeout", "0.3")) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                timed_out = await session.call_tool("sleep", {"seconds": 30, "text": "x"})
                after = await session.call_tool("sleep", {"seconds": 0, "text": "still works"})
                return timed_out, after

    timed_out, after = asyncio.run(asyncio.wait_for(go(), 60))
    assert is_error(timed_out) and "timed out after 0.3s" in timed_out.content[0].text
    assert after.content[0].text == "still works"
