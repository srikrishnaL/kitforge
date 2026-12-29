"""Loosen MCP output schemas and repair tool results so clients stop rejecting them.

MCP SDK clients check every tool result's ``structuredContent`` against the ``outputSchema``
they cached from ``tools/list`` and throw (``-32602: Structured content does not match the
tool's output schema``) on any mismatch, even when the call worked on the server. This module
has the three pieces a proxy needs:

* :func:`relax` turns a strict output schema into one that still describes the data but
  accepts what servers really send: added fields, removed fields, ``null`` values, dates that
  are not quite ``date-time``.
* :func:`problems` lists every way a value breaks a schema, as a strict client would.
* :func:`guard` rewrites one ``tools/call`` result so it matches the (relaxed) schema the client
  holds: values that still don't fit are left out of ``structuredContent``, and the full data
  stays in a text block, so the model loses nothing.

No dependencies: the schema checks are a small JSON Schema subset written for this job.
"""

from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# Keywords whose value is one subschema, a list of them, or a map of them.
_ONE = ("additionalProperties", "items", "contains", "not", "if", "then", "else",
        "propertyNames", "unevaluatedProperties", "unevaluatedItems", "additionalItems")
_LIST = ("allOf", "anyOf", "oneOf", "prefixItems")
_MAP = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")

# Dropped by relax(): each one rejects data that is still useful to the model.
_DROP = ("required", "format", "minProperties", "maxProperties", "dependentRequired",
         "dependencies", "not", "if", "then", "else", "propertyNames")

