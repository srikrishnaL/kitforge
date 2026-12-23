import json

import pytest

from flatresult import flatten, links, needs_flattening

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def texts(result):
    return [b["text"] for b in result["content"] if b["type"] == "text"]


def test_plain_results_are_returned_as_the_same_object():
    for result in ({"content": [{"type": "text", "text": "hi"}]},
                   {"content": [{"type": "image", "data": PNG, "mimeType": "image/png"}]},
                   {"content": [{"type": "text", "text": "{}"}], "structuredContent": {}},
                   {"content": []}, {}):
        flat = flatten(result)
        assert flat.result is result and not flat.changed
        assert not needs_flattening(result)


def test_structured_content_only_gets_a_text_block_and_keeps_structured_content():
    result = {"content": [], "structuredContent": {"temp": 21.5, "city": "Zürich"}}
    flat = flatten(result)
    assert json.loads(texts(flat.result)[0]) == {"temp": 21.5, "city": "Zürich"}
    assert "Zürich" in texts(flat.result)[0]  # not \u-escaped
    assert flat.result["structuredContent"] == result["structuredContent"]
    assert result["content"] == []  # the input is not changed
    assert str(flat.changes[0]).startswith("structuredContent: structuredContent -> text block")


def test_structured_content_with_missing_content_key_and_on_errors():
    flat = flatten({"isError": True, "structuredContent": {"error": "quota"}})
    assert flat.result["isError"] is True
    assert json.loads(texts(flat.result)[0]) == {"error": "quota"}


def test_structured_content_next_to_an_image_only_still_gets_text():
    flat = flatten({"content": [{"type": "image", "data": PNG, "mimeType": "image/png"}],
                    "structuredContent": {"n": 1}})
    assert [b["type"] for b in flat.result["content"]] == ["image", "text"]


def test_null_structured_content_is_ignored():
    result = {"content": [], "structuredContent": None}
    assert flatten(result).result is result


def test_resource_link_without_a_reader_becomes_a_line_naming_it():
    flat = flatten({"content": [{"type": "resource_link", "uri": "https://x.test/r.txt",
                                 "name": "report", "title": "Weekly report",
                                 "mimeType": "text/plain", "size": 1234,
                                 "description": "Generated report "}]})
    assert flat.result["content"] == [{"type": "text", "text":
        "Resource: Weekly report <https://x.test/r.txt> (text/plain, 1,234 bytes)\n"
        "Generated report"}]
    assert str(flat.changes[0]) == "content[0]: resource_link -> text line"


def test_resource_link_with_a_reader_puts_text_and_images_inline():
    store = {"file:///a.json": [{"uri": "file:///a.json", "mimeType": "application/json",
                                 "text": '{"w": 1}'}],
             "file:///a.png": [{"uri": "file:///a.png", "mimeType": "image/png", "blob": PNG}]}
    flat = flatten({"content": [
        {"type": "resource_link", "uri": "file:///a.json", "name": "a"},
        {"type": "resource_link", "uri": "file:///a.png", "name": "a.png"}]}, read=store.get)
    assert flat.result["content"] == [
        {"type": "text", "text": 'Resource: a <file:///a.json>\n\n{"w": 1}'},
        {"type": "text", "text": "Resource: a.png <file:///a.png>"},
        {"type": "image", "data": PNG, "mimeType": "image/png"}]
    assert [c.note for c in flat.changes] == ["inline contents: text block",
                                              "inline contents: text block + image block"]


def test_a_reader_that_fails_or_finds_nothing_keeps_the_link_line():
    def boom(uri):
        raise RuntimeError("down")
    for read in (boom, lambda uri: None, lambda uri: []):
        flat = flatten({"content": [{"type": "resource_link", "uri": "file:///x"}]}, read=read)
        assert texts(flat.result) == ["Resource: <file:///x>"]


def test_long_resource_text_is_cut_with_a_note():
    flat = flatten({"content": [{"type": "resource", "resource": {
        "uri": "file:///big.log", "text": "x" * 50}}]}, max_text=10)
    assert texts(flat.result) == [
        "file:///big.log:\nxxxxxxxxxx\n[... 40 more characters of file:///big.log not shown]"]


