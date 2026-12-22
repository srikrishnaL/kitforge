"""ResourceTools as a library, without a subprocess."""

import pytest

from resource_tools import ResourceTools, tool_definitions
from resource_tools.render import render_read, render_resource_list


def make(**kw):
    sent = []
    return ResourceTools(sent.append, quiet=True, **kw), sent


def handshake(bridge, caps):
    bridge.to_server({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}})
    return bridge.to_client({"jsonrpc": "2.0", "id": 0, "result": {"capabilities": caps}})[0]


def test_definitions_are_unique_and_described():
    tools = tool_definitions("x_")
    assert sorted(tools) == ["x_get_prompt", "x_list_prompts", "x_list_resources",
                             "x_read_resource"]
    for _, tool in tools.values():
        assert tool["description"] and tool["annotations"]["readOnlyHint"] is True
        for prop in tool["inputSchema"]["properties"].values():
            assert prop["description"]


def test_unknown_group():
    with pytest.raises(ValueError):
        ResourceTools(lambda m: None, groups=["tools"])


def test_no_resources_or_prompts_adds_nothing():
    bridge, _ = make()
    out = handshake(bridge, {"tools": {}})
    assert "tools" in out["result"]["capabilities"]
    assert bridge.active() == []
    bridge.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    reply = {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "a"}]}}
    assert bridge.to_client(reply)[0] is reply  # passed on untouched


def test_later_pages_of_tools_list_are_not_extended():
    bridge, _ = make()
    handshake(bridge, {"tools": {}, "resources": {}})
    bridge.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                      "params": {"cursor": "c1"}})
    reply = {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "b"}]}}
    assert bridge.to_client(reply)[0] is reply


def test_numeric_ids_match_across_int_and_float():
    bridge, sent = make()
    handshake(bridge, {"tools": {}, "resources": {}})
    msg = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
           "params": {"name": "read_resource", "arguments": {"uri": "a://b"}}}
    assert bridge.to_server(msg) == (None, [])
    req = sent[-1]
    assert req["method"] == "resources/read" and req["params"] == {"uri": "a://b"}
    out, _ = bridge.to_client({"jsonrpc": "2.0", "id": req["id"],
                               "result": {"contents": [{"uri": "a://b", "text": "hi"}]}})
    assert out["id"] == 7 and out["result"]["content"] == [{"type": "text", "text": "hi"}]


@pytest.mark.parametrize("args,needle", [
    ([1, 2], "arguments must be an object"),
    ({"cursor": 3}, "cursor must be a string"),
])
def test_bad_arguments(args, needle):
    bridge, sent = make()
    name = "list_resources"
    _, replies = bridge.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": name, "arguments": args}})
    assert not sent
    assert replies[0]["result"]["isError"] is True
    assert needle in replies[0]["result"]["content"][0]["text"]


def test_prompt_arguments_are_strings():
    bridge, sent = make()
    bridge.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "get_prompt",
        "arguments": {"name": " review ", "arguments": '{"n": 3, "deep": true, "skip": null}'}}})
    assert sent[-1]["params"] == {"name": "review", "arguments": {"n": "3", "deep": "true"}}


def test_input_required_is_reported():
    bridge, sent = make()
    bridge.to_server({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                      "params": {"name": "read_resource", "arguments": {"uri": "a://b"}}})
    out, _ = bridge.to_client({"jsonrpc": "2.0", "id": sent[-1]["id"],
                               "result": {"resultType": "input_required", "inputRequests": {}}})
    assert out["result"]["isError"] is True
    assert "input_required" in out["result"]["content"][0]["text"]


def test_unrelated_replies_pass_through():
    bridge, _ = make()
    reply = {"jsonrpc": "2.0", "id": "x", "result": {}}
    assert bridge.to_client(reply)[0] is reply
    note = {"jsonrpc": "2.0", "method": "notifications/resources/list_changed"}
    assert bridge.to_client(note)[0] is note


def test_render_empty_and_template_only():
    assert render_resource_list({"resources": []}, {"resourceTemplates": []})["content"][0][
        "text"] == "The server lists no resources."
    out = render_resource_list({"resources": []},
                               {"resourceTemplates": [{"uriTemplate": "a://{x}"}]})
    assert out["content"][0]["text"].startswith("The server lists no fixed resources.")


def test_render_unknown_image_type_is_described():
    out = render_read("a://i", {"contents": [{"uri": "a://i", "mimeType": "image/tiff",
                                              "blob": "AAAA"}]})
    assert out["content"] == [{"type": "text", "text": "[a://i is binary (image/tiff, 3 bytes); "
                                                       "it can't be shown as text]"}]
