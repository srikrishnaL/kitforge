"""Poll delivery over stdio: cursor, de-duplication, backlog, failures, gaps."""

import json
import sys

from conftest import STDIO

RECORD = (f'{sys.executable} -c "import os,sys; '
          "open(os.environ['OUT'],'a').write('\\t'.join([os.environ['MCP_EVENT_ID'],"
          "os.environ['MCP_EVENT_NAME'],os.environ['MCP_EVENT_DATA'],"
          "sys.stdin.read().strip()])+'\\n')\"")


def lines(path):
    return path.read_text().splitlines() if path.exists() else []


def test_first_run_starts_from_now(env):
    env.add("old1", "old2")
    res = env.cli("watch", "item.created", "--once")
    assert res.returncode == 0, res.stderr
    assert res.stdout == ""
    assert "starting from now" in res.stderr
    assert env.state()["cursor"] == "c2"
    first_poll = [r for r in env.requests() if r["method"] == "events/poll"][0]
    assert first_poll["params"]["cursor"] is None
    ext = first_poll["params"]["_meta"]["io.modelcontextprotocol/clientCapabilities"]["extensions"]
    assert "io.modelcontextprotocol/events" in ext


def test_new_events_run_the_command_once_each(env, tmp_path):
    out = tmp_path / "out.txt"
    env.cli("watch", "item.created", "--once")
    env.add("e1", "e2", "e3")  # page size 2: needs a second poll (hasMore)
    res = env.cli("watch", "item.created", "--once", "--exec", RECORD, extra_env={"OUT": str(out)})
    assert res.returncode == 0, res.stderr
    got = lines(out)
    assert [g.split("\t")[0] for g in got] == ["e1", "e2", "e3"]
    stdin = json.loads(got[0].split("\t")[3])
    assert stdin["eventId"] == "e1" and stdin["data"] == {"title": "e1"}
    assert got[0].split("\t")[1] == "item.created"
    assert json.loads(got[0].split("\t")[2]) == {"title": "e1"}
    assert "handled 3 new event(s)" in res.stderr
    # Nothing new: nothing runs.
    res = env.cli("watch", "item.created", "--once", "--exec", RECORD, extra_env={"OUT": str(out)})
    assert len(lines(out)) == 3
    assert env.state()["seen"] == ["e1", "e2", "e3"]


def test_without_exec_events_are_json_lines(env):
    env.cli("watch", "item.created", "--once")
    env.add("a", "b")
    res = env.cli("watch", "item.created", "--once", "--quiet")
    assert res.stderr == ""
    rows = [json.loads(line) for line in res.stdout.splitlines()]
    assert [r["eventId"] for r in rows] == ["a", "b"]


def test_payload_never_reaches_the_shell(env, tmp_path):
    marker = tmp_path / "pwned"
    env.cli("watch", "item.created", "--once")
    env.add({"eventId": "x", "data": {"title": f"$(touch {marker}) `touch {marker}`"}})
    res = env.cli("watch", "item.created", "--once", "--exec", "echo \"$MCP_EVENT_DATA\"")
    assert res.returncode == 0
    assert "touch" in res.stdout
    assert not marker.exists()


def test_duplicate_event_ids_are_skipped(env, tmp_path):
    out = tmp_path / "out.txt"
    env.cli("watch", "item.created", "--once")
    env.add("d1", "d1", "d2")
    res = env.cli("watch", "item.created", "--once", "--exec", RECORD, extra_env={"OUT": str(out)})
    assert [g.split("\t")[0] for g in lines(out)] == ["d1", "d2"]
    assert "skipped event d1: already handled" in res.stderr


def test_on_error_stop_keeps_the_cursor(env, tmp_path):
    out = tmp_path / "out.txt"
    env.cli("watch", "item.created", "--once")
    env.add("ok1", "bad", "ok2")
    fail_on_bad = (f'{sys.executable} -c "import os,sys; '
                   "open(os.environ['OUT'],'a').write(os.environ['MCP_EVENT_ID']+'\\n'); "
                   "sys.exit(1 if os.environ['MCP_EVENT_ID']==os.environ.get('BAD') else 0)\"")
    res = env.cli("watch", "item.created", "--once", "--on-error", "stop", "--exec", fail_on_bad,
                  extra_env={"OUT": str(out), "BAD": "bad"})
    assert res.returncode == 1
    assert "exited with 1" in res.stderr and "stopping" in res.stderr
    assert env.state()["cursor"] == "c0"  # not moved past the failed event
    assert env.state()["seen"] == ["ok1"]
    # Next run (fixed): ok1 is not run again, bad and ok2 are.
    res = env.cli("watch", "item.created", "--once", "--on-error", "stop", "--exec", fail_on_bad,
                  extra_env={"OUT": str(out), "BAD": "none"})
    assert res.returncode == 0, res.stderr
    assert lines(out) == ["ok1", "bad", "bad", "ok2"]
    assert env.state()["cursor"] == "c3"


