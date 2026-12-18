"""The official MCP Python SDK's stdio client, talking through mcp-ondemand to an SDK server.
Runs with whichever SDK is installed (1.x or 2.x); needs Python 3.10+."""

import asyncio
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

SERVER = str(Path(__file__).parent / "servers" / "sdk_server.py")


def params(tmp_path, *flags):
    env = {"MCP_ONDEMAND_CACHE": str(tmp_path / "cache"), "SDK_LOG": str(tmp_path / "log")}
    for name in ("PATH", "HOME", "SYSTEMROOT", "PYTHONPATH"):
        if name in os.environ:
            env[name] = os.environ[name]
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "ondemand", "run", "--quiet", *flags, "--", sys.executable, SERVER],
        env=env)


def starts(tmp_path):
    log = tmp_path / "log"
    return len(log.read_text().splitlines()) if log.exists() else 0


def session(tmp_path, call, *flags):
    async def go():
        async with stdio_client(params(tmp_path, *flags)) as (read, write):
            async with ClientSession(read, write) as s:
                init = await s.initialize()
                tools = [t.name for t in (await s.list_tools()).tools]
                prompts = [p.name for p in (await s.list_prompts()).prompts]
                before = starts(tmp_path)
                text = None
                if call:
                    result = await s.call_tool("forecast", {"city": "Pune"})
                    text = result.content[0].text
                return init, tools, prompts, before, text

    return asyncio.run(asyncio.wait_for(go(), 60))


def test_sdk_client_lists_from_the_cache_and_calls_through(tmp_path):
    init, tools, prompts, before, _ = session(tmp_path, False)
    assert tools == ["forecast"] and prompts == ["trip"]
    assert before == 1  # first session: nothing cached, the server started

    init, tools, prompts, before, text = session(tmp_path, True)
    assert init.instructions == "Ask for a city."
    assert tools == ["forecast"] and prompts == ["trip"]
    assert before == 1  # listed without starting the server
    assert text == "Pune: sunny"
    assert starts(tmp_path) == 2  # the call started it
