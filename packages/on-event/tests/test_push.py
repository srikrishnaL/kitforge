"""Push delivery (events/stream) over stdio: events, heartbeats, termination, reconnects."""

import json

from conftest import wait_for


def ids(text):
    return [json.loads(line)["eventId"] for line in text.splitlines() if line.startswith("{")]


def stop(proc):
    proc.terminate()
    return proc.communicate(timeout=10)


def test_events_arrive_as_they_happen(env):
    proc = env.start("watch", "item.created")
    try:
        assert wait_for(lambda: any(r["method"] == "events/stream" for r in env.requests()))
        assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
        env.add("p1", "p2")
        assert wait_for(lambda: env.state().get("cursor") == "c2")
    finally:
        out, err = stop(proc)
    assert ids(out) == ["p1", "p2"]
    assert "subscribed to item.created (push)" in err
    assert env.state()["seen"] == ["p1", "p2"]
    stream = [r for r in env.requests() if r["method"] == "events/stream"][0]
    assert stream["params"]["cursor"] is None
    # Stopping cancels the stream on stdio.
    assert wait_for(lambda: any(r["method"] == "notifications/cancelled" for r in env.requests()), 5)


def test_heartbeat_moves_the_cursor(env):
    proc = env.start("watch", "item.created", "--arg", "label=mine", "--heartbeat", "50ms")
    try:
        assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
        # An event that does not match is not delivered, but the heartbeat moves past it.
        env.add({"eventId": "x", "label": "other", "data": {}})
        assert wait_for(lambda: env.state()["cursor"] == "c1")
    finally:
        out, _ = stop(proc)
    assert out == ""
    stream = [r for r in env.requests() if r["method"] == "events/stream"][0]
    assert stream["params"]["heartbeatMs"] == 50


def test_resume_from_saved_cursor_without_duplicates(env):
    proc = env.start("watch", "item.created")
    try:
        assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
        env.add("r1")
        assert wait_for(lambda: env.state()["cursor"] == "c1")
    finally:
        stop(proc)
    env.add("r2")  # happens while nobody is watching
    proc = env.start("watch", "item.created")
    try:
        assert wait_for(lambda: env.state()["cursor"] == "c2")
    finally:
        out, err = stop(proc)
    assert ids(out) == ["r2"]
    streams = [r for r in env.requests() if r["method"] == "events/stream"]
    assert streams[-1]["params"]["cursor"] == "c1"


def test_server_crash_reconnects(env, tmp_path):
    extra = {"FAKE_EXIT_AFTER": "1", "FAKE_EXIT_MARK": str(tmp_path / "crashed")}
    proc = env.start("watch", "item.created", extra_env=extra)
    try:
        assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
        env.add("c1")
        assert wait_for(lambda: (tmp_path / "crashed").exists())
        env.add("c2")
        assert wait_for(lambda: env.state()["cursor"] == "c2", 15)
    finally:
        out, err = stop(proc)
    assert ids(out) == ["c1", "c2"]
    assert "reconnecting" in err
    assert [r["params"]["cursor"] for r in env.requests() if r["method"] == "events/stream"] == [None, "c1"]


def test_stream_end_reconnects(env, tmp_path):
    extra = {"FAKE_END_AFTER": "1", "FAKE_END_MARK": str(tmp_path / "ended")}
    proc = env.start("watch", "item.created", extra_env=extra)
    try:
        assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
        env.add("s1")
        assert wait_for(lambda: (tmp_path / "ended").exists())
        env.add("s2")
        assert wait_for(lambda: env.state()["cursor"] == "c2", 15)
    finally:
        out, err = stop(proc)
    assert ids(out) == ["s1", "s2"]


def test_terminated_exits_3(env):
    proc = env.start("watch", "item.created", extra_env={"FAKE_TERMINATE_AFTER": "1"})
    assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
    env.add("t1")
    out, err = proc.communicate(timeout=15)
    assert proc.returncode == 3
    assert ids(out) == ["t1"]
    assert "the server ended the subscription: Forbidden" in err


def test_refused_stream_exits_3(env):
    res = env.cli("watch", "item.created", "--mode", "push", extra_env={"FAKE_FORBID": "1"})
    assert res.returncode == 3
    assert "Forbidden" in res.stderr


def test_stream_error_is_logged_and_stream_stays(env):
    proc = env.start("watch", "item.created", extra_env={"FAKE_STREAM_ERROR": "1"})
    try:
        assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
        env.add("after-error")
        assert wait_for(lambda: env.state()["cursor"] == "c1")
    finally:
        out, err = stop(proc)
    assert "server reported an error on the stream: UpstreamError" in err
    assert ids(out) == ["after-error"]


def test_push_on_error_stop(env):
    proc = env.start("watch", "item.created", "--on-error", "stop", "--exec", "exit 1")
    assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
    env.add("boom")
    out, err = proc.communicate(timeout=15)
    assert proc.returncode == 1
    assert env.state()["cursor"] == "c0"
