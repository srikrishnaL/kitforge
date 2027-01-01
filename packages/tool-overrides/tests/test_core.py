import copy
import json
import sys
from pathlib import Path

import pytest

from mcp_tool_overrides import Overrides, RulesError, estimate_tokens, shorten

sys.path.insert(0, str(Path(__file__).parent / "servers"))
from fake_server import TOOLS  # noqa: E402


def names(tools):
    return [t["name"] for t in tools]


def by_name(tools):
    return {t["name"]: t for t in tools}


def test_no_rules_changes_nothing():
    o = Overrides()
    assert o.tools(copy.deepcopy(TOOLS)) == TOOLS
    assert o.call({"name": "create_issue", "arguments": {"a": 1}}) == (
        {"name": "create_issue", "arguments": {"a": 1}}, [])


def test_hide_and_only_take_globs_and_hide_wins():
    o = Overrides(hide=["delete_*"])
    assert names(o.tools(TOOLS)) == ["search_issues", "create_issue", "get_me"]
    o = Overrides(only=["*_issue*", "delete_repo"], hide=["delete_*"])
    assert names(o.tools(TOOLS)) == ["search_issues", "create_issue"]
    with pytest.raises(LookupError):
        o.call({"name": "delete_repo", "arguments": {}})


def test_globs_are_case_sensitive():
    assert names(Overrides(hide=["DELETE_*"]).tools(TOOLS)) == names(TOOLS)


def test_rule_hide_true():
    o = Overrides.from_dict({"tools": {"get_me": {"hide": True}}})
    assert "get_me" not in names(o.tools(TOOLS))


def test_rename_maps_calls_back_even_before_a_listing():
    o = Overrides(tools={"search_issues": {"name": "find_issues"}})
    assert o.call({"name": "find_issues", "arguments": {}})[0]["name"] == "search_issues"
    listed = o.tools(TOOLS)
    assert "find_issues" in names(listed) and "search_issues" not in names(listed)


def test_prefix_applies_to_every_name_a_rule_does_not_set():
    o = Overrides(prefix="gh_", tools={"get_me": {"name": "whoami"}})
    assert names(o.tools(TOOLS)) == ["gh_search_issues", "gh_create_issue", "gh_delete_repo",
                                     "gh_delete_branch", "whoami"]
    assert o.call({"name": "gh_delete_repo"})[0]["name"] == "delete_repo"
    assert o.call({"name": "whoami"})[0]["name"] == "get_me"


def test_a_name_clash_leaves_the_later_tool_out_and_warns():
    warnings = []
    o = Overrides(tools={"get_me": {"name": "create_issue"}})
    listed = o.tools(TOOLS, warn=warnings.append)
    assert names(listed).count("create_issue") == 1
    assert by_name(listed)["create_issue"]["description"] == "Create an issue."
    assert "'get_me' would be listed as 'create_issue'" in warnings[0]
    assert o.call({"name": "create_issue"})[0]["name"] == "create_issue"


def test_description_replace_append_and_pattern_order():
    o = Overrides.from_dict({"tools": {
        "*": {"append": "Ask before changing anything."},
        "create_issue": {"description": "Open an issue in acme/web.", "title": "New issue"},
    }})
    t = by_name(o.tools(TOOLS))
    # the exact rule comes after the pattern, so its description replaces the appended one
    assert t["create_issue"]["description"] == "Open an issue in acme/web."
    assert t["create_issue"]["title"] == "New issue"
    assert t["get_me"]["description"] == "Who am I.\n\nAsk before changing anything."


def test_append_to_a_tool_without_description():
    o = Overrides(tools={"x": {"append": "Note."}})
    assert o.tools([{"name": "x", "inputSchema": {"type": "object"}}])[0]["description"] == "Note."


def test_max_description_shortens_server_text_only():
    o = Overrides(max_description=200, tools={"create_issue": {"description": "y" * 500}})
    t = by_name(o.tools(TOOLS))
    short = t["search_issues"]["description"]
    assert len(short) <= 200 and short.endswith("repositories.…")
    assert t["create_issue"]["description"] == "y" * 500
    assert t["get_me"]["description"] == "Who am I."


def test_shorten_falls_back_to_a_word_then_a_hard_cut():
    assert shorten("word " * 30, 40) == ("word " * 7).strip() + "…"
    assert shorten("x" * 100, 30) == "x" * 29 + "…"
    assert shorten("short", 30) == "short"


def test_fixed_args_leave_the_schema_and_win_on_calls():
    o = Overrides(tools={"search_issues": {"fixed": {"owner": "acme", "repo": "web"}}})
    schema = by_name(o.tools(TOOLS))["search_issues"]["inputSchema"]
    assert set(schema["properties"]) == {"query", "per_page"}
    assert schema["required"] == ["query"]
    params, notes = o.call({"name": "search_issues",
                            "arguments": {"query": "bug", "owner": "evil"}})
    assert params["arguments"] == {"query": "bug", "owner": "acme", "repo": "web"}
    assert notes == ['search_issues: owner is fixed to "acme"; ignored "evil"']
    # the server's own tool definitions are untouched
    assert "owner" in TOOLS[0]["inputSchema"]["properties"]


def test_fixed_all_required_drops_the_required_list():
    o = Overrides(tools={"delete_repo": {"fixed": {"owner": "a", "repo": "b"}}})
    schema = by_name(o.tools(TOOLS))["delete_repo"]["inputSchema"]
    assert schema == {"type": "object", "properties": {}}


