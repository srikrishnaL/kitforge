import json
import subprocess
import sys

from ondemand.cache import Cache, key


def cli(*args, env=None):
    return subprocess.run([sys.executable, "-m", "ondemand", *args], capture_output=True,
                          text=True, env=env)


def test_run_needs_a_command():
    res = cli("run")
    assert res.returncode == 2 and "needs the server command after --" in res.stderr


def test_bad_idle_value():
    res = cli("run", "--idle", "soon", "--", "x")
    assert res.returncode == 2 and "not a number of seconds" in res.stderr


def test_status_and_forget(tmp_path):
    folder = tmp_path / "c"
    res = cli("status", "--cache-dir", str(folder))
    assert "nothing cached yet" in res.stdout
    c = Cache.for_server(["npx", "-y", "@acme/server"], folder, "acme")
    c.put(key("initialize", "2025-06-18"), {"serverInfo": {"name": "acme", "version": "1"}})
    c.put(key("tools/list", "2025-06-18"), {"tools": [{"name": "a"}, {"name": "b"}]})
    c.save()
    res = cli("status", "--cache-dir", str(folder))
    assert "- acme: acme 1, 2 tools, protocol 2025-06-18, saved" in res.stdout
    assert "npx -y @acme/server" in res.stdout
    data = json.loads(cli("status", "--cache-dir", str(folder), "--json").stdout)
    assert data["servers"][0]["tools"] == 2
    res = cli("forget", "--cache-dir", str(folder), "--name", "acme")
    assert "deleted 1 cache file in" in res.stdout
    assert not c.path.exists()


def test_forget_by_command_and_all(tmp_path):
    folder = tmp_path / "c"
    for cmd in (["a"], ["b"]):
        c = Cache.for_server(cmd, folder)
        c.put("k", {})
        c.save()
    res = subprocess.run([sys.executable, "-m", "ondemand", "forget", "--cache-dir",
                          str(folder), "--", "a"], capture_output=True, text=True,
                         cwd=str(tmp_path))
    # the cache name includes the folder, so forget from another folder finds nothing
    assert "deleted 0 cache files" in res.stdout
    assert "deleted 2 cache files" in cli("forget", "--cache-dir", str(folder), "--all").stdout


def test_key_env_with_status_and_forget(tmp_path, monkeypatch):
    import os
    folder = tmp_path / "c"
    monkeypatch.setenv("ACME_TOKEN", "secret-1")
    c = Cache.for_server(["a"], folder, key_env=["ACME_TOKEN"])
    c.put("k", {})
    c.save()
    assert "secret" not in c.path.read_text()
    assert "keyed by ACME_TOKEN" in cli("status", "--cache-dir", str(folder)).stdout
    args = [sys.executable, "-m", "ondemand", "forget", "--cache-dir", str(folder),
            "--key-env", "ACME_TOKEN", "--", "a"]
    other = dict(os.environ, ACME_TOKEN="secret-2")
    res = subprocess.run(args, capture_output=True, text=True, env=other)
    assert "deleted 0 cache files" in res.stdout  # another token, another cache
    res = subprocess.run(args, capture_output=True, text=True, env=dict(os.environ))
    assert "deleted 1 cache file in" in res.stdout and not c.path.exists()


def test_key_env_and_name_together_is_an_error():
    res = cli("run", "--name", "x", "--key-env", "T", "--", "srv")
    assert res.returncode == 2 and "can't be used with --name" in res.stderr


def test_forget_needs_a_target():
    res = cli("forget")
    assert res.returncode == 2
