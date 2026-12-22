"""mcp-resource-tools proxy end to end, in front of a raw subprocess server."""

import json
import queue
import time

import pytest

STATELESS = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}


def init(p):
    reply = p.request(0, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "t", "version": "1"}})
    p.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return reply


def call(p, rid, name, arguments=None, meta=None):
    params = {"name": name, "arguments": arguments or {}}
    if meta:
        params["_meta"] = meta
    return p.request(rid, "tools/call", params)


def text(reply):
    return "\n".join(b["text"] for b in reply["result"]["content"] if b["type"] == "text")


def names(reply):
    return [t["name"] for t in reply["result"]["tools"]]


def test_tools_are_added_after_the_servers_own(proxy):
    p = proxy()
    init(p)
    assert names(p.request(1, "tools/list")) == [
        "search", "list_resources", "read_resource", "list_prompts", "get_prompt"]
    assert text(call(p, 2, "search")) == "server:search"  # the server's own tools still work
    assert "adding list_resources, read_resource, list_prompts, get_prompt" in p.close()


def test_list_resources_with_templates(proxy):
    p = proxy()
    init(p)
    out = text(call(p, 1, "list_resources"))
    assert out.splitlines()[0] == "3 resources:"
    assert ('- docs://guide/intro  "Introduction" (text/markdown, 42 bytes): Getting started.'
            in out)
    assert "- docs://guide/{topic}  \"guide\": A guide page by topic." in out


def test_list_resources_pages(proxy):
    p = proxy(env={"PAGE": "2"})
    init(p)
    first = text(call(p, 1, "list_resources"))
    assert first.startswith("2 resources:") and 'call again with cursor "2"' in first
    assert "docs://guide/{topic}" in first
    second = text(call(p, 2, "list_resources", {"cursor": "2"}))
    assert second.startswith("1 resource:") and "docs://data.bin" in second
    assert "cursor" not in second and "{topic}" not in second


def test_server_without_templates(proxy):
    p = proxy(env={"NO_TEMPLATES": "1"})
    init(p)
    reply = call(p, 1, "list_resources")
    assert "isError" not in reply["result"]
    assert text(reply).startswith("3 resources:") and "URI templates" not in text(reply)


def test_read_text_image_binary_and_several(proxy):
    p = proxy()
    init(p)
    assert text(call(p, 1, "read_resource", {"uri": "docs://guide/intro"})) == \
        "# Intro\nInstall with pip."
    image = call(p, 2, "read_resource", {"uri": "docs://logo.png"})["result"]["content"]
    assert image[0]["type"] == "image" and image[0]["mimeType"] == "image/png"
    assert text(call(p, 3, "read_resource", {"uri": "docs://data.bin"})) == (
        "[docs://data.bin is binary (application/octet-stream, 6 bytes); it can't be shown "
        "as text]")
    pair = call(p, 4, "read_resource", {"uri": "docs://pair"})["result"]["content"]
    assert len(pair) == 1  # joined, for clients that read only the first block
    assert pair[0]["text"] == "--- docs://pair/a ---\nfirst\n\n--- docs://pair/b ---\nsecond"
    assert text(call(p, 5, "read_resource", {"uri": "docs://empty"})) == "docs://empty is empty."


def test_read_errors(proxy):
    p = proxy()
    init(p)
    missing = call(p, 1, "read_resource", {"uri": "docs://nope"})
    assert missing["result"]["isError"] is True
    assert text(missing) == ("resources/read failed: Resource not found: docs://nope "
                             "(code -32002)")
    no_uri = call(p, 2, "read_resource", {})
    assert no_uri["result"]["isError"] is True and "uri is required" in text(no_uri)
    as_string = call(p, 3, "read_resource", '{"uri": "docs://guide/intro"}')
    assert text(as_string).startswith("# Intro")


def test_prompts(proxy):
    p = proxy()
    init(p)
    listed = text(call(p, 1, "list_prompts"))
    assert listed == ("2 prompts (get one with get_prompt):\n"
                      "- review: Review a file.\n"
                      "  Arguments: path (required): File to review; depth\n"
                      "- hello\n  No arguments.")
    got = call(p, 2, "get_prompt", {"name": "review", "arguments": {"path": "a.py", "depth": 2}})
    blocks = got["result"]["content"]
    assert blocks[0]["text"] == ('Prompt "review": Code review\n\n[user]\nReview a.py at '
                                 "depth 2.\n\n[user]\n--- docs://guide/intro ---\n# Intro\n\n"
                                 "[assistant]")
    assert blocks[1]["type"] == "image"
    missing = call(p, 3, "get_prompt", {"name": "review"})
    assert missing["result"]["isError"] is True
    assert "Missing required argument: path" in text(missing)
    empty = text(call(p, 4, "get_prompt", {"name": "hello"}))
    assert empty == 'Prompt "hello"\n\nThe prompt has no messages.'


