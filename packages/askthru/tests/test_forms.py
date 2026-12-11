from askthru.forms import check, choices, describe

SCHEMA = {
    "type": "object",
    "properties": {
        "email": {"type": "string", "format": "email", "description": "For the receipt"},
        "plan": {"type": "string", "enum": ["basic", "pro"], "enumNames": ["Basic", "Pro plan"]},
        "seats": {"type": "integer", "minimum": 1, "maximum": 50, "default": 1},
        "price": {"type": "number"},
        "agree": {"type": "boolean", "title": "I agree"},
        "tags": {"type": "array", "items": {"anyOf": [{"const": "a", "title": "Alpha"},
                                                       {"const": "b", "title": "Beta"}]},
                 "maxItems": 2},
        "size": {"type": "string", "oneOf": [{"const": "s", "title": "Small"},
                                             {"const": "l", "title": "Large"}]},
        "note": {"type": "string", "maxLength": 5},
    },
    "required": ["email", "plan"],
}


def test_a_clean_answer_passes_and_defaults_are_filled():
    value, problems = check(SCHEMA, {"email": "a@b.co", "plan": "pro"})
    assert problems == []
    assert value == {"email": "a@b.co", "plan": "pro", "seats": 1}


def test_model_style_values_are_fixed_when_the_meaning_is_clear():
    value, problems = check(SCHEMA, {
        "email": "a@b.co", "plan": "Pro plan", "seats": "3", "price": "1,200.5",
        "agree": "yes", "tags": "b", "size": "Large"})
    assert problems == []
    assert value == {"email": "a@b.co", "plan": "pro", "seats": 3, "price": 1200.5,
                     "agree": True, "tags": ["b"], "size": "l"}


def test_content_sent_as_a_json_string_is_read():
    value, problems = check(SCHEMA, '{"email": "a@b.co", "plan": "basic", "tags": ["a", "a"]}')
    assert problems == [] and value["tags"] == ["a"]


def test_every_problem_is_named():
    value, problems = check(SCHEMA, {"email": "nope", "seats": 0, "agree": "maybe",
                                     "tags": ["a", "c"], "note": "too long", "extra": 1})
    assert value is None
    text = " | ".join(problems)
    assert "unknown field extra" in text
    assert "email: is not a valid email" in text
    assert "seats: must be at least 1" in text
    assert "agree: must be true or false" in text
    assert '"c" must be one of "a", "b"' in text
    assert "note: must be at most 5 characters" in text
    assert "missing required field plan" in text
    assert "email" not in text.split("missing")[1]  # present but invalid is not "missing"


def test_whole_numbers_and_non_finite_values():
    assert check({"properties": {"n": {"type": "integer"}}}, {"n": 2.0})[0] == {"n": 2}
    assert check({"properties": {"n": {"type": "integer"}}}, {"n": 2.5})[1]
    assert check({"properties": {"n": {"type": "number"}}}, {"n": "nan"})[1]
    assert check({"properties": {"n": {"type": "number"}}}, {"n": True})[1]


def test_empty_schema_takes_no_content():
    assert check({"type": "object", "properties": {}}, None) == ({}, [])
    assert check({"type": "object", "properties": {}}, "") == ({}, [])
    assert check({"type": "object", "properties": {}}, {"x": 1})[1] == [
        "this question has no fields; send no content"]


def test_non_object_content_is_refused():
    assert check(SCHEMA, "hello")[1] == [
        "content must be an object with one entry per field, not a string"]
    assert check(SCHEMA, [1])[1] == ["content must be an object with one entry per field"]


def test_too_many_picks():
    assert check(SCHEMA, {"email": "a@b.co", "plan": "pro", "tags": ["a", "b", "c"]})[1]
    assert "pick at most 2" in " ".join(check(
        {"properties": {"t": {"type": "array", "items": {"enum": ["a", "b", "c"]},
                              "maxItems": 2}}}, {"t": ["a", "b", "c"]})[1])


def test_describe_lists_every_field_with_its_rules():
    lines = describe(SCHEMA)
    assert lines[0] == ('- email (string, format email, required): For the receipt')
    assert lines[1] == '- plan (one of "basic" (Basic), "pro" (Pro plan), required)'
    assert lines[2] == "- seats (integer, at least 1, at most 50, optional, default 1)"
    assert lines[4] == '- agree "I agree" (boolean, optional)'
    assert lines[5] == '- tags (a list of any of "a" (Alpha), "b" (Beta), at most 2 picked, optional)'
    assert lines[6] == '- size (one of "s" (Small), "l" (Large), optional)'


def test_describe_survives_odd_schemas():
    assert describe(None) == []
    assert describe({"properties": {"x": "junk"}}) == ["- x (any value, optional)"]
    assert choices({"enum": ["a"], "enumNames": ["A", "B"]}) == [("a", None)]
