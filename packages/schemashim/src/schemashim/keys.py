"""Property names the Anthropic API accepts, and mapping the model's arguments back.

Anthropic (Claude, Claude Code, Claude Desktop, and Bedrock/Vertex for Claude) rejects a tool
whose ``input_schema`` has a property name outside ``^[a-zA-Z0-9_.-]{1,64}$``, and one such
tool fails every request in the session with ``Property keys should match pattern``. OpenAPI
generated servers often have names like ``accounts[]``, ``<from>``, ``$filter`` or
``@odata.type``. :func:`fix_keys` renames them and :meth:`KeyShim.restore` turns the model's
arguments back into the names the tool expects.
"""

from __future__ import annotations

import copy
import hashlib
import re
from typing import Any, Dict, List, Tuple

MAX_KEY = 64
KEY_PATTERN = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")
_BAD = re.compile(r"[^a-zA-Z0-9_.-]+")
_DIGEST_LEN = 8
# Twilio-style range filters (StartTime<, StartTime>=): keep the comparison in the name
_COMPARE = re.compile(r"(?<=[A-Za-z0-9_.-])(<=|>=|<|>)\Z")
_COMPARE_NAMES = {"<": "_lt", "<=": "_lte", ">": "_gt", ">=": "_gte"}
# keywords whose value is one subschema, or a list or dict of subschemas
_ONE = ("items", "additionalProperties", "not", "contains", "propertyNames",
        "unevaluatedProperties", "unevaluatedItems", "if", "then", "else")
_MANY = ("anyOf", "oneOf", "allOf", "prefixItems")
_DICT = ("$defs", "definitions", "patternProperties", "dependentSchemas")


def _digest(name: str) -> str:
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:_DIGEST_LEN]


def key_name(key: str) -> str:
    """``key`` changed only as much as the pattern needs, the same way every time.

    Runs of rejected characters become one ``_`` (leading and trailing ones are dropped:
    ``$filter`` -> ``filter``, ``accounts[]`` -> ``accounts``, ``<from>`` -> ``from``). A
    trailing comparison keeps its meaning: ``StartTime<`` -> ``StartTime_lt``,
    ``DateCreated>=`` -> ``DateCreated_gte``. Keys
    longer than 64 characters keep their start plus a short hash of the original, and keys
    with nothing left become ``key_<hash>``.
    """
    if KEY_PATTERN.match(key):
        return key
    m = _COMPARE.search(key)
    if m and not set(key[: m.start()]) & {"<", ">"}:  # not a bracketed <from>
        out = key[: m.start()] + _COMPARE_NAMES[m.group(1)]
    else:
        out = key
    out = _BAD.sub("_", out).strip("_")
    if not out:
        return "key_" + _digest(key)
    if len(out) > MAX_KEY:
        out = out[: MAX_KEY - _DIGEST_LEN - 1].rstrip("_") + "_" + _digest(key)
    return out


def rename_map(properties: Dict[str, Any]) -> Dict[str, str]:
    """``{new name: original}`` for the keys of one ``properties`` object that must change.

    Keys that are already valid keep their names and are claimed first, so a renamed key never
    takes the name of a real one; two keys that would clean to the same name get different
    hashes.
    """
    taken = {k for k in properties if KEY_PATTERN.match(k)}
    out: Dict[str, str] = {}
    for key in properties:
        if key in taken:
            continue
        new = key_name(key)
        if new in taken:
            base = new[: MAX_KEY - _DIGEST_LEN - 1].rstrip("_")
            new = f"{base}_{_digest(key)}"
            n = 2
            while new in taken:
                new = f"{base}_{_digest(key + '#' + str(n))}"
                n += 1
        taken.add(new)
        out[new] = key
    return out


class KeyShim:
    """The schema with every property name valid, and how to map arguments back."""

    def __init__(self, original: Any, schema: Any, renamed: List[Tuple[str, str]]) -> None:
        self.original = original
        self.schema = schema
        #: (path of the property in the original schema, its new name), in schema order
        self.renamed = renamed

    @property
    def ok(self) -> bool:
        """True when no property had to be renamed."""
        return not self.renamed

    def restore(self, args: Any) -> Any:
        """Return ``args`` with the renamed properties under their original names again."""
        if self.ok:
            return args
        return _restore(args, self.original, self.original, ())


