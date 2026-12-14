"""askthru http in front of a Streamable HTTP server built with the MCP Python SDK, with the
SDK's own HTTP client (1.x or 2.x) that has no elicitation support. Needs Python 3.10+, httpx
and uvicorn."""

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

try:
    from mcp import Client  # SDK 2.x
except ImportError:
    Client = None

SERVER = str(Path(__file__).parent / "servers" / "sdk_server.py")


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


@pytest.fixture
def proxy():
    """Start the SDK server and askthru http in front of it; yields the local URL."""
    procs = []

    def start(*flags):
        up, local = free_port(), free_port()
        server = subprocess.Popen([sys.executable, SERVER, "--http", str(up)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        procs.append(server)
        wait_port(up, server)
        proc = subprocess.Popen(
            [sys.executable, "-m", "askthru", "http", f"http://127.0.0.1:{up}/mcp",
             "--port", str(local), *flags],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        procs.append(proc)
        wait_port(local, proc)
        return f"http://127.0.0.1:{local}/mcp"

    yield start
    for proc in reversed(procs):
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def attr(obj, camel, snake):
    return getattr(obj, snake) if hasattr(obj, snake) else getattr(obj, camel)


def question_id(result):
    return attr(result, "_meta", "meta")["askthru"]["questions"][0]["question_id"]


def is_error(result):
    return bool(attr(result, "isError", "is_error"))


async def session_run(url, fn):
    async with http_client(url) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await fn(session)


def test_session_questions_go_through_the_model(proxy):
    url = proxy("--quiet")

    async def go(session):
        tools = [t.name for t in (await session.list_tools()).tools]
        asked = await session.call_tool("signup", {"name": "ann"})
        pong = await session.call_tool("ping", {})  # the session works while the server waits
        bad = await session.call_tool("askthru_answer", {
            "question_id": question_id(asked), "content": {"plan": "gold"}})
        done = await session.call_tool("askthru_answer", {
            "question_id": question_id(asked),
            "content": {"email": "ann@example.com", "plan": "Pro", "seats": "3"}})
        again = await session.call_tool("askthru_answer", {"question_id": question_id(asked)})
        confirm = await session.call_tool("delete", {"path": "/tmp/x"})
        kept = await session.call_tool("askthru_answer", {
            "question_id": question_id(confirm), "action": "decline"})
        return tools, asked, pong, bad, done, again, confirm, kept

    tools, asked, pong, bad, done, again, confirm, kept = asyncio.run(
        asyncio.wait_for(session_run(url, go), 60))
    assert tools[-1] == "askthru_answer" and "signup" in tools
    assert not is_error(asked) and "Which email and plan should ann use?" in asked.content[0].text
    assert pong.content[0].text == "pong"
    assert is_error(bad) and "plan: must be one of" in bad.content[0].text
    assert done.content[0].text == "signed up ann <ann@example.com> on pro with 3 seats"
    assert again.content[0].text == done.content[0].text  # a repeated answer gets the result
    assert "Delete /tmp/x?" in confirm.content[0].text
    assert kept.content[0].text == "kept /tmp/x (decline)"


def test_two_sessions_keep_their_own_questions(proxy):
    url = proxy("--quiet")

    async def go():
        async def one(name):
            async def steps(session):
                asked = await session.call_tool("signup", {"name": name})
                return await session.call_tool("askthru_answer", {
                    "question_id": question_id(asked),
                    "content": {"email": f"{name}@example.com"}})
            return await session_run(url, steps)
        return await asyncio.gather(one("ann"), one("bob"))

    ann, bob = asyncio.run(asyncio.wait_for(go(), 60))
    assert ann.content[0].text == "signed up ann <ann@example.com> on basic with 1 seats"
    assert bob.content[0].text == "signed up bob <bob@example.com> on basic with 1 seats"


@pytest.mark.skipif(Client is None, reason="the 2026-07-28 client is in MCP SDK 2.x")
@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_sdk2_resolver_questions_on_both_protocols(proxy, mode):
    url = proxy("--quiet")

    async def go():
        async with Client(url, mode=mode) as client:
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
def test_client_with_elicitation_answers_itself_unless_always(proxy):
    seen = []

    async def elicit(context, params):
        import mcp_types as types

        seen.append(params.message)
        return types.ElicitResult(action="accept", content={"approve": True})

    async def go(url):
        async with Client(url, mode="legacy", elicitation_callback=elicit) as client:
            tools = [t.name for t in (await client.list_tools()).tools]
            return tools, await client.call_tool("transfer", {"amount": 9})

    tools, result = asyncio.run(asyncio.wait_for(go(proxy("--quiet")), 60))
    assert "askthru_answer" not in tools
    assert result.content[0].text == "moved 9" and seen == ["Approve a transfer of 9 dollars?"]

    tools, result = asyncio.run(asyncio.wait_for(go(proxy("--quiet", "--always")), 60))
    assert "askthru_answer" in tools and len(seen) == 1
    assert "Approve a transfer of 9 dollars?" in result.content[0].text


def test_expired_question_cancels_on_the_server(proxy):
    url = proxy("--quiet", "--expire", "0.5")

    async def go(session):
        asked = await session.call_tool("delete", {"path": "/tmp/y"})
        await asyncio.sleep(1.5)
        late = await session.call_tool("askthru_answer", {"question_id": question_id(asked)})
        return late

    late = asyncio.run(asyncio.wait_for(session_run(url, go), 60))
    assert is_error(late) and "no open question" in late.content[0].text.lower()


def test_unreachable_server_is_a_bad_gateway():
    from askthru.cli import main  # noqa: F401  (the module imports without the extra)

    httpx = pytest.importorskip("httpx")
    from askthru.remote import AskThru

    async def go():
        app = AskThru(f"http://127.0.0.1:{free_port()}/mcp", quiet=True)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://proxy") as client:
            return await client.post("/mcp", json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})

    response = asyncio.run(go())
    assert response.status_code == 502
    assert "upstream unavailable" in response.json()["error"]["message"]
