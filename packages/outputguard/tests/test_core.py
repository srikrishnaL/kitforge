import copy

import jsonschema
import pytest

from mcp_outputguard import guard, problems, relax, repair

ISSUE = {
    "type": "object", "additionalProperties": False, "required": ["changes", "current"],
    "properties": {
        "changes": {"type": "object", "additionalProperties": False,
                    "properties": {"status": {"$ref": "#/$defs/fromTo"}}},
        "current": {"type": "object", "additionalProperties": False,
                    "properties": {"status": {"type": "string", "enum": ["resolved", "open"]},
                                   "updated": {"type": "string", "format": "date-time"}}},
    },
    "$defs": {"fromTo": {"type": "object", "additionalProperties": False,
                         "required": ["from", "to"],
                         "properties": {"from": {"type": "string"}, "to": {"type": "string"}}}},
}

# Values servers really send against ISSUE, each breaking it differently.
SAMPLES = [
    {"changes": {"status": {"from": "open", "to": "resolved"}, "priority": {"from": 1, "to": 2}},
     "current": {"status": "resolved", "priority": "high"}},
    {"changes": {}},
    {"changes": {"status": {"from": "open"}}, "current": {"status": None}},
    {"current": {"updated": "2026-12-28 10:00:00", "status": "closed"}},
    {"changes": {"status": {"from": 1, "to": "x"}}, "current": []},
    {"changes": "none", "current": {"status": "open"}, "explanation": None},
]


def validator(schema, formats=True):
    cls = jsonschema.validators.validator_for(schema)
    return cls(schema, format_checker=cls.FORMAT_CHECKER if formats else None)


def test_relax_accepts_added_removed_and_null_fields():
    loose = relax(ISSUE)
    for sample in SAMPLES[:3]:
        assert not list(validator(loose).iter_errors(sample)), sample
    assert loose["type"] == "object"  # MCP needs an object at the root
    assert "required" not in loose and "additionalProperties" not in loose
    assert "format" not in loose["properties"]["current"]["properties"]["updated"]
    assert loose["properties"]["current"]["properties"]["status"]["enum"] == [
        "resolved", "open", None]
    assert ISSUE["required"] == ["changes", "current"]  # the input is not changed


def test_relax_keeps_types_enums_and_ranges():
    loose = relax({"$schema": "http://json-schema.org/draft-07/schema#", "type": "object",
                   "properties": {
        "n": {"type": "integer", "minimum": 0}, "kind": {"const": "a"},
        "either": {"oneOf": [{"type": "string"}, {"type": "number"}]},
        "never": False, "pair": {"type": "array", "items": [{"type": "string"}],
                                 "additionalItems": False}}})
    props = loose["properties"]
    assert props["n"] == {"type": ["integer", "null"], "minimum": 0}
    assert props["kind"] == {"enum": ["a", None]}
    assert props["either"] == {"anyOf": [{"type": ["string", "null"]},
                                         {"type": ["number", "null"]}]}
    assert props["never"] is True
    assert props["pair"] == {"type": ["array", "null"], "items": [{"type": ["string", "null"]}]}
    v = validator(loose)
    assert not v.is_valid({"n": -1})
    assert not v.is_valid({"kind": "b"})
    assert v.is_valid({"either": 1.5, "never": 1, "pair": ["a", 2]})


def test_relax_without_null():
    assert relax({"type": "object", "properties": {"a": {"type": "string"}}},
                 nullable=False)["properties"]["a"] == {"type": "string"}


def test_one_of_next_to_any_of_keeps_both():
    loose = relax({"type": "object", "anyOf": [{"type": "object"}],
                   "oneOf": [{"properties": {"a": {"type": "string"}}}]})
    assert loose["anyOf"] == [{"type": ["object", "null"]}]
    assert loose["allOf"] == [{"anyOf": [{"properties": {"a": {"type": ["string", "null"]}}}]}]