def test_on_error_continue_moves_on(env):
    env.cli("watch", "item.created", "--once")
    env.add("f1", "f2")
    res = env.cli("watch", "item.created", "--once", "--exec", "exit 3")
    assert res.returncode == 0
    assert res.stderr.count("exited with 3") == 2
    assert env.state()["cursor"] == "c2"


def test_command_timeout(env):
    env.cli("watch", "item.created", "--once")
    env.add("slow")
    res = env.cli("watch", "item.created", "--once", "--timeout", "200ms", "--exec",
                  f'{sys.executable} -c "import time; time.sleep(5)"')
    assert "ran over 0.2s and was stopped" in res.stderr


def test_arguments_filter_and_are_sent(env, tmp_path):
    env.cli("watch", "item.created", "--once", "--arg", "label=red")
    env.add({"eventId": "r", "label": "red", "data": {}}, {"eventId": "b", "label": "blue", "data": {}})
    res = env.cli("watch", "item.created", "--once", "--arg", "label=red", "--quiet")
    assert [json.loads(x)["eventId"] for x in res.stdout.splitlines()] == ["r"]
    polls = [r for r in env.requests() if r["method"] == "events/poll"]
    assert polls[-1]["params"]["arguments"] == {"label": "red"}


def test_each_subscription_has_its_own_state(env):
    env.cli("watch", "item.created", "--once", "--arg", "label=red")
    env.cli("watch", "item.created", "--once", "--arg", "label=blue")
    assert len(list(env.state_dir.glob("*.json"))) == 2


def test_state_file_option_and_reset(env, tmp_path):
    path = tmp_path / "mine.json"
    env.cli("watch", "item.created", "--once", "--state", str(path))
    env.add("z1")
    env.cli("watch", "item.created", "--once", "--state", str(path))
    assert json.loads(path.read_text())["seen"] == ["z1"]
    res = env.cli("watch", "item.created", "--once", "--state", str(path), "--reset")
    assert json.loads(path.read_text())["seen"] == []
    assert "starting from now" in res.stderr


def test_max_age_and_max_events_are_sent(env):
    env.cli("watch", "item.created", "--once")
    env.add("m1")
    env.cli("watch", "item.created", "--once", "--max-age", "5m", "--max-events", "1")
    poll = [r for r in env.requests() if r["method"] == "events/poll"][-1]
    assert poll["params"]["maxAgeMs"] == 300000
    assert poll["params"]["maxEvents"] == 1


def test_gap_runs_on_gap(env, tmp_path, monkeypatch):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"cursor": "c99", "seen": []}))  # past the end: server resets
    marker = tmp_path / "gap.txt"
    res = env.cli("watch", "item.created", "--once", "--state", str(path), "--on-gap",
                  f'{sys.executable} -c "import os; open(r\'{marker}\',\'w\').write('
                  "os.environ['MCP_EVENT_NAME']+' '+os.environ['MCP_EVENT_GAP']+' '+"
                  "os.environ['MCP_EVENT_CURSOR'])\"")
    assert res.returncode == 0, res.stderr
    assert "skipped events for item.created (truncated: true)" in res.stderr
    assert marker.read_text() == "item.created 1 c0"


def test_forbidden_exits_3(env):
    res = env.cli("watch", "item.created", "--once", extra_env={"FAKE_FORBID": "1"})
    assert res.returncode == 3
    assert "Forbidden" in res.stderr


def test_forbidden_while_watching_exits_3(env):
    res = env.cli("watch", "item.created", "--mode", "poll", extra_env={"FAKE_FORBID": "1"})
    assert res.returncode == 3
    assert "refused the subscription" in res.stderr


def test_continuous_poll_picks_up_events(env, tmp_path):
    from conftest import wait_for
    out = tmp_path / "out.txt"
    proc = env.start("watch", "item.created", "--mode", "poll", "--min-interval", "20ms",
                     "--exec", RECORD, extra_env={"OUT": str(out)})
    try:
        assert wait_for(lambda: env.state_dir.exists() and any(env.state_dir.glob("*.json")))
        env.add("live1")
        assert wait_for(lambda: len(lines(out)) == 1)
        env.add("live2")
        assert wait_for(lambda: len(lines(out)) == 2)
    finally:
        proc.terminate()
        proc.communicate(timeout=10)
    assert [g.split("\t")[0] for g in lines(out)] == ["live1", "live2"]
