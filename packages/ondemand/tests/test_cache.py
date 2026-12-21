import json
import os
import sys

import pytest

from ondemand.cache import Cache, cache_name, default_dir, key, split_key, with_list_changed


def test_keys_round_trip():
    assert key("tools/list", "2025-06-18") == "tools/list 2025-06-18"
    assert key("tools/list", "2025-06-18", "abc def") == "tools/list 2025-06-18 abc def"
    assert split_key("tools/list 2025-06-18 abc def") == ("tools/list", "2025-06-18", "abc def")
    assert split_key(key("initialize", None)) == ("initialize", "-", None)


def test_cache_name_depends_on_command_and_folder(tmp_path):
    a = cache_name(["npx", "-y", "@acme/server"], "/w")
    assert a.startswith("npx-")
    assert a == cache_name(["npx", "-y", "@acme/server"], "/w")
    assert a != cache_name(["npx", "-y", "@acme/server"], "/other")
    assert a != cache_name(["npx", "-y", "@acme/other"], "/w")
    assert cache_name([r"C:\Program Files\node.exe"], "/w").startswith("node.exe-")


def test_key_env_changes_the_name_only_when_given():
    cmd = ["npx", "-y", "@acme/server"]
    plain = cache_name(cmd, "/w")
    assert cache_name(cmd, "/w", [], {"TOKEN": "a"}) == plain  # same name as 0.1.0
    a = cache_name(cmd, "/w", ["TOKEN"], {"TOKEN": "a"})
    assert a != plain and a.startswith("npx-")
    assert a == cache_name(cmd, "/w", ["TOKEN", "TOKEN"], {"TOKEN": "a", "OTHER": "x"})
    assert a != cache_name(cmd, "/w", ["TOKEN"], {"TOKEN": "b"})
    unset = cache_name(cmd, "/w", ["TOKEN"], {})
    assert unset != cache_name(cmd, "/w", ["TOKEN"], {"TOKEN": ""}) != plain
    assert cache_name(cmd, "/w", ["A", "B"], {"A": "1", "B": "2"}) == cache_name(
        cmd, "/w", ["B", "A"], {"A": "1", "B": "2"})


def test_put_reports_changes_but_ignores_meta(tmp_path):
    c = Cache(tmp_path / "s.json")
    assert c.put("tools/list v", {"tools": [1]})
    assert not c.put("tools/list v", {"tools": [1], "_meta": {"x": 1}})
    assert c.put("tools/list v", {"tools": [2]})


def test_save_and_load(tmp_path):
    c = Cache(tmp_path / "sub" / "s.json", ["srv"])
    c.put(key("tools/list", "v1"), {"tools": [{"name": "a"}]})
    c.put(key("tools/list", "v1", "p2"), {"tools": [{"name": "b"}]})
    c.put(key("initialize", "v1"), {"serverInfo": {"name": "acme", "version": "2"}})
    c.save()
    if sys.platform != "win32":
        assert oct(os.stat(c.path).st_mode & 0o777) == "0o600"
    again = Cache(c.path)
    assert again.get(key("tools/list", "v1", "p2")) == {"tools": [{"name": "b"}]}
    assert [m for _, m, _ in again.lists("v1")] == ["tools/list", "tools/list"]
    assert list(again.lists("v2")) == []
    summary = again.summary()
    assert summary["server"] == "acme 2" and summary["tools"] == 2
    assert summary["versions"] == ["v1"] and summary["command"] == ["srv"]


def test_get_returns_a_copy(tmp_path):
    c = Cache(tmp_path / "s.json")
    c.put("k", {"tools": []})
    c.get("k")["tools"].append(1)
    assert c.get("k") == {"tools": []}


def test_drop_keeps_named_pages(tmp_path):
    c = Cache(tmp_path / "s.json")
    for cursor in (None, "2", "4"):
        c.put(key("tools/list", "v", cursor), {})
    c.put(key("tools/list", "w"), {})
    c.drop("tools/list", "v", keep=(key("tools/list", "v"),))
    assert sorted(c.entries) == ["tools/list v", "tools/list w"]


@pytest.mark.parametrize("text", ["not json", json.dumps({"format": 99, "entries": {"a": 1}}),
                                  json.dumps([1, 2])])
def test_bad_files_are_ignored(tmp_path, text):
    p = tmp_path / "s.json"
    p.write_text(text)
    assert Cache(p).entries == {}


def test_with_list_changed_only_touches_declared_capabilities():
    result = {"capabilities": {"tools": {}, "logging": {}, "resources": {"subscribe": True}}}
    out = with_list_changed(result)
    assert out["capabilities"] == {"tools": {"listChanged": True}, "logging": {},
                                   "resources": {"subscribe": True, "listChanged": True}}
    assert result["capabilities"]["tools"] == {}  # not changed in place


def test_default_dir_honours_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MCP_ONDEMAND_CACHE", str(tmp_path))
    assert default_dir() == tmp_path
    monkeypatch.delenv("MCP_ONDEMAND_CACHE")
    assert "mcp-ondemand" in str(default_dir())