def fix_keys(schema: Any) -> KeyShim:
    """Rename every property whose name Anthropic's tool ``input_schema`` rejects.

    Properties are renamed at any depth: nested objects, array ``items``, ``anyOf`` branches
    and ``$defs``. ``required`` lists follow the new names. The original is not changed.
    """
    renamed: List[Tuple[str, str]] = []
    if not isinstance(schema, dict):
        return KeyShim(schema, schema, renamed)
    out = copy.deepcopy(schema)
    _fix(out, "", renamed)
    if not renamed:
        return KeyShim(schema, schema, renamed)
    return KeyShim(schema, out, renamed)


def check_keys(schema: Any) -> List[str]:
    """Paths of the property names Anthropic would reject; empty when the schema is fine."""
    return [path for path, _ in fix_keys(schema).renamed]


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _fix(s: Dict[str, Any], path: str, renamed: List[Tuple[str, str]]) -> None:
    props = s.get("properties")
    if isinstance(props, dict):
        back = rename_map(props)
        if back:
            new_of = {old: new for new, old in back.items()}
            s["properties"] = {new_of.get(k, k): v for k, v in props.items()}
            for new, old in back.items():
                renamed.append((_join(path, old), new))
            if isinstance(s.get("required"), list):
                s["required"] = [new_of.get(k, k) if isinstance(k, str) else k
                                 for k in s["required"]]
        for key, sub in s["properties"].items():
            if isinstance(sub, dict):
                _fix(sub, _join(path, key), renamed)
    for kw in _ONE:
        if isinstance(s.get(kw), dict):
            _fix(s[kw], _join(path, "[]" if kw == "items" else kw), renamed)
    for kw in _MANY:
        if isinstance(s.get(kw), list):
            for i, sub in enumerate(s[kw]):
                if isinstance(sub, dict):
                    _fix(sub, _join(path, f"{kw}[{i}]"), renamed)
    for kw in _DICT:
        if isinstance(s.get(kw), dict):
            for name, sub in s[kw].items():
                if isinstance(sub, dict):
                    _fix(sub, _join(path, f"{kw}.{name}"), renamed)


def _resolve(s: Any, root: Any, seen: Tuple[str, ...]) -> Tuple[Any, Tuple[str, ...]]:
    """Follow local ``$ref``s; a reference already on the way here stops the walk."""
    while isinstance(s, dict) and isinstance(s.get("$ref"), str):
        ref = s["$ref"]
        if not ref.startswith("#/") or ref in seen:
            return s, seen
        seen = seen + (ref,)
        target: Any = root
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if not isinstance(target, dict) or part not in target:
                return {}, seen
            target = target[part]
        # siblings of $ref (2020-12) still apply; the reference wins on a clash
        extra = {k: v for k, v in s.items() if k != "$ref"}
        s = dict(extra, **target) if extra and isinstance(target, dict) else target
    return s, seen


def _restore(value: Any, s: Any, root: Any, seen: Tuple[str, ...]) -> Any:
    s, seen = _resolve(s, root, seen)
    if not isinstance(s, dict):
        return value
    for kw in ("anyOf", "oneOf", "allOf"):
        if isinstance(s.get(kw), list):
            for sub in s[kw]:
                value = _restore(value, sub, root, seen)
    if isinstance(value, dict):
        props = s.get("properties") if isinstance(s.get("properties"), dict) else {}
        back = rename_map(props)
        out = {}
        for key, item in value.items():
            orig = back.get(key, key)
            sub = props.get(orig)
            if sub is None and isinstance(s.get("additionalProperties"), dict):
                sub = s["additionalProperties"]
            out[orig] = _restore(item, sub, root, ()) if sub is not None else item
        return out
    if isinstance(value, list):
        prefix = s.get("prefixItems") if isinstance(s.get("prefixItems"), list) else []
        items = s.get("items")
        out_list = []
        for i, item in enumerate(value):
            sub = prefix[i] if i < len(prefix) else items
            if isinstance(sub, list):  # draft-07 tuple form
                sub = sub[i] if i < len(sub) else s.get("additionalItems")
            out_list.append(_restore(item, sub, root, ()) if isinstance(sub, dict) else item)
        return out_list
    return value
