"""Streamable HTTP: routing headers, auth headers, poll (JSON and SSE answers) and push (SSE)."""

import json

import pytest

from conftest import wait_for
from events_http import make_server, stop_server
import fake_core


@pytest.fixture
def http(env):
    servers = []

    def start(token=None, **overrides):
        cfg = fake_core.config_from_env()
        cfg.update({"events_file": str(env.events_file), "log": str(env.log_file)})
        cfg.update(overrides)
        srv = make_server(cfg, token)
        servers.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}/mcp"
    yield start
    for srv in servers:
        stop_server(srv)


def test_list_over_http(env, http):
    url = http()
    res = env.cli("list", "--url", url, server=False)
    assert res.returncode == 0, res.stderr
    assert "item.created  [poll, push]" in res.stdout
    hdrs = env.requests()[0]["headers"]
    assert hdrs["mcp-protocol-version"] == "2026-07-28"
    assert hdrs["mcp-method"] == "server/discover"


@pytest.mark.parametrize("sse", [False, True])
def test_poll_over_http_sends_routing_headers(env, http, sse):
    url = http(sse_poll=sse)
    args = ("watch", "item.created", "--once", "--arg", "label=red", "--url", url)
    assert env.cli(*args, server=False).returncode == 0
    env.add({"eventId": "h1", "label": "red", "data": {"title": "t"}})
    res = env.cli(*args, "--quiet", server=False)
    assert res.returncode == 0, res.stderr
    assert [json.loads(x)["eventId"] for x in res.stdout.splitlines()] == ["h1"]
    poll = [r for r in env.requests() if r["method"] == "events/poll"][-1]
    assert poll["headers"]["mcp-name"] == "item.created"
    assert poll["headers"]["mcp-param-label"] == "red"
    assert "mcp-name" not in [r for r in env.requests() if r["method"] == "events/list"][0]["headers"]


def test_auth_header(env, http):
    url = http(token="s3cret")
    res = env.cli("list", "--url", url, server=False)
    assert res.returncode == 2
    assert "needs a 2026-07-28 server" in res.stderr or "credentials" in res.stderr
    res = env.cli("list", "--url", url, "--header", "Authorization: Bearer s3cret", server=False)
    assert res.returncode == 0, res.stderr


def test_unreachable(env):
    res = env.cli("watch", "item.created", "--once", "--url", "http://127.0.0.1:9/mcp", server=False)
    assert res.returncode == 2
    assert "did not answer server/discover" in res.stderr


def test_push_over_http(env, http):
    url = http(heartbeat_ms=100)
    proc = env.start("watch", "item.created", "--url", url, server=False)
    try:
        assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
        env.add("sse1", "sse2")
        assert wait_for(lambda: env.state()["cursor"] == "c2")
    finally:
        proc.terminate()
        out, err = proc.communicate(timeout=10)
    assert [json.loads(x)["eventId"] for x in out.splitlines()] == ["sse1", "sse2"]
    stream = [r for r in env.requests() if r["method"] == "events/stream"][0]
    assert stream["headers"]["mcp-name"] == "item.created"
    assert "text/event-stream" in stream["headers"]["accept"]


def test_push_over_http_reconnects_after_server_ends(env, http, tmp_path):
    url = http(heartbeat_ms=100, end_after=1, end_mark=str(tmp_path / "ended"))
    proc = env.start("watch", "item.created", "--url", url, server=False)
    try:
        assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
        env.add("u1")
        assert wait_for(lambda: (tmp_path / "ended").exists())
        env.add("u2")
        assert wait_for(lambda: env.state()["cursor"] == "c2", 15)
    finally:
        proc.terminate()
        out, err = proc.communicate(timeout=10)
    assert [json.loads(x)["eventId"] for x in out.splitlines()] == ["u1", "u2"]
    assert [r["params"]["cursor"] for r in env.requests() if r["method"] == "events/stream"] == [None, "c1"]


def test_silent_stream_counts_as_dead(env, http):
    # The server grants a 100ms heartbeat and then sends nothing: after 3 x 100ms the stream
    # counts as dead and is opened again from the saved cursor.
    url = http(heartbeat_ms=100, silent=True)
    proc = env.start("watch", "item.created", "--url", url, server=False)
    try:
        assert wait_for(lambda: len([r for r in env.requests() if r["method"] == "events/stream"]) >= 2, 15)
    finally:
        proc.terminate()
        out, err = proc.communicate(timeout=10)
    assert "the push stream sent nothing for 0.3s; reconnecting" in err


def test_run_file_over_http(env, http, tmp_path):
    url = http()
    subs = tmp_path / "subs.json"
    subs.write_text(json.dumps([{"event": "item.created", "args": {"label": "red"}, "mode": "push"},
                                {"event": "repo.pushed", "args": {"repo": "a/b"},
                                 "min-interval": "20ms"}]))
    proc = env.start("run", str(subs), "--url", url, server=False)
    try:
        assert wait_for(lambda: env.state_dir.exists() and len(list(env.state_dir.glob("*.json"))) == 2)
        env.add({"eventId": "h9", "label": "red", "data": {}})
        assert wait_for(lambda: all(json.loads(p.read_text())["seen"] == ["h9"]
                                    for p in env.state_dir.glob("*.json")))
    finally:
        proc.terminate()
        out, err = proc.communicate(timeout=15)
    assert proc.returncode == 0, err
    assert sorted(json.loads(x)["eventId"] for x in out.splitlines()) == ["h9", "h9"]
    streams = [r for r in env.requests() if r["method"] == "events/stream"]
    assert streams and streams[0]["headers"]["mcp-param-label"] == "red"
