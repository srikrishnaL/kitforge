"""`run FILE`: several subscriptions to one server in one process."""

import json
import sys

import pytest

from conftest import wait_for
from on_event.cli import _Usage, parse_run_file

RECORD = (f'{sys.executable} -c "import os; '
          "open(os.environ['OUT_'+os.environ['TAG']],'a').write(os.environ['MCP_EVENT_ID']+'\\n')\"")


def lines(path):
    return path.read_text().splitlines() if path.exists() else []


def write(env, subs):
    path = env.tmp / "subs.json"
    path.write_text(json.dumps(subs))
    return str(path)


def two_subs(env, tmp_path, **extra):
    out = {"RED": tmp_path / "red.txt", "REPO": tmp_path / "repo.txt"}
    subs = {"subscriptions": [
        dict({"event": "item.created", "args": {"label": "red"}, "exec": f"TAG=RED {RECORD}"},
             **extra.get("red", {})),
        dict({"event": "repo.pushed", "args": {"repo": "a/b"}, "exec": f"TAG=REPO {RECORD}"},
             **extra.get("repo", {})),
    ]}
    env_vars = {"OUT_RED": str(out["RED"]), "OUT_REPO": str(out["REPO"])}
    return write(env, subs), out, env_vars


def test_once_handles_every_subscription(env, tmp_path):
    path, out, extra = two_subs(env, tmp_path)
    res = env.cli("run", path, "--once", extra_env=extra)
    assert res.returncode == 0, res.stderr
    assert res.stderr.count("starting from now") == 2
    assert len(list(env.state_dir.glob("*.json"))) == 2
    env.add({"eventId": "r1", "label": "red", "data": {}}, {"eventId": "b1", "label": "blue", "data": {}})
    res = env.cli("run", path, "--once", extra_env=extra)
    assert res.returncode == 0, res.stderr
    assert lines(out["RED"]) == ["r1"]          # filtered by its label argument
    assert lines(out["REPO"]) == ["r1", "b1"]   # the fake's repo.pushed sees every event
    assert '[item.created {"label": "red"}] handled 1 new event(s)' in res.stderr
    assert '[repo.pushed {"repo": "a/b"}] handled 2 new event(s)' in res.stderr
    # --once shares one connection: one server process, one discovery per run.
    assert sum(r["method"] == "server/discover" for r in env.requests()) == 2


def test_cursors_are_the_same_files_watch_uses(env, tmp_path):
    env.cli("watch", "item.created", "--once", "--arg", "label=red")
    env.add({"eventId": "r9", "label": "red", "data": {}})
    path, out, extra = two_subs(env, tmp_path)
    res = env.cli("run", path, "--once", extra_env=extra)
    assert res.returncode == 0, res.stderr
    assert lines(out["RED"]) == ["r9"]  # picked up where watch left off
    assert res.stderr.count("starting from now") == 1  # only repo.pushed is new
    assert len(list(env.state_dir.glob("*.json"))) == 2


def test_one_failing_subscription_does_not_stop_the_others(env, tmp_path):
    path, out, extra = two_subs(env, tmp_path, red={"exec": "exit 4", "on-error": "stop"})
    env.cli("run", path, "--once", extra_env=extra)
    env.add({"eventId": "r1", "label": "red", "data": {}})
    res = env.cli("run", path, "--once", extra_env=extra)
    assert res.returncode == 1
    assert "this subscription stops" in res.stderr
    assert lines(out["REPO"]) == ["r1"]


def test_reset_forgets_every_cursor(env, tmp_path):
    path, _, extra = two_subs(env, tmp_path)
    env.cli("run", path, "--once", extra_env=extra)
    res = env.cli("run", path, "--once", "--reset", extra_env=extra)
    assert res.stderr.count("starting from now") == 2


def test_running_subscriptions_push_and_poll_together(env, tmp_path):
    path, out, extra = two_subs(env, tmp_path, repo={"min-interval": "20ms"})
    proc = env.start("run", path, extra_env=extra)
    try:
        assert wait_for(lambda: len(list(env.state_dir.glob("*.json"))) == 2)
        assert wait_for(lambda: any(r["method"] == "events/stream" for r in env.requests()))
        env.add({"eventId": "live", "label": "red", "data": {}})
        assert wait_for(lambda: lines(out["RED"]) == ["live"] and lines(out["REPO"]) == ["live"])
    finally:
        proc.terminate()
        _, err = proc.communicate(timeout=15)
    assert proc.returncode == 0, err
    assert "watching 2 subscription(s)" in err
    assert '[item.created {"label": "red"}] subscribed to item.created (push)' in err
    assert "stopped" in err
    # Each running subscription has its own connection (its own stdio server).
    assert sum(r["method"] == "server/discover" for r in env.requests()) >= 2