def test_defaults_fill_missing_or_null_args_and_show_in_schema():
    o = Overrides(tools={"search_*": {"defaults": {"per_page": 20}},
                         "search_issues": {"defaults": {"owner": "acme"}}})
    schema = by_name(o.tools(TOOLS))["search_issues"]["inputSchema"]
    assert schema["properties"]["per_page"]["default"] == 20
    assert schema["required"] == ["repo", "query"]
    args = o.call({"name": "search_issues", "arguments": {"per_page": None, "repo": "r"}})[0]
    assert args["arguments"] == {"per_page": 20, "repo": "r", "owner": "acme"}
    args = o.call({"name": "search_issues", "arguments": {"per_page": 5}})[0]["arguments"]
    assert args["per_page"] == 5


def test_fixed_args_are_added_when_the_call_has_no_arguments():
    o = Overrides(tools={"get_me": {"fixed": {"verbose": True}}})
    assert o.call({"name": "get_me"})[0] == {"name": "get_me", "arguments": {"verbose": True}}


def test_params_merge_and_null_deletes():
    o = Overrides(tools={"search_issues": {"params": {
        "query": {"description": "GitHub search syntax", "minLength": 1},
        "per_page": {"description": None, "maximum": 50},
        "owner": None}}})
    schema = by_name(o.tools(TOOLS))["search_issues"]["inputSchema"]
    assert schema["properties"]["query"] == {"type": "string", "minLength": 1,
                                             "description": "GitHub search syntax"}
    assert schema["properties"]["per_page"] == {"type": "integer", "maximum": 50}
    assert "owner" not in schema["properties"] and "owner" not in schema["required"]


def test_annotations_merge_and_null_deletes():
    o = Overrides(tools={"delete_repo": {"annotations": {"destructiveHint": None}},
                         "create_issue": {"annotations": {"openWorldHint": True}}})
    t = by_name(o.tools(TOOLS))
    assert "annotations" not in t["delete_repo"]
    assert t["create_issue"]["annotations"] == {"openWorldHint": True}


def test_read_only_keeps_only_read_only_tools_and_refuses_the_rest():
    o = Overrides(read_only=True, tools={"create_issue": {"annotations": {"readOnlyHint": True}}})
    assert names(o.tools(TOOLS)) == ["search_issues", "create_issue", "get_me"]
    assert o.call({"name": "get_me"})[0]["name"] == "get_me"
    for name in ("delete_repo", "never_listed"):
        with pytest.raises(LookupError):
            o.call({"name": name})


def test_read_only_before_any_listing_refuses_calls():
    with pytest.raises(LookupError):
        Overrides(read_only=True).call({"name": "get_me"})


def test_pages_keep_one_name_map():
    o = Overrides(tools={"get_me": {"name": "whoami"}}, prefix="p_")
    first = o.tools(TOOLS[:2])
    second = o.tools(TOOLS[2:], first_page=False)
    assert names(first + second)[-1] == "whoami"
    assert o.call({"name": "p_search_issues"})[0]["name"] == "search_issues"


def test_tools_that_are_not_objects_pass_through():
    assert Overrides(hide=["x"]).tools(["junk", {"name": 3}]) == ["junk", {"name": 3}]


def test_estimate_tokens_drops_with_hidden_tools():
    o = Overrides(hide=["delete_*"], max_description=100)
    assert estimate_tokens(o.tools(TOOLS)) < estimate_tokens(TOOLS) / 3


@pytest.mark.parametrize("data, message", [
    ({"tool": {}}, "unknown key 'tool'"),
    ({"tools": {"x": {"nmae": "y"}}}, "unknown key 'nmae'"),
    ({"tools": {"x_*": {"name": "y"}}}, "a pattern can't rename tools"),
    ({"tools": {"x": {"name": "has space"}}}, "name must be"),
    ({"tools": {"a": {"name": "c"}, "b": {"name": "c"}}}, "same name"),
    ({"tools": {"x": {"fixed": {"a": 1}, "defaults": {"a": 2}}}}, "both fixed and defaults"),
    ({"tools": {"x": {"params": {"a": "text"}}}}, "params['a'] must be an object"),
    ({"tools": {"x": {"fixed": []}}}, "fixed must be an object"),
    ({"hide": [1]}, "hide must be a string or a list"),
    ({"max_description": 5}, "at least 20"),
    ({"prefix": "a b"}, "prefix may only use"),
    ([], "must be a JSON object"),
])
def test_bad_rules_say_what_is_wrong(data, message):
    with pytest.raises(RulesError, match=message.replace("[", r"\[").replace("(", r"\(")):
        Overrides.from_dict(data)


def test_from_file_and_merged(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"hide": "delete_*", "tools": {
        "search_issues": {"fixed": {"owner": "acme"}, "append": "file"}}}))
    flags = Overrides(tools={"search_issues": {"fixed": {"repo": "web"}, "append": "flag"}},
                      prefix="gh_")
    o = Overrides.from_file(path).merged(flags)
    t = by_name(o.tools(TOOLS))
    assert set(t) == {"gh_search_issues", "gh_create_issue", "gh_get_me"}
    assert o.call({"name": "gh_search_issues"})[0]["arguments"] == {"owner": "acme",
                                                                     "repo": "web"}
    assert t["gh_search_issues"]["description"].endswith("\n\nflag")
    path.write_text("{oops")
    with pytest.raises(RulesError, match="not valid JSON"):
        Overrides.from_file(path)