def test_problems_match_a_strict_client():
    """Every sample a strict validator rejects, problems() rejects too, and the other way."""
    strict = validator(ISSUE)
    for sample in SAMPLES + [{"changes": {}, "current": {"status": "open"}}]:
        assert bool(problems(sample, ISSUE)) == (not strict.is_valid(sample)), sample


def test_problems_text():
    assert problems(SAMPLES[0], ISSUE) == [
        "/changes must NOT have additional properties ('priority')",
        "/current must NOT have additional properties ('priority')",
    ]
    assert problems({"changes": {"status": {"from": "open"}}}, ISSUE) == [
        "(root) must have required property 'current'",
        "/changes/status must have required property 'to'",
    ]
    assert problems(SAMPLES[3], ISSUE) == [
        "(root) must have required property 'changes'",
        '/current/updated must match format "date-time"',
        "/current/status must be one of the allowed values",
    ]


def test_repair_always_gives_a_value_the_relaxed_schema_accepts():
    loose = relax(ISSUE)
    for sample in SAMPLES:
        before = copy.deepcopy(sample)
        fit = repair(sample, loose)
        assert validator(loose).is_valid(fit.value), (sample, fit)
        assert sample == before  # the input is not changed


def test_repair_leaves_out_only_what_does_not_fit():
    fit = repair(SAMPLES[4], relax(ISSUE))
    assert fit.value == {"changes": {"status": {"to": "x"}}}
    assert fit.removed == ["/changes/status/from", "/current"]
    assert fit.problems == ["/changes/status/from must be string or null, got integer",
                            "/current must be object or null, got array"]


def test_repair_drops_a_whole_array_when_an_item_does_not_fit():
    schema = {"type": "object", "properties": {"ids": {"type": "array",
                                                       "items": {"type": "integer"}}}}
    assert repair({"ids": [1, "2", 3], "ok": True}, schema).value == {"ok": True}
    # objects inside arrays are repaired in place
    schema = {"type": "object", "properties": {"rows": {"type": "array", "items": {
        "type": "object", "properties": {"n": {"type": "integer"}}}}}}
    assert repair({"rows": [{"n": 1}, {"n": "x", "m": 2}]}, schema).value == {
        "rows": [{"n": 1}, {"m": 2}]}


def test_repair_root_that_does_not_fit_becomes_empty():
    fit = repair(["not", "an", "object"], {"type": "object"})
    assert fit.value == {} and fit.removed == ["(root)"]


def test_any_of_picks_the_branch_that_fits_best():
    schema = {"type": "object", "properties": {"v": {"anyOf": [
        {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}},
        {"type": "object", "properties": {"a": {"type": "string"}}},
    ]}}}
    assert repair({"v": {"a": "x", "b": 1}}, schema).value == {"v": {"a": "x", "b": 1}}
    assert repair({"v": {"a": 1, "b": "y"}}, schema).value == {"v": {"a": 1}}
    assert repair({"v": 3}, schema).value == {}


def test_one_of_matching_twice_is_a_problem():
    schema = {"type": "object", "properties": {"v": {"oneOf": [{"type": "number"},
                                                              {"type": "integer"}]}}}
    assert problems({"v": 2}, schema) == ["/v must match exactly one schema in oneOf, matches several"]
    assert problems({"v": 2.5}, schema) == []