def test_embedded_text_resource_becomes_text_with_its_uri():
    flat = flatten({"content": [
        {"type": "text", "text": "Here:"},
        {"type": "resource", "resource": {"uri": "file:///n.md", "mimeType": "text/markdown",
                                          "text": "# Notes"}}]})
    assert texts(flat.result) == ["Here:", "file:///n.md (text/markdown):\n# Notes"]
    assert [c.index for c in flat.changes] == [1]


def test_embedded_blobs_become_images_or_a_note():
    flat = flatten({"content": [
        {"type": "resource", "resource": {"uri": "file:///p.png", "mimeType": "image/png",
                                          "blob": PNG}},
        {"type": "resource", "resource": {"uri": "file:///r.pdf",
                                          "mimeType": "application/pdf", "blob": "AAAA"}},
        {"type": "resource", "resource": {"uri": "file:///bad.png", "mimeType": "image/png",
                                          "blob": "not base64!"}}]})
    assert flat.result["content"][0] == {"type": "image", "data": PNG, "mimeType": "image/png"}
    assert texts(flat.result) == [
        "[binary resource file:///r.pdf: application/pdf, 3 bytes, not shown]",
        "[binary resource file:///bad.png: image/png, 8 bytes, not shown]"]


def test_audio_becomes_a_note():
    flat = flatten({"content": [{"type": "audio", "data": "AAAAAA==", "mimeType": "audio/wav"}]})
    assert texts(flat.result) == ["[audio: audio/wav, 4 bytes, not shown]"]


def test_keep_leaves_the_original_blocks_before_the_text():
    link = {"type": "resource_link", "uri": "file:///x", "name": "x"}
    flat = flatten({"content": [link]}, keep=True)
    assert flat.result["content"] == [link, {"type": "text", "text": "Resource: x <file:///x>"}]


def test_unknown_and_malformed_blocks_are_left_alone():
    result = {"content": [{"type": "widget", "x": 1}, "junk", {"no": "type"},
                          {"type": "resource_link"}, {"type": "resource", "resource": "x"}]}
    assert flatten(result).result is result


def test_non_dict_results_and_content_are_left_alone():
    for result in (None, [], "x", {"content": "text"}):
        assert flatten(result).result is result


def test_links_lists_resource_link_uris():
    assert links({"content": [{"type": "resource_link", "uri": "a"}, {"type": "text"},
                              {"type": "resource_link", "uri": 3},
                              {"type": "resource_link", "uri": "b"}]}) == ["a", "b"]
    assert links(None) == [] and links({"content": "x"}) == []


SUMMARY = {"content": [{"type": "text", "text": "11 items returned. Details are in "
                                                "structuredContent."}],
           "structuredContent": {"items": [{"path": "/a.txt", "size": 3}], "hasMore": True}}


def test_summary_text_is_left_alone_by_default():
    assert flatten(SUMMARY).result is SUMMARY
    assert not needs_flattening(SUMMARY)
    assert needs_flattening(SUMMARY, structured="always")


def test_structured_always_adds_the_json_after_a_summary_text():
    flat = flatten(SUMMARY, structured="always")
    assert flat.result["content"][0] == SUMMARY["content"][0]
    assert json.loads(flat.result["content"][1]["text"]) == SUMMARY["structuredContent"]
    assert flat.result["structuredContent"] == SUMMARY["structuredContent"]
    assert [c.index for c in flat.changes] == [-1]
    assert SUMMARY["content"] == [SUMMARY["content"][0]]  # input not changed


def test_structured_always_skips_a_text_block_that_already_holds_the_json():
    # other spacing, key order and escaping still count as the same data
    for text in ['{"b": [1, 2], "a": "Zürich"}', '{"a":"Z\\u00fcrich","b":[1,2]}']:
        result = {"content": [{"type": "text", "text": "summary"}, {"type": "text", "text": text}],
                  "structuredContent": {"a": "Zürich", "b": [1, 2]}}
        assert flatten(result, structured="always").result is result
    # SDKs wrap non-object outputs as {"result": ...} in structuredContent only
    result = {"content": [{"type": "text", "text": "[1, 2]"}],
              "structuredContent": {"result": [1, 2]}}
    assert flatten(result, structured="always").result is result
    # a text block with other JSON doesn't count
    result = {"content": [{"type": "text", "text": '{"a": 1}'}], "structuredContent": {"a": 2}}
    assert len(flatten(result, structured="always").result["content"]) == 2


