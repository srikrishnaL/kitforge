"""Elicitation forms as text for a model, and checks of the answers it sends back.

An MCP form elicitation carries a ``requestedSchema``: a flat JSON Schema object whose
properties are strings (maybe with a format, a length or an enum), numbers, integers,
booleans, or arrays of enum strings (multi-select). :func:`describe` turns it into lines a
model can read and repeat to the user; :func:`check` turns the content the model sends back
into a value that matches the schema, or explains what is wrong.

Models often send numbers as strings, a whole object as a JSON string, or one string where a
list is wanted, so :func:`check` accepts those when the meaning is clear.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

__all__ = ["describe", "check", "choices"]

_TRUE = {"true", "yes", "y", "on", "1"}
_FALSE = {"false", "no", "n", "off", "0"}
_FORMATS = {
    "email": re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
    "date": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "date-time": re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?"
                            r"(Z|[+-]\d{2}:?\d{2})?$", re.IGNORECASE),
    "uri": re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:\S+$"),
}


def _props(schema: Any) -> Dict[str, dict]:
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        return {}
    return {k: v if isinstance(v, dict) else {} for k, v in schema["properties"].items()}


def _required(schema: Any) -> List[str]:
    req = schema.get("required") if isinstance(schema, dict) else None
    return [r for r in req if isinstance(r, str)] if isinstance(req, list) else []


def choices(prop: dict) -> Optional[List[Tuple[Any, Optional[str]]]]:
    """The allowed values of a single-select property as (value, label) pairs, or None."""
    if isinstance(prop.get("enum"), list):
        names = prop.get("enumNames")
        names = names if isinstance(names, list) and len(names) == len(prop["enum"]) else None
        return [(v, names[i] if names else None) for i, v in enumerate(prop["enum"])]
    for key in ("oneOf", "anyOf"):
        options = prop.get(key)
        if isinstance(options, list) and options and all(
                isinstance(o, dict) and "const" in o for o in options):
            return [(o["const"], o.get("title")) for o in options]
    return None


def _item_choices(prop: dict) -> Optional[List[Tuple[Any, Optional[str]]]]:
    items = prop.get("items")
    return choices(items) if isinstance(items, dict) else None


def _kind(prop: dict) -> str:
    kind = prop.get("type")
    if isinstance(kind, list):  # ["string", "null"] and the like
        kind = next((k for k in kind if k != "null"), None)
    if kind in ("string", "number", "integer", "boolean", "array"):
        return kind
    if choices(prop) is not None:
        return "string"
    return "any"


def _show(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def describe(schema: Any) -> List[str]:
    """One line per field of a requested schema, for the model to read."""
    lines = []
    required = set(_required(schema))
    for name, prop in _props(schema).items():
        kind = _kind(prop)
        bits = []
        opts = choices(prop)
        multi = _item_choices(prop) if kind == "array" else None
        if opts is not None:
            bits.append("one of " + ", ".join(
                _show(v) + (f" ({label})" if label and label != v else "") for v, label in opts))
        elif multi is not None:
            bits.append("a list of any of " + ", ".join(
                _show(v) + (f" ({label})" if label and label != v else "") for v, label in multi))
        else:
            bits.append({"any": "any value", "array": "a list"}.get(kind, kind))
        if isinstance(prop.get("format"), str):
            bits.append(f"format {prop['format']}")
        for key, word in (("minLength", "at least {} characters"),
                          ("maxLength", "at most {} characters"),
                          ("minimum", "at least {}"), ("maximum", "at most {}"),
                          ("minItems", "at least {} picked"), ("maxItems", "at most {} picked")):
            if isinstance(prop.get(key), (int, float)) and not isinstance(prop.get(key), bool):
                bits.append(word.format(_num(prop[key])))
        bits.append("required" if name in required else "optional")
        if "default" in prop:
            bits.append(f"default {_show(prop['default'])}")
        label = prop.get("title") if isinstance(prop.get("title"), str) else None
        head = f"- {name}" + (f" \"{label}\"" if label and label.lower() != name.lower() else "")
        line = f"{head} ({', '.join(bits)})"
        if isinstance(prop.get("description"), str) and prop["description"].strip():
            line += f": {prop['description'].strip()}"
        lines.append(line)
    return lines


def _num(value: Any) -> Any:
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _parse_content(content: Any) -> Tuple[Optional[dict], Optional[str]]:
    if content is None:
        return {}, None
    if isinstance(content, str):
        text = content.strip()
        if not text:
            return {}, None
        try:
            content = json.loads(text)
        except ValueError:
            return None, "content must be an object with one entry per field, not a string"
    if not isinstance(content, dict):
        return None, "content must be an object with one entry per field"
    return content, None


def check(schema: Any, content: Any) -> Tuple[Optional[dict], List[str]]:
    """Check ``content`` against a requested schema.

    Returns ``(value, [])`` with the cleaned value (types fixed, defaults filled), or
    ``(None, problems)`` with one plain sentence per problem.
    """
    data, problem = _parse_content(content)
    if problem:
        return None, [problem]
    assert data is not None
    props = _props(schema)
    problems: List[str] = []
    out: Dict[str, Any] = {}
    unknown = [k for k in data if k not in props]
    if unknown and props:
        problems.append("unknown field" + ("s " if len(unknown) > 1 else " ")
                        + ", ".join(unknown) + "; the fields are " + ", ".join(props))
    elif unknown:
        problems.append("this question has no fields; send no content")
    for name, prop in props.items():
        if name not in data or data[name] is None:
            if "default" in prop and name not in _required(schema):
                out[name] = prop["default"]
            continue
        value, why = _value(prop, data[name])
        if why:
            problems.append(f"{name}: {why}")
        else:
            out[name] = value
    missing = [r for r in _required(schema) if r in props and r not in out
               and not (r in data and data[r] is not None)]
    if missing:
        problems.append("missing required field" + ("s " if len(missing) > 1 else " ")
                        + ", ".join(missing))
    return (None, problems) if problems else (out, [])


def _value(prop: dict, value: Any) -> Tuple[Any, Optional[str]]:
    kind = _kind(prop)
    if kind == "array":
        return _array(prop, value)
    opts = choices(prop)
    if opts is not None:
        return _choice(opts, value)
    if kind == "string":
        return _string(prop, value)
    if kind in ("number", "integer"):
        return _number(prop, value, kind == "integer")
    if kind == "boolean":
        return _boolean(value)
    return value, None


def _choice(opts: List[Tuple[Any, Optional[str]]], value: Any) -> Tuple[Any, Optional[str]]:
    for v, _ in opts:
        if value == v and type(value) is type(v):
            return v, None
    text = str(value).strip().lower() if isinstance(value, (str, int, float)) else None
    if text is not None:
        for v, label in opts:  # "Pro" for "pro", or the label the user saw
            if str(v).lower() == text or (label and label.strip().lower() == text):
                return v, None
    return None, "must be one of " + ", ".join(_show(v) for v, _ in opts)


def _string(prop: dict, value: Any) -> Tuple[Any, Optional[str]]:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None, "must be text"
    text = value if isinstance(value, str) else _show(_num(value))
    if isinstance(prop.get("minLength"), int) and len(text) < prop["minLength"]:
        return None, f"must be at least {prop['minLength']} characters"
    if isinstance(prop.get("maxLength"), int) and len(text) > prop["maxLength"]:
        return None, f"must be at most {prop['maxLength']} characters"
    pattern = _FORMATS.get(prop.get("format") or "")
    if pattern is not None and not pattern.match(text):
        return None, f"is not a valid {prop['format']}"
    return text, None


def _number(prop: dict, value: Any, integer: bool) -> Tuple[Any, Optional[str]]:
    word = "a whole number" if integer else "a number"
    if isinstance(value, bool):
        return None, f"must be {word}"
    if isinstance(value, str):
        try:
            value = float(value.strip().replace(",", "")) if value.strip() else None
        except ValueError:
            value = None
    if not isinstance(value, (int, float)) or (isinstance(value, float)
                                               and not math.isfinite(value)):
        return None, f"must be {word}"
    if integer:
        if isinstance(value, float) and not value.is_integer():
            return None, f"must be {word}"
        value = int(value)
    elif isinstance(value, float) and value.is_integer():
        value = int(value)
    low, high = prop.get("minimum"), prop.get("maximum")
    if isinstance(low, (int, float)) and not isinstance(low, bool) and value < low:
        return None, f"must be at least {_num(low)}"
    if isinstance(high, (int, float)) and not isinstance(high, bool) and value > high:
        return None, f"must be at most {_num(high)}"
    return value, None


def _boolean(value: Any) -> Tuple[Any, Optional[str]]:
    if isinstance(value, bool):
        return value, None
    text = str(value).strip().lower() if isinstance(value, (str, int)) else ""
    if text in _TRUE:
        return True, None
    if text in _FALSE:
        return False, None
    return None, "must be true or false"


def _array(prop: dict, value: Any) -> Tuple[Any, Optional[str]]:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                value = json.loads(text)
            except ValueError:
                pass
        if isinstance(value, str):
            value = [value]  # one pick sent on its own
    if not isinstance(value, list):
        return None, "must be a list"
    opts = _item_choices(prop)
    picked = []
    for item in value:
        if opts is not None:
            v, why = _choice(opts, item)
            if why:
                return None, f"{_show(item)} {why}"
            item = v
        elif not isinstance(item, str):
            return None, "must be a list of text values"
        if item not in picked:
            picked.append(item)
    if isinstance(prop.get("minItems"), int) and len(picked) < prop["minItems"]:
        return None, f"pick at least {prop['minItems']}"
    if isinstance(prop.get("maxItems"), int) and len(picked) > prop["maxItems"]:
        return None, f"pick at most {prop['maxItems']}"
    return picked, None