_FORMATS = {
    "date-time": re.compile(
        r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$"),
    "date": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "time": re.compile(r"^\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})?$"),
    "email": re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
    "uri": re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:\S*$"),
    "uuid": re.compile(r"^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$"),
    "ipv4": re.compile(r"^((25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)$"),
}


# -- relax ----------------------------------------------------------------------------------

def relax(schema: Any, *, nullable: bool = True) -> Any:
    """A copy of ``schema`` that accepts what servers send in practice.

    * objects accept extra properties (``additionalProperties: false`` and
      ``unevaluatedProperties: false`` are removed) and missing ones (``required`` goes);
    * ``format`` goes, since clients check it (``must match format "date-time"``) but the
      model reads the string either way;
    * ``oneOf`` becomes ``anyOf``, so a value matching two branches is not an error;
    * with ``nullable`` (the default) every typed value below the root may also be ``null``;
    * a ``false`` subschema (property forbidden) becomes ``true``.

    Types, enums and ranges stay, so the schema still tells the model what the data is.
    The root keeps ``type: "object"``, which MCP requires of an output schema.
    """
    return _relax(copy.deepcopy(schema), nullable, root=True)


def _relax(s: Any, nullable: bool, root: bool = False) -> Any:
    if s is False:
        return True
    if not isinstance(s, dict):
        return s
    for key in _DROP:
        s.pop(key, None)
    for key in ("additionalProperties", "unevaluatedProperties", "unevaluatedItems",
                "additionalItems"):
        if s.get(key) is False:
            del s[key]
    if "oneOf" in s:
        branches = s.pop("oneOf")
        if "anyOf" in s:  # both: keep the anyOf and require one of the old branches too
            s.setdefault("allOf", []).append({"anyOf": branches})
        else:
            s["anyOf"] = branches
    if nullable and not root:
        _allow_null(s)
    for key in _ONE:
        if key in s:
            s[key] = _relax(s[key], nullable)
    for key in _LIST:
        if isinstance(s.get(key), list):
            s[key] = [_relax(x, nullable) for x in s[key]]
    for key in _MAP:
        if isinstance(s.get(key), dict):
            s[key] = {k: _relax(v, nullable) for k, v in s[key].items()}
    if isinstance(s.get("items"), list):  # draft-07 tuple form
        s["items"] = [_relax(x, nullable) for x in s["items"]]
    return s


def _allow_null(s: Dict[str, Any]) -> None:
    t = s.get("type")
    if isinstance(t, str) and t != "null":
        s["type"] = [t, "null"]
    elif isinstance(t, list) and "null" not in t:
        s["type"] = t + ["null"]
    if isinstance(s.get("enum"), list) and None not in s["enum"]:
        s["enum"] = s["enum"] + [None]
    if "const" in s and s["const"] is not None:
        s["enum"] = [s.pop("const"), None]


# -- checking and repair --------------------------------------------------------------------

@dataclass
class Fit:
    """What :func:`repair` made of a value."""

    value: Any
    problems: List[str] = field(default_factory=list)  # each mismatch found, with its path
    removed: List[str] = field(default_factory=list)   # paths left out of the value

    @property
    def changed(self) -> bool:
        return bool(self.removed)


def problems(value: Any, schema: Any) -> List[str]:
    """Every way ``value`` breaks ``schema``, roughly as an SDK client reports it.

    Paths look like ``/changes/priority`` (``(root)`` for the value itself).
    """
    return repair(value, schema).problems


def repair(value: Any, schema: Any) -> Fit:
    """Fit ``value`` to ``schema`` by leaving out the parts that don't match.

    A property whose value doesn't match is removed from its object (a whole array goes when
    one of its items doesn't match, since dropping items would change what the list says).
    Missing ``required`` properties are reported but can't be made up. When the value itself
    doesn't match the root, the result is ``{}``.
    """
    ctx = _Ctx(schema)
    ok, out = ctx.fit(copy.deepcopy(value), schema, "")
    if not ok:
        ctx.removed.append("(root)")
        out = {}
    return Fit(out, ctx.problems, ctx.removed)


class _Ctx:
    def __init__(self, root: Any) -> None:
        self.root = root
        self.problems: List[str] = []
        self.removed: List[str] = []
        self.depth = 0

    def note(self, path: str, text: str) -> None:
        self.problems.append(f"{path or '(root)'} {text}")

    def resolve(self, ref: str) -> Any:
        if not ref.startswith("#"):
            return True  # remote refs: the client can't resolve them either; don't guess
        node: Any = self.root
        for part in [p for p in ref[1:].split("/") if p]:
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict) and part in node:
                node = node[part]
            elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
                node = node[int(part)]
            else:
                return True
        return node

    def fit(self, value: Any, s: Any, path: str) -> Tuple[bool, Any]:
        if s is True or s is None:
            return True, value
        if s is False:
            self.note(path, "is not allowed")
            return False, value
        if not isinstance(s, dict):
            return True, value
        self.depth += 1
        try:
            if self.depth > 64:  # a $ref loop
                return True, value
            return self._fit(value, s, path)
        finally:
            self.depth -= 1

    def _fit(self, value: Any, s: Dict[str, Any], path: str) -> Tuple[bool, Any]:
        if isinstance(s.get("$ref"), str):
            ok, value = self.fit(value, self.resolve(s["$ref"]), path)
            if not ok:
                return False, value
        for sub in s.get("allOf") or []:
            ok, value = self.fit(value, sub, path)
            if not ok:
                return False, value
        for key in ("anyOf", "oneOf"):
            if isinstance(s.get(key), list) and s[key]:
                ok, value = self._any(value, s[key], path, exactly_one=key == "oneOf")
                if not ok:
                    return False, value
        if "type" in s and not _is_type(value, s["type"]):
            want = s["type"] if isinstance(s["type"], str) else " or ".join(map(str, s["type"]))
            self.note(path, f"must be {want}, got {_type_name(value)}")
            return False, value
        if "enum" in s and isinstance(s["enum"], list) and not any(_eq(value, e) for e in s["enum"]):
            self.note(path, "must be one of the allowed values")
            return False, value
        if "const" in s and not _eq(value, s["const"]):
            self.note(path, "must be the constant value")
            return False, value
        if not self._scalar_rules(value, s, path):
            return False, value
        if isinstance(value, dict):
            return self._object(value, s, path)
        if isinstance(value, list):
            return self._array(value, s, path)
        return True, value

    def _any(self, value: Any, branches: List[Any], path: str,
             exactly_one: bool) -> Tuple[bool, Any]:
        best: Optional[Tuple[int, _Ctx, Any]] = None
        clean = 0
        for branch in branches:
            trial = _Ctx(self.root)
            trial.depth = self.depth
            ok, out = trial.fit(copy.deepcopy(value), branch, path)
            if not ok:
                continue
            if not trial.problems:
                clean += 1
            cost = len(trial.problems)
            if best is None or cost < best[0]:
                best = (cost, trial, out)
        if best is None:
            self.note(path, "must match a schema in anyOf" if not exactly_one
                      else "must match exactly one schema in oneOf")
            return False, value
        if exactly_one and clean > 1:
            self.note(path, "must match exactly one schema in oneOf, matches several")
        _, trial, out = best
        self.problems += trial.problems
        self.removed += trial.removed
        return True, out

    def _scalar_rules(self, v: Any, s: Dict[str, Any], path: str) -> bool:
        if _is_number(v):
            for key, bad in (("minimum", lambda b: v < b), ("maximum", lambda b: v > b),
                             ("exclusiveMinimum", lambda b: v <= b),
                             ("exclusiveMaximum", lambda b: v >= b)):
                bound = s.get(key)
                if _is_number(bound) and bad(bound):
                    self.note(path, f"must satisfy {key} {bound}")
                    return False
            step = s.get("multipleOf")
            if _is_number(step) and step > 0:
                q = v / step
                if not math.isfinite(q) or abs(q - round(q)) > 1e-9:
                    self.note(path, f"must be a multiple of {step}")
                    return False
        if isinstance(v, str):
            if isinstance(s.get("minLength"), int) and len(v) < s["minLength"]:
                self.note(path, f"must have at least {s['minLength']} characters")
                return False
            if isinstance(s.get("maxLength"), int) and len(v) > s["maxLength"]:
                self.note(path, f"must have at most {s['maxLength']} characters")
                return False
            if isinstance(s.get("pattern"), str):
                try:
                    if not re.search(s["pattern"], v):
                        self.note(path, f'must match pattern "{s["pattern"]}"')
                        return False
                except re.error:
                    pass  # a pattern Python can't read (\p{L}...): don't judge by it
            fmt = _FORMATS.get(s.get("format", ""))
            if fmt is not None and not fmt.match(v):
                self.note(path, f'must match format "{s["format"]}"')
                return False
        if isinstance(v, list):
            if isinstance(s.get("minItems"), int) and len(v) < s["minItems"]:
                self.note(path, f"must have at least {s['minItems']} items")
                return False
            if isinstance(s.get("maxItems"), int) and len(v) > s["maxItems"]:
                self.note(path, f"must have at most {s['maxItems']} items")
                return False
            if s.get("uniqueItems") is True:
                seen = [json.dumps(x, sort_keys=True) for x in v]
                if len(set(seen)) != len(seen):
                    self.note(path, "must have unique items")
                    return False
        return True

    def _object(self, obj: Dict[str, Any], s: Dict[str, Any], path: str) -> Tuple[bool, Any]:
        props = s.get("properties") if isinstance(s.get("properties"), dict) else {}
        patterns = s.get("patternProperties") if isinstance(s.get("patternProperties"), dict) else {}
        extra = s.get("additionalProperties", True)
        for name in [k for k in s.get("required") or [] if isinstance(k, str)]:
            if name not in obj:
                self.note(path, f"must have required property '{name}'")
        for key in list(obj):
            sub = f"{path}/{_escape(key)}"
            matched = False
            if key in props:
                matched = True
                if not self._keep(obj, key, props[key], sub):
                    continue
            for pat, ps in patterns.items():
                try:
                    hit = re.search(pat, key)
                except re.error:
                    hit = None
                if hit:
                    matched = True
                    if not self._keep(obj, key, ps, sub):
                        break
            if key not in obj or matched:
                continue
            if extra is False:
                self.note(path, f"must NOT have additional properties ('{key}')")
                del obj[key]
                self.removed.append(sub)
            elif isinstance(extra, dict):
                self._keep(obj, key, extra, sub)
        low, high = s.get("minProperties"), s.get("maxProperties")
        if isinstance(low, int) and len(obj) < low:
            self.note(path, f"must have at least {low} properties")
        if isinstance(high, int) and len(obj) > high:
            self.note(path, f"must have at most {high} properties")
        return True, obj

    def _keep(self, obj: Dict[str, Any], key: str, sub_schema: Any, sub: str) -> bool:
        ok, obj[key] = self.fit(obj[key], sub_schema, sub)
        if not ok:
            del obj[key]
            self.removed.append(sub)
        return ok

    def _array(self, arr: List[Any], s: Dict[str, Any], path: str) -> Tuple[bool, Any]:
        prefix = s.get("prefixItems")
        if not isinstance(prefix, list) and isinstance(s.get("items"), list):
            prefix = s["items"]  # draft-07 tuple form
            rest = s.get("additionalItems", True)
        else:
            rest = s.get("items", True) if not isinstance(s.get("items"), list) else True
        prefix = prefix if isinstance(prefix, list) else []
        for i, item in enumerate(arr):
            sub_schema = prefix[i] if i < len(prefix) else rest
            ok, arr[i] = self.fit(item, sub_schema, f"{path}/{i}")
            if not ok:
                return False, arr
        return True, arr