def test_server_without_prompts_gets_only_resource_tools(proxy):
    p = proxy(env={"NO_PROMPTS": "1"})
    init(p)
    assert names(p.request(1, "tools/list")) == ["search", "list_resources", "read_resource"]


def test_server_without_tools(proxy):
    p = proxy(env={"NO_TOOLS": "1"})
    reply = init(p)
    assert reply["result"]["capabilities"]["tools"] == {}  # so the client asks for tools
    assert names(p.request(1, "tools/list")) == [
        "list_resources", "read_resource", "list_prompts", "get_prompt"]
    assert text(call(p, 2, "read_resource", {"uri": "docs://guide/intro"})).startswith("# Intro")


def test_server_without_tools_when_the_handshake_was_missed(proxy):
    # No initialize seen (e.g. the proxy started mid-session): the server's "method not
    # found" for tools/list is replaced by the added tools.
    p = proxy(env={"NO_TOOLS": "1"})
    assert names(p.request(1, "tools/list")) == [
        "list_resources", "read_resource", "list_prompts", "get_prompt"]


def test_clash_keeps_the_servers_tool(proxy):
    p = proxy(env={"CLASH": "1"})
    init(p)
    assert names(p.request(1, "tools/list")) == [
        "search", "read_resource", "list_resources", "list_prompts", "get_prompt"]
    assert text(call(p, 2, "read_resource", {"uri": "x"})) == "server:read_resource"
    assert "the server has its own read_resource tool" in p.close()


def test_prefix_and_only(proxy):
    p = proxy(["--prefix", "docs_", "--only", "resources", "--quiet"], env={"CLASH": "1"})
    init(p)
    assert names(p.request(1, "tools/list")) == [
        "search", "read_resource", "docs_list_resources", "docs_read_resource"]
    assert text(call(p, 2, "docs_read_resource", {"uri": "docs://guide/intro"})).startswith("#")
    assert text(call(p, 3, "read_resource", {"uri": "x"})) == "server:read_resource"
    assert p.close() == ""


def test_list_prompts_passes_through_when_not_added(proxy):
    p = proxy(["--only", "resources"])
    init(p)
    # Not one of ours: the server gets the call (and answers as a tool of its own would).
    assert text(call(p, 1, "list_prompts")) == "server:list_prompts"


def test_stateless_protocol(proxy, tmp_path):
    log = tmp_path / "server.log"
    p = proxy(env={"LOG": str(log)})
    disc = p.request(0, "server/discover", {"_meta": STATELESS})
    assert disc["result"]["resultType"] == "complete"
    listed = p.request(1, "tools/list", {"_meta": STATELESS})
    assert "get_prompt" in names(listed) and listed["result"]["resultType"] == "complete"
    reply = call(p, 2, "read_resource", {"uri": "docs://guide/intro"},
                 meta=dict(STATELESS, progressToken="t1"))
    assert reply["result"]["resultType"] == "complete"
    assert text(reply).startswith("# Intro")
    bad = call(p, 3, "read_resource", {}, meta=STATELESS)
    assert bad["result"]["resultType"] == "complete" and bad["result"]["isError"] is True
    p.close()
    seen = [json.loads(line) for line in log.read_text().splitlines()]
    read = [m for m in seen if m.get("method") == "resources/read"][0]
    assert read["params"]["_meta"] == STATELESS  # protocol kept, progress token dropped


def test_cancel_reaches_the_server_and_drops_the_late_reply(proxy, tmp_path):
    log = tmp_path / "server.log"
    p = proxy(env={"SLOW_READ": "1", "LOG": str(log)})
    init(p)
    p.send({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "read_resource", "arguments": {"uri": "docs://guide/intro"}}})
    time.sleep(0.5)
    p.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}})
    with pytest.raises(queue.Empty):
        p.recv(timeout=3)
    assert p.request(2, "ping")["result"] == {}
    p.close()
    seen = [json.loads(line) for line in log.read_text().splitlines()]
    read = [m for m in seen if m.get("method") == "resources/read"][0]
    cancel = [m for m in seen if m.get("method") == "notifications/cancelled"][0]
    assert cancel["params"]["requestId"] == read["id"] != 1