@pytest.mark.parametrize("value,schema,ok", [
    (True, {"type": "integer"}, False),
    (2.0, {"type": "integer"}, True),
    (5, {"type": "integer", "maximum": 4}, False),
    (5, {"exclusiveMinimum": 5}, False),
    (0.3, {"multipleOf": 0.1}, True),
    ("ab", {"minLength": 3}, False),
    ("ab", {"pattern": "^a"}, True),
    ("ab", {"pattern": "\\p{L}+"}, True),  # a pattern Python can't read is not used
    ([1, 1], {"uniqueItems": True}, False),
    ([1], {"minItems": 2}, False),
    ({"x": 1}, {"patternProperties": {"^x": {"type": "string"}}}, False),
    ("2026-12-28T10:00:00Z", {"format": "date-time"}, True),
    ("2026-12-28T10:00:00", {"format": "date-time"}, False),
    ("a@b.co", {"format": "email"}, True),
    ("x", {"format": "something-new"}, True),
    (1, {"enum": [1.0]}, True),
    (False, {"enum": [0]}, False),
])
def test_value_rules(value, schema, ok):
    s = {"type": "object", "properties": {"v": schema}}
    assert (repair({"v": value}, s).value == {"v": value}) is ok


def test_ref_loops_and_remote_refs_do_not_hang():
    schema = {"type": "object", "properties": {"node": {"$ref": "#/$defs/node"},
                                               "far": {"$ref": "https://example.com/s.json"}},
              "$defs": {"node": {"type": "object", "properties": {"next": {"$ref": "#/$defs/node"}}}}}
    deep = {}
    for _ in range(100):
        deep = {"next": deep}
    assert repair({"node": deep, "far": 1}, schema).removed == []


def test_guard_error_result_drops_structured_content():
    out = guard({"isError": True, "content": [{"type": "text", "text": "Not a project."}],
                 "structuredContent": {"error": {"code": "NO_PROJECT"}}}, relax(ISSUE))
    assert out.result == {"isError": True, "content": [
        {"type": "text", "text": "Not a project."},
        {"type": "text", "text": '{"error": {"code": "NO_PROJECT"}}'}]}
    assert out.changes == ["isError result: removed structuredContent, its JSON is now a text block"]


def test_guard_error_result_does_not_repeat_json_already_shown():
    out = guard({"isError": True, "content": [{"type": "text", "text": '{"error": "x"}'}],
                 "structuredContent": {"error": "x"}}, None)
    assert out.result == {"isError": True, "content": [{"type": "text", "text": '{"error": "x"}'}]}


def test_guard_adds_missing_structured_content():
    schema = relax({"type": "object", "properties": {"ok": {"type": "boolean"}}})
    out = guard({"content": [{"type": "text", "text": '{"ok": true, "n": 1}'}]}, schema)
    assert out.result["structuredContent"] == {"ok": True, "n": 1}
    out = guard({"content": [{"type": "text", "text": "done"}]}, schema)
    assert out.result["structuredContent"] == {}
    assert out.changes == ["no structuredContent: added {} (the text block has the data)"]
    out = guard({"content": [{"type": "text", "text": '{"ok": "yes"}'}]}, schema)
    assert out.result["structuredContent"] == {}
    assert out.changes == ["no structuredContent: added it from the JSON text block "
                           "(left out /ok)"]


def test_guard_keeps_full_data_as_text_when_it_leaves_values_out():
    schema = relax({"type": "object", "properties": {"count": {"type": "integer"}}})
    out = guard({"content": [{"type": "text", "text": "5 items"}],
                 "structuredContent": {"count": "5", "name": "x"}}, schema)
    assert out.result["structuredContent"] == {"name": "x"}
    assert out.result["content"][1] == {"type": "text", "text": '{"count": "5", "name": "x"}'}
    # the SDKs' {"result": ...} text form counts as the same JSON
    out = guard({"content": [{"type": "text", "text": '{"result": {"count": "5"}}'}],
                 "structuredContent": {"count": "5"}}, schema)
    assert len(out.result["content"]) == 1


def test_guard_leaves_good_and_unrelated_results_alone():
    schema = relax(ISSUE)
    good = {"content": [], "structuredContent": {"changes": {}}}
    assert guard(good, schema).result is good
    assert not guard({"content": [{"type": "text", "text": "x"}]}, None).changed
    pending = {"resultType": "input_required", "inputRequests": {}}
    assert guard(pending, schema).result is pending
    assert guard("odd", schema).result == "odd"
