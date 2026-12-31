"""Long resource text comes back in pages (read_resource offset, --max-chars)."""

import pytest

from resource_tools.bridge import ResourceTools
from resource_tools.render import page_text, render_read
from test_proxy import call, init, text

INTRO = "# Intro\nInstall with pip."  # 25 characters, served as docs://guide/intro


def read(body, offset=0, max_chars=10):
    return page_text(render_read("docs://a", {"contents": body}), "docs://a", offset,
                     max_chars, "read_resource")


def test_short_text_is_unchanged():
    body = [{"uri": "docs://a", "text": "short"}]
    assert read(body, max_chars=10) == render_read("docs://a", {"contents": body})
    assert read(body, max_chars=None) == render_read("docs://a", {"contents": body})


def test_pages_walk_the_whole_text():
    full = "".join(chr(ord("a") + i % 26) for i in range(25))
    body = [{"uri": "docs://a", "text": full}]
    got, offset = "", 0
    for _ in range(5):
        block = read(body, offset)["content"][0]["text"]
        part, _, note = block.rpartition("\n\n")
        got += part
        if "the end" in note:
            break
        assert note.endswith(f'with uri "docs://a" and offset {offset + 10}.]')
        offset += 10
    assert got == full
    assert note == "[characters 20-25 of 25: the end.]"


def test_offset_past_the_end_is_an_error():
    body = [{"uri": "docs://a", "text": "x" * 30}]
    res = read(body, offset=30)
    assert res["isError"] is True
    assert "offset 30 is past the end of docs://a (30 characters)" in res["content"][0]["text"]
    assert read([{"uri": "docs://a", "text": ""}], offset=3)["isError"] is True


def test_offset_without_a_limit_still_skips_ahead():
    res = read([{"uri": "docs://a", "text": "0123456789abc"}], offset=10, max_chars=None)
    assert res["content"][0]["text"] == "abc\n\n[characters 10-13 of 13: the end.]"


def test_images_come_with_the_first_page_only():
    body = [{"uri": "docs://a", "text": "x" * 30},
            {"uri": "docs://b", "blob": "iVBORw0KGgo=", "mimeType": "image/png"}]
    first = read(body)["content"]
    assert [b["type"] for b in first] == ["text", "image"]
    assert [b["type"] for b in read(body, offset=10)["content"]] == ["text"]


def test_bad_max_chars():
    with pytest.raises(ValueError):
        ResourceTools(lambda m: None, max_chars=-1)
    assert ResourceTools(lambda m: None, max_chars=0).max_chars is None


def test_read_resource_schema_has_offset(proxy):
    p = proxy()
    init(p)
    tools = {t["name"]: t for t in p.request(1, "tools/list")["result"]["tools"]}
    props = tools["read_resource"]["inputSchema"]["properties"]
    assert props["offset"]["type"] == "integer" and props["offset"]["minimum"] == 0
    assert tools["read_resource"]["inputSchema"]["required"] == ["uri"]


def test_proxy_pages_with_max_chars(proxy):
    p = proxy(["--max-chars", "10"])
    init(p)
    first = text(call(p, 1, "read_resource", {"uri": "docs://guide/intro"}))
    assert first == ("# Intro\nIn\n\n[characters 0-10 of 25. For the rest call read_resource "
                     'with uri "docs://guide/intro" and offset 10.]')
    second = text(call(p, 2, "read_resource", {"uri": "docs://guide/intro", "offset": 10}))
    assert second.startswith("stall with\n\n[characters 10-20 of 25.")
    last = text(call(p, 3, "read_resource", {"uri": "docs://guide/intro", "offset": "20"}))
    assert last == " pip.\n\n[characters 20-25 of 25: the end.]"
    bad = call(p, 4, "read_resource", {"uri": "docs://guide/intro", "offset": -1})
    assert bad["result"]["isError"] is True and "offset must be" in text(bad)
    p.close()


def test_default_limit_leaves_normal_resources_alone(proxy):
    p = proxy()
    init(p)
    assert text(call(p, 1, "read_resource", {"uri": "docs://guide/intro"})) == INTRO
    p.close()


def test_prefix_is_used_in_the_next_page_hint(proxy):
    p = proxy(["--max-chars", "10", "--prefix", "docs_"])
    init(p)
    assert "call docs_read_resource with" in text(
        call(p, 1, "docs_read_resource", {"uri": "docs://guide/intro"}))
    p.close()


def test_max_chars_option_is_checked():
    import subprocess
    import sys
    res = subprocess.run([sys.executable, "-m", "resource_tools", "proxy", "--max-chars", "-5",
                          "--", "true"], capture_output=True, text=True)
    assert res.returncode == 2 and "must be 0 or more" in res.stderr
