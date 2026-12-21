"""`mcp-ondemand run` around a real stdio server process."""

import json
import os
import signal
import sys
import time

import pytest

from conftest import Client


def warm(env, *flags):
    """A first session: fills the cache, then ends."""
    c = env.client(*flags)
    c.init()
    assert c.tools() == ["echo", "slow", "crash", "ask"]
    assert c.send("prompts/list")["result"]["prompts"] == [{"name": "hello"}]
    assert c.close() == 0
    assert env.wait_for(lambda: env.events().count("exit") == env.starts())


def test_first_session_starts_the_server_and_fills_the_cache(env):
    c = env.client()
    reply = c.init()
    assert env.starts() == 1  # nothing cached yet, so initialize needs the server
    result = reply["result"]
    assert result["serverInfo"] == {"name": "fake", "version": "1.0"}
    assert result["capabilities"]["tools"] == {"listChanged": True}
    assert c.tools() == ["echo", "slow", "crash", "ask"]
    assert c.call("echo", text="hi")["result"]["content"][0]["text"].startswith("echo:hi:")
    assert c.close() == 0
    files = list(env.cache.glob("*.json"))
    assert len(files) == 1
    entries = json.loads(files[0].read_text())["entries"]
    assert set(entries) == {"initialize 2025-06-18", "tools/list 2025-06-18"}
    assert env.wait_for(lambda: env.events()[-1] == "exit")


def test_second_session_lists_tools_without_starting_the_server(env):
    warm(env)
    c = env.client()
    reply = c.init()
    assert reply["result"]["instructions"] == "Use echo."
    assert c.tools() == ["echo", "slow", "crash", "ask"]
    assert c.send("prompts/list")["result"]["prompts"] == [{"name": "hello"}]
    assert c.send("ping")["result"] == {}
    time.sleep(0.3)
    assert env.starts() == 1  # still only the warm-up run

    # the first tool call starts it, replays initialize + initialized, then forwards the call
    out = c.call("echo", text="go")
    assert out["result"]["content"][0]["text"].startswith("echo:go:")
    assert env.starts() == 2
    assert env.events()[-3:] == ["start", "initialize 2025-06-18", "initialized"]
    c.close()


def test_idle_server_is_stopped_and_started_again(env):
    warm(env)
    c = env.client("--idle", "0.5")
    c.init()
    first = c.call("echo", text="a")["result"]["content"][0]["text"]
    assert env.wait_for(lambda: env.events()[-1] == "exit")  # stopped after 0.5 s idle
    second = c.call("echo", text="b")["result"]["content"][0]["text"]
    assert first.split(":")[-1] != second.split(":")[-1]  # a new process
    assert env.starts() == 3
    c.close()


def test_a_slow_call_is_not_cut_off_by_the_idle_timer(env):
    warm(env)
    c = env.client("--idle", "0.3")
    c.init()
    out = c.call("slow", seconds=1.2, text="x")
    assert out["result"]["content"][0]["text"].startswith("slow:x:")
    c.close()


def test_server_requests_reach_the_client_and_back(env):
    warm(env)
    c = env.client("--idle", "0.3")
    c.init()
    rid = c.request("tools/call", {"name": "ask", "arguments": {}})
    ask = c.read()
    assert ask["method"] == "roots/list" and ask["id"] == "srv-1"
    time.sleep(0.8)  # waiting on the client keeps the server up
    c.write({"jsonrpc": "2.0", "id": "srv-1", "result": {"roots": [{"uri": "file:///w"}]}})
    out = c.read()
    assert out["id"] == rid
    assert json.loads(out["result"]["content"][0]["text"]) == {"roots": [{"uri": "file:///w"}]}
    c.close()


def test_a_crash_fails_the_call_and_the_next_one_restarts(env):
    warm(env)
    c = env.client()
    c.init()
    out = c.call("crash")
    assert out["error"]["code"] == -32603
    assert "exited (code 3)" in out["error"]["message"]
    assert c.call("echo", text="again")["result"]["content"][0]["text"].startswith("echo:again")
    c.close()


def test_changed_tools_are_announced_when_the_server_starts(env):
    warm(env)
    env.tools_file.write_text("echo\nnew_tool\n")
    c = env.client()
    c.init()
    assert c.tools() == ["echo", "slow", "crash", "ask"]  # the cached list
    c.call("echo", text="x")  # starts the new build
    assert env.wait_for(lambda: any(n.get("method") == "notifications/tools/list_changed"
                                    for n in c.notes) or not c.inbox.empty(), 5)
    while not c.inbox.empty():
        c.notes.append(c.read())
    methods = [n.get("method") for n in c.notes]
    assert "notifications/tools/list_changed" in methods
    assert "notifications/prompts/list_changed" not in methods  # prompts did not change
    assert c.tools() == ["echo", "new_tool"]
    c.close()
    c2 = env.client()
    c2.init()
    assert c2.tools() == ["echo", "new_tool"]  # the cache was updated
    c2.close()