def test_print_mode_writes_whole_lines(env):
    path = write(env, [{"event": "item.created", "args": {"label": "a"}},
                       {"event": "item.created", "args": {"label": "b"}}])
    env.cli("run", path, "--once")
    env.add({"eventId": "a1", "label": "a", "data": {}}, {"eventId": "b1", "label": "b", "data": {}})
    res = env.cli("run", path, "--once", "--quiet")
    assert res.returncode == 0, res.stderr
    assert res.stderr == ""
    assert sorted(json.loads(x)["eventId"] for x in res.stdout.splitlines()) == ["a1", "b1"]


@pytest.mark.parametrize("subs, message", [
    ([{"event": "nope"}], "has no event type 'nope'"),
    ([{"event": "repo.pushed"}], "repo.pushed needs --arg for: repo"),
    ([{"event": "item.created"}, {"event": "item.created"}], "would share the state file"),
    ([{"event": "item.created", "mode": "push"}], "--once polls"),
])
def test_checked_against_the_server_before_anything_runs(env, subs, message):
    res = env.cli("run", write(env, subs), "--once")
    assert res.returncode == 2
    assert message in res.stderr
    assert not env.state_dir.exists()


def test_same_subscription_twice_with_own_state_files(env, tmp_path):
    subs = [{"event": "item.created", "state": str(tmp_path / "one.json")},
            {"event": "item.created", "state": str(tmp_path / "two.json")}]
    res = env.cli("run", write(env, subs), "--once")
    assert res.returncode == 0, res.stderr
    assert (tmp_path / "one.json").exists() and (tmp_path / "two.json").exists()


def test_file_errors(env, tmp_path):
    res = env.cli("run", str(tmp_path / "missing.json"))
    assert res.returncode == 2 and "cannot read" in res.stderr
    bad = tmp_path / "bad.json"
    bad.write_text("{nope")
    res = env.cli("run", str(bad))
    assert res.returncode == 2 and "is not JSON" in res.stderr
    res = env.cli("run", write(env, [{"event": "item.created", "exec": 3}]))
    assert res.returncode == 2 and '"exec": must be a string' in res.stderr


@pytest.mark.parametrize("data, message", [
    ([], "non-empty list"),
    ({"subs": []}, "unknown top-level key 'subs'"),
    ([1], "must be a JSON object"),
    ([{"args": {}}], 'needs "event"'),
    ([{"event": "e", "--arg": "x"}], "unknown key '--arg'"),
    ([{"event": "e", "args": "x=1"}], '"args" must be a JSON object'),
    ([{"event": "e", "mode": "webhook"}], "must be one of auto, poll, push"),
    ([{"event": "e", "on-error": "retry"}], "must be one of continue, stop"),
    ([{"event": "e", "timeout": "soon"}], "not a duration"),
    ([{"event": "e", "timeout": True}], "not a duration"),
    ([{"event": "e", "max-events": 0}], '"max-events" must be a whole number'),
])
def test_parse_run_file_rejects(data, message):
    with pytest.raises(_Usage) as exc:
        parse_run_file(data)
    assert message in str(exc.value)


def test_parse_run_file_values():
    list_form = parse_run_file([{"event": "e", "args": {"n": 1}, "timeout": "2m", "max-age": 60,
                                 "min-interval": "500ms", "heartbeat": "10s", "max-events": 5,
                                 "mode": "poll", "on-error": "stop", "exec": "x", "on-gap": "y"}])
    spec = list_form[0]
    assert (spec.event, spec.arguments, spec.timeout, spec.max_age) == ("e", {"n": 1}, 120, 60)
    assert (spec.min_interval, spec.heartbeat, spec.max_events) == (0.5, 10, 5)
    assert (spec.mode, spec.on_error, spec.exec_cmd, spec.on_gap) == ("poll", "stop", "x", "y")
    default = parse_run_file({"subscriptions": [{"event": "e"}]})[0]
    assert (default.mode, default.on_error, default.min_interval, default.arguments) == \
        ("auto", "continue", 1.0, {})