def _escape(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _type_name(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "array"
    return "object"


def _is_type(v: Any, t: Any) -> bool:
    if isinstance(t, list):
        return any(_is_type(v, x) for x in t)
    if t == "integer":
        return _is_number(v) and float(v).is_integer()
    if t == "number":
        return _is_number(v)
    return _type_name(v) == t if isinstance(t, str) else True


def _eq(a: Any, b: Any) -> bool:
    if _is_number(a) and _is_number(b):
        return a == b
    if type(a) is not type(b) and not (_is_number(a) and _is_number(b)):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_eq(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_eq(x, y) for x, y in zip(a, b))
    return a == b


# -- tool results ---------------------------------------------------------------------------

@dataclass
class Guarded:
    """What :func:`guard` did to one ``tools/call`` result."""

    result: Any
    changes: List[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.changes)


def guard(result: Any, schema: Optional[Dict[str, Any]]) -> Guarded:
    """Make one ``tools/call`` result acceptable to a client holding ``schema``.

    ``schema`` is the output schema the client got (pass the relaxed one when a proxy relaxed
    the listing; ``None`` when the tool has none).

    * Error results (``isError: true``) lose ``structuredContent``: clients built on the
      TypeScript SDK 1.x check it against the success schema and throw, so the model never sees
      the error. Its JSON goes into a text block unless one already says the same.
    * A result with no ``structuredContent`` for a tool that has a schema gets one: the JSON of
      its text block when that is an object, otherwise ``{}``.
    * Values that don't fit the schema are left out of ``structuredContent``, and the complete
      data is kept as a text block.

    Results for other kinds of answer (``resultType`` other than ``complete``) are left alone.
    """
    if not isinstance(result, dict):
        return Guarded(result)
    if result.get("resultType") not in (None, "complete"):
        return Guarded(result)
    has = "structuredContent" in result and result["structuredContent"] is not None
    if result.get("isError") is True:
        if "structuredContent" not in result:
            return Guarded(result)
        out = dict(result)
        data = out.pop("structuredContent")
        changes = ["isError result: removed structuredContent"]
        if data is not None and _add_text(out, data):
            changes[0] += ", its JSON is now a text block"
        return Guarded(out, changes)
    if not isinstance(schema, dict):
        return Guarded(result)
    if not has:
        out = dict(result)
        parsed = _json_text(result)
        if isinstance(parsed, dict):
            fit = repair(parsed, schema)
            out["structuredContent"] = fit.value
            note = "no structuredContent: added it from the JSON text block"
            if fit.removed:
                note += f" (left out {', '.join(fit.removed)})"
        else:
            out["structuredContent"] = {}
            note = "no structuredContent: added {} (the text block has the data)"
        return Guarded(out, [note])
    fit = repair(result["structuredContent"], schema)
    if not fit.changed:
        return Guarded(result)
    out = dict(result)
    original = result["structuredContent"]
    out["structuredContent"] = fit.value
    note = f"structuredContent: left out {', '.join(fit.removed)} ({'; '.join(fit.problems[:3])})"
    if _add_text(out, original):
        note += "; full JSON kept as a text block"
    return Guarded(out, [note])


def _texts(result: Dict[str, Any]) -> List[str]:
    content = result.get("content")
    if not isinstance(content, list):
        return []
    return [c["text"] for c in content
            if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str)]


def _json_text(result: Dict[str, Any]) -> Any:
    for text in _texts(result):
        try:
            return json.loads(text)
        except ValueError:
            continue
    return None


def _add_text(result: Dict[str, Any], data: Any) -> bool:
    """Add ``data`` as a JSON text block unless a text block already holds it."""
    for text in _texts(result):
        try:
            parsed = json.loads(text)
        except ValueError:
            continue
        if _eq(parsed, data) or (isinstance(parsed, dict) and list(parsed) == ["result"]
                                 and _eq(parsed["result"], data)):
            return False
    content = result.get("content")
    content = list(content) if isinstance(content, list) else []
    content.append({"type": "text", "text": json.dumps(data, ensure_ascii=False)})
    result["content"] = content
    return True
