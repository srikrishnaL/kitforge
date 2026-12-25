"""Command line: list, usage errors, unsupported servers."""

import json

from on_event.cli import duration, main


def test_list_text(env):
    res = env.cli("list")
    assert res.returncode == 0, res.stderr
    assert "item.created  [poll, push]" in res.stdout
    assert "arguments: label (string), level (low|high)" in res.stdout
    assert "repo (string, required)" in res.stdout
    assert "webhook.only  [webhook]" in res.stdout  # second page of events/list


def test_list_json(env):
    res = env.cli("list", "--json")
    names = [e["name"] for e in json.loads(res.stdout)]
    assert names == ["item.created", "repo.pushed", "webhook.only"]


def test_no_server(env):
    res = env.cli("list", server=False)
    assert res.returncode != 0
    assert "no server" in res.stderr


def test_server_without_events(env):
    res = env.cli("list", extra_env={"FAKE_NO_EVENTS": "1"})
    assert res.returncode == 2
    assert "does not offer MCP Events" in res.stderr
    res = env.cli("watch", "item.created", extra_env={"FAKE_NO_EVENTS": "1"})
    assert res.returncode == 2


def test_legacy_server(env):
    res = env.cli("list", extra_env={"FAKE_LEGACY": "1"})
    assert res.returncode == 2
    assert "needs a 2026-07-28 server" in res.stderr


def test_server_command_that_does_not_exist(env):
    res = env.cli("list", "--", "no-such-command-xyz", server=False)
    assert res.returncode == 1
    assert "cannot start" in res.stderr


def test_unknown_event_lists_names(env):
    res = env.cli("watch", "nope")
    assert res.returncode == 2
    assert "has no event type 'nope' (it has: item.created, repo.pushed, webhook.only)" in res.stderr


def test_required_argument(env):
    res = env.cli("watch", "repo.pushed", "--once")
    assert res.returncode == 2
    assert "repo.pushed needs --arg for: repo" in res.stderr
    res = env.cli("watch", "repo.pushed", "--once", "--arg", "repo=a/b")
    assert res.returncode == 0, res.stderr


def test_enum_argument(env):
    res = env.cli("watch", "item.created", "--once", "--arg", "level=mid")
    assert res.returncode == 2
    assert 'not one of ["low", "high"]' in res.stderr


def test_args_json(env):
    res = env.cli("watch", "item.created", "--once", "--args-json", '{"level": "low"}')
    assert res.returncode == 0, res.stderr
    res = env.cli("watch", "item.created", "--once", "--args-json", "[1]")
    assert res.returncode == 2


def test_webhook_only(env):
    res = env.cli("watch", "webhook.only")
    assert res.returncode == 2
    assert "supports poll and push" in res.stderr


def test_mode_not_offered(env):
    res = env.cli("watch", "repo.pushed", "--arg", "repo=x", "--mode", "push")
    assert res.returncode == 2
    assert "does not offer push delivery" in res.stderr
    res = env.cli("watch", "item.created", "--once", "--mode", "push")
    assert res.returncode == 2
    res = env.cli("watch", "item.created", "--once", extra_env={"FAKE_DELIVERY": "push"})
    assert res.returncode == 2
    assert "--once needs poll delivery" in res.stderr


def test_url_and_command_together(env):
    res = env.cli("list", "--url", "http://127.0.0.1:9/mcp")
    assert res.returncode != 0
    assert "not both" in res.stderr


def test_duration():
    assert duration("500ms") == 0.5
    assert duration("30") == 30
    assert duration("5m") == 300
    assert duration("2h") == 7200
    assert duration("1d") == 86400


def test_version(capsys):
    try:
        main(["--version"])
    except SystemExit as exc:
        assert exc.code == 0
    assert "mcp-on-event 0.1.0" in capsys.readouterr().out
