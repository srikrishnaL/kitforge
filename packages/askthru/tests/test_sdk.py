"""The official MCP Python SDK on both ends: a client without elicitation support talks
through askthru to an SDK server whose tools ask the user. Runs with whichever SDK is installed
(1.x or 2.x); needs Python 3.10+."""

import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

SERVER = str(Path(__file__).parent / "servers" / "sdk_server.py")
PROXIED = StdioServerParameters(
    command=sys.executable,
    args=["-m", "askthru", "proxy", "--quiet", "--", sys.executable, SERVER])

try:
    from mcp import Client  # SDK 2.x
except ImportError:
    Client = None


def attr(obj, camel, snake):
    """SDK 1.x names result fields like the wire (isError), 2.x in snake_case (is_error)."""
    return getattr(obj, snake) if hasattr(obj, snake) else getattr(obj, camel)


def question_id(result):
    return attr(result, "_meta", "meta")["askthru"]["questions"][0]["question_id"]


def test_session_client_relays_questions_through_the_model():
    async def go():
        async with stdio_client(PROXIED) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = [t.name for t in (await session.list_tools()).tools]
                asked = await session.call_tool("signup", {"name": "ann"})
                bad = await session.call_tool("askthru_answer", {
                    "question_id": question_id(asked), "content": {"plan": "gold"}})
                done = await session.call_tool("askthru_answer", {
                    "question_id": question_id(asked),
                    "content": {"email": "ann@example.com", "plan": "Pro", "seats": "3"}})
                confirm = await session.call_tool("delete", {"path": "/tmp/x"})
                kept = await session.call_tool("askthru_answer", {
                    "question_id": question_id(confirm), "action": "decline"})
                pong = await session.call_tool("ping", {})
                return tools, asked, bad, done, confirm, kept, pong

    tools, asked, bad, done, confirm, kept, pong = asyncio.run(asyncio.wait_for(go(), 60))
    assert tools[-1] == "askthru_answer" and "signup" in tools
    assert not attr(asked, "isError", "is_error")
    assert "Which email and plan should ann use?" in asked.content[0].text
    assert "- email" in asked.content[0].text
    assert attr(bad, "isError", "is_error") and "plan: must be one of" in bad.content[0].text
    assert done.content[0].text == "signed up ann <ann@example.com> on pro with 3 seats"
    assert "Delete /tmp/x?" in confirm.content[0].text
    assert kept.content[0].text == "kept /tmp/x (decline)"
    assert pong.content[0].text == "pong"


@pytest.mark.skipif(Client is None, reason="the 2026-07-28 client is in MCP SDK 2.x")
@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_sdk2_resolver_questions_on_both_protocols(mode):
    async def go():
        async with Client(PROXIED, mode=mode) as client:
            version = client.protocol_version
            asked = await client.call_tool("transfer", {"amount": 5})
            done = await client.call_tool("askthru_answer", {
                "question_id": question_id(asked), "content": {"approve": "yes"}})
            again = await client.call_tool("transfer", {"amount": 7})
            no = await client.call_tool("askthru_answer", {
                "question_id": question_id(again), "action": "decline"})
            return version, asked, done, no

    version, asked, done, no = asyncio.run(asyncio.wait_for(go(), 60))
    assert (version >= "2026-07-28") == (mode == "auto")
    assert "Approve a transfer of 5 dollars?" in asked.content[0].text
    assert done.content[0].text == "moved 5"
    assert no.content[0].text.startswith("not moved")


@pytest.mark.skipif(Client is None, reason="the 2026-07-28 client is in MCP SDK 2.x")
def test_sdk2_client_with_elicitation_still_answers_itself():
    from mcp.server.elicitation import AcceptedElicitation  # noqa: F401

    seen = []

    async def elicit(context, params):
        import mcp_types as types

        seen.append(params.message)
        return types.ElicitResult(action="accept", content={"approve": True})

    async def go():
        async with Client(PROXIED, mode="auto", elicitation_callback=elicit) as client:
            tools = [t.name for t in (await client.list_tools()).tools]
            return tools, await client.call_tool("transfer", {"amount": 9})

    tools, result = asyncio.run(asyncio.wait_for(go(), 60))
    assert "askthru_answer" not in tools
    assert result.content[0].text == "moved 9" and seen == ["Approve a transfer of 9 dollars?"]