def test_watch_restarts_the_server_and_announces_new_tools(env, tmp_path):
    warm(env)
    src = tmp_path / "src"
    src.mkdir()
    (src / "server.py").write_text("v1")
    c = env.client("--watch", str(src))
    c.init()
    c.tools()
    c.call("echo", text="x")
    starts = env.starts()
    env.tools_file.write_text("echo\nrebuilt\n")
    time.sleep(0.05)
    (src / "server.py").write_text("v2 changed")
    note = c.read(10)
    assert note == {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
    assert env.starts() == starts + 1
    assert c.tools() == ["echo", "rebuilt"]
    c.close()


@pytest.mark.skipif(not hasattr(signal, "SIGHUP"), reason="no SIGHUP on Windows")
def test_sighup_restarts_the_server(env):
    warm(env)
    c = env.client()
    c.init()
    c.tools()
    c.call("echo", text="x")
    env.tools_file.write_text("echo\n")
    c.proc.send_signal(signal.SIGHUP)
    assert c.read(10)["method"] == "notifications/tools/list_changed"
    c.close()


def test_another_protocol_version_is_not_answered_from_the_cache(env):
    warm(env)
    c = env.client()
    reply = c.init(version="2025-11-25")
    assert reply["result"]["protocolVersion"] == "2025-11-25"
    assert env.starts() == 2
    c.close()


def test_subscriptions_keep_the_server_running(env):
    warm(env)
    c = env.client("--idle", "0.3")
    c.init()
    assert c.send("resources/subscribe", {"uri": "file:///a"})["result"] == {}
    time.sleep(1.0)
    assert env.events()[-1] != "exit"
    c.send("resources/unsubscribe", {"uri": "file:///a"})
    assert env.wait_for(lambda: env.events()[-1] == "exit")
    c.close()


def test_log_level_is_replayed_when_the_server_starts(env):
    warm(env)
    c = env.client()
    c.init()
    assert c.send("logging/setLevel", {"level": "debug"})["result"] == {}
    assert env.starts() == 1
    c.call("echo")
    assert env.wait_for(lambda: "level" in env.events())
    c.close()


def test_stateless_client_is_served_from_the_cache(env):
    meta = {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}
    c = env.client()
    assert c.send("server/discover", meta)["result"]["serverInfo"]["name"] == "fake"
    assert c.tools(meta) == ["echo", "slow", "crash", "ask"]
    c.close()
    starts = env.starts()
    assert starts == 1

    c = env.client()
    discover = c.send("server/discover", meta)["result"]
    assert discover["capabilities"]["tools"] == {"listChanged": True}
    assert c.tools(meta) == ["echo", "slow", "crash", "ask"]
    assert env.starts() == starts  # nothing started
    out = c.send("tools/call", {"name": "echo", "arguments": {"text": "s"}, **meta})
    assert out["result"]["resultType"] == "complete"
    assert "initialize" not in " ".join(env.events())  # no initialize is replayed
    c.close()


def test_paged_lists_are_cached_page_by_page(env):
    env.env["FAKE_PAGE"] = "2"
    c = env.client()
    c.init()
    first = c.send("tools/list")["result"]
    second = c.send("tools/list", {"cursor": first["nextCursor"]})["result"]
    c.close()
    c = env.client()
    c.init()
    assert c.send("tools/list")["result"] == first
    assert c.send("tools/list", {"cursor": "2"})["result"] == second
    assert env.starts() == 1
    c.close()


def test_server_that_cannot_start_gets_an_error(env, tmp_path):
    c = env.client(server=[str(tmp_path / "missing-server")])
    reply = c.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "t", "version": "0"}})
    assert "can't start" in reply["error"]["message"]
    c.close()


def test_server_that_never_answers_initialize_times_out(env):
    c = env.client("--start-timeout", "0.5",
                   server=[sys.executable, "-c", "import time; time.sleep(30)"])
    reply = c.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "t", "version": "0"}})
    assert "did not answer initialize within 0.5 seconds" in reply["error"]["message"]
    c.close()


def test_client_eof_stops_the_server(env):
    warm(env)
    c = env.client()
    c.init()
    c.call("echo")
    assert c.close() == 0
    assert env.wait_for(lambda: env.events()[-1] == "exit")


def test_cancel_of_a_queued_request_drops_it(env):
    # A cancel for a request that never reached the server must not reach it either.
    warm(env)
    c = env.client()
    c.init()
    rid = c.request("tools/call", {"name": "echo", "arguments": {}})
    c.write({"jsonrpc": "2.0", "method": "notifications/cancelled",
             "params": {"requestId": rid}})
    assert c.send("ping")["id"] == rid + 1
    c.close()


def test_key_env_keeps_one_cache_per_setting(env, tmp_path):
    other = tmp_path / "other-tools.txt"
    other.write_text("search\n")
    warm(env, "--key-env", "FAKE_TOOLS")
    second = dict(env.env, FAKE_TOOLS=str(other))
    c = Client(second, "--key-env", "FAKE_TOOLS")
    env.clients.append(c)
    c.init()
    assert env.starts() == 2  # a new setting: not answered from the first cache
    assert c.tools() == ["search"]
    c.close()
    assert len(list(env.cache.glob("*.json"))) == 2
    assert env.wait_for(lambda: env.events().count("exit") == env.starts())

    # each setting is now served from its own cache, without starting the server
    for e, tools in ((env.env, ["echo", "slow", "crash", "ask"]), (second, ["search"])):
        c = Client(e, "--key-env", "FAKE_TOOLS")
        env.clients.append(c)
        c.init()
        assert c.tools() == tools
        c.close()
    assert env.starts() == 2
    for f in env.cache.glob("*.json"):
        data = json.loads(f.read_text())
        assert data["key_env"] == ["FAKE_TOOLS"]
        assert str(other) not in f.read_text() and str(env.tools_file) not in f.read_text()