def test_structured_always_with_errors_and_other_blocks():
    result = {"isError": True, "content": [{"type": "text", "text": "Tool failed"}],
              "structuredContent": {"error": {"code": "INVALID_QUERY", "message": "Use one word"}}}
    flat = flatten(result, structured="always")
    assert flat.result["isError"] is True
    assert "INVALID_QUERY" in flat.result["content"][1]["text"]
    link = {"content": [{"type": "text", "text": "see link"},
                        {"type": "resource_link", "uri": "file:///r.txt"}],
            "structuredContent": {"n": 1}}
    flat = flatten(link, structured="always")
    assert [b["type"] for b in flat.result["content"]] == ["text", "text", "text"]
    assert [c.kind for c in flat.changes] == ["resource_link", "structuredContent"]


def test_structured_off_never_adds_json_but_still_converts_blocks():
    only = {"content": [], "structuredContent": {"n": 1}}
    assert flatten(only, structured="off").result is only
    link = {"content": [{"type": "resource_link", "uri": "file:///r.txt"}],
            "structuredContent": {"n": 1}}
    flat = flatten(link, structured="off")
    assert [c.kind for c in flat.changes] == ["resource_link"]


def test_unknown_structured_mode_is_an_error():
    with pytest.raises(ValueError, match="structured must be one of"):
        flatten({"content": []}, structured="sometimes")


# -- join ----------------------------------------------------------------------------------

def test_join_puts_every_text_block_into_the_first():
    # @posthog/mcp appends the conversation id as a second block; Gemini read only that one
    result = {"content": [{"type": "text", "text": '{"items": [1, 2]}',
                           "annotations": {"audience": ["assistant"]}},
                          {"type": "image", "data": PNG, "mimeType": "image/png"},
                          {"type": "text", "text": '{"conversation_id": "01a2"}'}]}
    flat = flatten(result, join=True)
    assert flat.result["content"] == [
        {"type": "text", "text": '{"items": [1, 2]}\n\n{"conversation_id": "01a2"}',
         "annotations": {"audience": ["assistant"]}},
        {"type": "image", "data": PNG, "mimeType": "image/png"}]
    assert [str(c) for c in flat.changes] == ["content: text -> 2 text blocks joined into one"]
    assert len(result["content"]) == 3  # the input is not changed
    assert needs_flattening(result, join=True) and not needs_flattening(result)


def test_join_leaves_one_text_block_and_no_text_alone():
    for result in ({"content": [{"type": "text", "text": "hi"}]},
                   {"content": [{"type": "image", "data": PNG, "mimeType": "image/png"}]},
                   {"content": [{"type": "text", "text": "a"}, {"type": "text", "text": 5}]},
                   {"content": []}):
        flat = flatten(result, join=True)
        assert flat.result is result and not flat.changed


def test_join_includes_text_made_from_resources_and_structured_content():
    result = {"content": [{"type": "text", "text": "2 items returned."},
                          {"type": "resource", "resource": {"uri": "file:///a.txt",
                                                            "text": "alpha"}}],
              "structuredContent": {"items": ["/a.txt"]}}
    flat = flatten(result, structured="always", join=True)
    assert flat.result["content"] == [{"type": "text", "text":
                                       '2 items returned.\n\nfile:///a.txt:\nalpha'
                                       '\n\n{"items": ["/a.txt"]}'}]
    assert [c.kind for c in flat.changes] == ["resource", "structuredContent", "text"]


def test_join_with_keep_keeps_the_original_non_text_blocks():
    res = {"type": "resource", "resource": {"uri": "file:///a.txt", "text": "alpha"}}
    flat = flatten({"content": [{"type": "text", "text": "x"}, res]}, keep=True, join=True)
    assert flat.result["content"] == [{"type": "text", "text": "x\n\nfile:///a.txt:\nalpha"},
                                      res]
