"""Rules that change which tools an MCP server shows and how they look to the model.

An :class:`Overrides` holds the rules. :meth:`Overrides.tools` applies them to a
``tools/list`` page (hide, rename, rewrite descriptions and parameters), and
:meth:`Overrides.call` maps a ``tools/call`` back to the server's own tool name and
arguments. Both are pure functions of the rules, so the proxy only has to route messages.

A rules file (JSON) looks like this::

    {
      "hide": ["delete_*", "admin_*"],
      "only": [],
      "prefix": "",
      "max_description": 1200,
      "tools": {
        "search_issues": {
          "name": "find_issues",
          "description": "Search issues in the acme/web repository.",
          "append": "Use at most 20 results.",
          "title": "Find issues",
          "annotations": {"readOnlyHint": true},
          "params": {"query": {"description": "GitHub search syntax"}},
          "fixed": {"owner": "acme", "repo": "web"},
          "defaults": {"per_page": 20}
        },
        "*": {"append": "Ask before changing anything."}
      }
    }

``tools`` keys may be glob patterns (``*``, ``?``, ``[...]``); every rule whose key matches
the server's tool name applies, patterns first (in file order), then the exact name.
"""

from __future__ import annotations

import copy
import fnmatch
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

__all__ = ["Overrides", "RulesError", "Rule", "estimate_tokens", "shorten"]

RULE_KEYS = ("name", "title", "description", "append", "annotations", "params", "fixed",
             "defaults", "hide")
TOP_KEYS = ("hide", "only", "prefix", "max_description", "read_only", "tools")
# What MCP clients accept in a tool name (SEP-986): letters, digits, _ - . and / , 1-128.
NAME_RE = re.compile(r"^[A-Za-z0-9_./-]{1,128}$")


class RulesError(ValueError):
    """The rules are not valid; the message says which key and why."""


def _is_pattern(key: str) -> bool:
    return any(ch in key for ch in "*?[")


def _strings(value: Any, where: str) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
        return list(value)
    raise RulesError(f"{where} must be a string or a list of strings")


class Rule:
    """The changes for one tool (or one pattern of tool names)."""

    def __init__(self, key: str, spec: Mapping[str, Any]) -> None:
        where = f"tools[{key!r}]"
        if not isinstance(spec, Mapping):
            raise RulesError(f"{where} must be an object")
        unknown = sorted(set(spec) - set(RULE_KEYS))
        if unknown:
            raise RulesError(f"{where}: unknown key {unknown[0]!r} "
                             f"(use {', '.join(RULE_KEYS)})")
        self.key = key
        self.pattern = _is_pattern(key)
        self.name: Optional[str] = spec.get("name")
        if self.name is not None:
            if self.pattern:
                raise RulesError(f"{where}: a pattern can't rename tools; use prefix")
            if not isinstance(self.name, str) or not NAME_RE.match(self.name):
                raise RulesError(f"{where}.name must be 1-128 letters, digits, _ - . or /")
        for text in ("title", "description", "append"):
            if spec.get(text) is not None and not isinstance(spec[text], str):
                raise RulesError(f"{where}.{text} must be a string")
        self.title: Optional[str] = spec.get("title")
        self.description: Optional[str] = spec.get("description")
        self.append: Optional[str] = spec.get("append")
        self.hide = bool(spec.get("hide", False))
        self.annotations: Dict[str, Any] = self._object(spec, "annotations", where)
        self.params: Dict[str, Any] = self._object(spec, "params", where)
        for arg, change in self.params.items():
            if change is not None and not isinstance(change, Mapping):
                raise RulesError(f"{where}.params[{arg!r}] must be an object or null")
        self.fixed: Dict[str, Any] = self._object(spec, "fixed", where)
        self.defaults: Dict[str, Any] = self._object(spec, "defaults", where)
        both = sorted(set(self.fixed) & set(self.defaults))
        if both:
            raise RulesError(f"{where}: {both[0]!r} is in both fixed and defaults")

    @staticmethod
    def _object(spec: Mapping[str, Any], key: str, where: str) -> Dict[str, Any]:
        value = spec.get(key)
        if value is None:
            return {}
        if not isinstance(value, Mapping):
            raise RulesError(f"{where}.{key} must be an object")
        return dict(value)

    def matches(self, name: str) -> bool:
        return fnmatch.fnmatchcase(name, self.key) if self.pattern else name == self.key


class Overrides:
    """Which tools the client sees, under which names, with which descriptions and parameters.

    ``only``/``hide`` take glob patterns matched against the server's tool names; ``hide``
    wins. ``prefix`` is put in front of every name a rule does not set. ``max_description``
    shortens server descriptions longer than that many characters (at a sentence or word
    end); descriptions a rule sets are never shortened. ``read_only`` hides every tool whose
    annotations (after the rules) don't say ``readOnlyHint: true``, and refuses calls to any
    tool not listed as read-only.
    """

    def __init__(self, *, only: Iterable[str] = (), hide: Iterable[str] = (), prefix: str = "",
                 max_description: Optional[int] = None, read_only: bool = False,
                 tools: Optional[Mapping[str, Mapping[str, Any]]] = None) -> None:
        self.only = _strings(list(only), "only")
        self.hide = _strings(list(hide), "hide")
        if not isinstance(prefix, str) or (prefix and not NAME_RE.match(prefix)):
            raise RulesError("prefix may only use letters, digits, _ - . and /")
        self.prefix = prefix
        if max_description is not None and (
                isinstance(max_description, bool) or not isinstance(max_description, int)
                or max_description < 20):
            raise RulesError("max_description must be a whole number of at least 20")
        self.max_description = max_description
        self.read_only = bool(read_only)
        self._read_only_ok: set = set()  # server names listed with readOnlyHint true
        if tools is not None and not isinstance(tools, Mapping):
            raise RulesError("tools must be an object keyed by tool name or pattern")
        self.rules: List[Rule] = [Rule(k, v) for k, v in (tools or {}).items()]
        self._patterns = [r for r in self.rules if r.pattern]
        self._exact = {r.key: r for r in self.rules if not r.pattern}
        self._renamed = {r.name: r.key for r in self._exact.values() if r.name}
        if len(self._renamed) != sum(1 for r in self._exact.values() if r.name):
            raise RulesError("two tools are renamed to the same name")
        # The names the client used in the last listing -> the server's names.
        self._listed: Dict[str, str] = {}

    # -- building ---------------------------------------------------------------------

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Overrides":
        if not isinstance(data, Mapping):
            raise RulesError("the rules must be a JSON object")
        unknown = sorted(set(data) - set(TOP_KEYS) - {"$schema", "//"})
        if unknown:
            raise RulesError(f"unknown key {unknown[0]!r} (use {', '.join(TOP_KEYS)})")
        return cls(only=_strings(data.get("only"), "only"),
                   hide=_strings(data.get("hide"), "hide"),
                   prefix=data.get("prefix") or "",
                   max_description=data.get("max_description"),
                   read_only=bool(data.get("read_only", False)),
                   tools=data.get("tools"))

    @classmethod
    def from_file(cls, path: Union[str, Path]) -> "Overrides":
        text = Path(path).read_text(encoding="utf-8")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise RulesError(f"{path} is not valid JSON: {exc}") from None
        return cls.from_dict(data)

    def merged(self, other: "Overrides") -> "Overrides":
        """These rules with ``other``'s added on top (command-line flags over a file)."""
        tools: Dict[str, Dict[str, Any]] = {}
        for rule in self.rules + other.rules:
            spec = tools.setdefault(rule.key, {})
            for key in RULE_KEYS:
                value = getattr(rule, key)
                if key == "hide":
                    if value:
                        spec["hide"] = True
                elif isinstance(value, dict):
                    if value:
                        spec[key] = dict(spec.get(key, {}), **value)
                elif value is not None:
                    spec[key] = value
        return Overrides(only=self.only + other.only, hide=self.hide + other.hide,
                         prefix=other.prefix or self.prefix,
                         max_description=(other.max_description if other.max_description
                                          is not None else self.max_description),
                         read_only=self.read_only or other.read_only, tools=tools)

    # -- names ------------------------------------------------------------------------

    def rules_for(self, name: str) -> List[Rule]:
        found = [r for r in self._patterns if r.matches(name)]
        if name in self._exact:
            found.append(self._exact[name])
        return found

    def visible(self, name: str) -> bool:
        """Whether the server's tool ``name`` is shown to the client."""
        if self.only and not any(fnmatch.fnmatchcase(name, p) for p in self.only):
            return False
        if any(fnmatch.fnmatchcase(name, p) for p in self.hide):
            return False
        return not any(r.hide for r in self.rules_for(name))

    def public_name(self, name: str) -> str:
        """The name the client sees for the server's tool ``name``."""
        rule = self._exact.get(name)
        if rule is not None and rule.name:
            return rule.name
        return self.prefix + name

    def server_name(self, public: str) -> str:
        """The server's name for a tool the client calls ``public``."""
        if public in self._listed:
            return self._listed[public]
        if public in self._renamed:
            return self._renamed[public]
        if self.prefix and public.startswith(self.prefix):
            return public[len(self.prefix):]
        return public

    # -- tools/list -------------------------------------------------------------------

    def tools(self, tools: Sequence[Any], *, first_page: bool = True,
              warn: Any = None) -> List[Any]:
        """The tools the client sees instead of ``tools`` (one ``tools/list`` page).

        ``first_page`` starts a new listing (the name map is rebuilt); later pages add to it.
        ``warn`` is called with a message when two tools end up with the same name (the
        later one is left out, as clients reject duplicate names).
        """
        if first_page:
            self._listed = {}
            self._read_only_ok = set()
        out: List[Any] = []
        for tool in tools:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                out.append(tool)
                continue
            if not self.visible(tool["name"]):
                continue
            new = self.tool(tool)
            if self.read_only:
                notes = new.get("annotations")
                if not (isinstance(notes, Mapping) and notes.get("readOnlyHint") is True):
                    self._read_only_ok.discard(tool["name"])
                    continue
                self._read_only_ok.add(tool["name"])
            public = new["name"]
            if public in self._listed and self._listed[public] != tool["name"]:
                if warn:
                    warn(f"{tool['name']!r} would be listed as {public!r}, which "
                         f"{self._listed[public]!r} already uses; left out")
                continue
            self._listed[public] = tool["name"]
            out.append(new)
        return out

    def tool(self, tool: Mapping[str, Any]) -> Dict[str, Any]:
        """One tool definition with every matching rule applied (visibility not checked)."""
        name = tool["name"]
        new = dict(tool)
        description = tool.get("description")
        if isinstance(description, str) and self.max_description:
            description = shorten(description, self.max_description)
        set_by_rule = False
        annotations: Optional[Dict[str, Any]] = None
        schema: Any = tool.get("inputSchema")
        schema_copied = False
        for rule in self.rules_for(name):
            if rule.description is not None:
                description, set_by_rule = rule.description, True
            if rule.append:
                description = (f"{description.rstrip()}\n\n{rule.append}"
                               if isinstance(description, str) and description.strip()
                               else rule.append)
            if rule.title is not None:
                new["title"] = rule.title
            if rule.annotations:
                if annotations is None:
                    base = tool.get("annotations")
                    annotations = dict(base) if isinstance(base, Mapping) else {}
                for key, value in rule.annotations.items():
                    if value is None:
                        annotations.pop(key, None)
                    else:
                        annotations[key] = value
            if (rule.params or rule.fixed or rule.defaults) and isinstance(schema, Mapping):
                if not schema_copied:
                    schema, schema_copied = copy.deepcopy(dict(schema)), True
                _change_schema(schema, rule)
        if description is not None or set_by_rule:
            new["description"] = description
        if annotations is not None:
            if annotations:
                new["annotations"] = annotations
            else:
                new.pop("annotations", None)
        if schema_copied:
            new["inputSchema"] = schema
        new["name"] = self.public_name(name)
        return new

    # -- tools/call -------------------------------------------------------------------

    def call(self, params: Mapping[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        """``tools/call`` params for the server, and notes on what was changed.

        Raises ``LookupError`` when the tool is hidden, so the caller can answer
        "Unknown tool" itself; the server never sees calls to hidden tools.
        """
        public = params.get("name")
        if not isinstance(public, str):
            return dict(params), []
        name = self.server_name(public)
        if not self.visible(name) or (self.read_only and name not in self._read_only_ok):
            raise LookupError(name)
        notes: List[str] = []
        new = dict(params, name=name)
        rules = self.rules_for(name)
        fixed: Dict[str, Any] = {}
        defaults: Dict[str, Any] = {}
        for rule in rules:
            fixed.update(rule.fixed)
            defaults.update(rule.defaults)
        if fixed or defaults:
            args = params.get("arguments")
            args = dict(args) if isinstance(args, Mapping) else {}
            for key, value in fixed.items():
                if key in args and args[key] != value:
                    notes.append(f"{public}: {key} is fixed to {json.dumps(value)}; "
                                 f"ignored {json.dumps(args[key])}")
                args[key] = value
            for key, value in defaults.items():
                if key not in args or args[key] is None:
                    args[key] = value
            new["arguments"] = args
        return new, notes


def _change_schema(schema: Dict[str, Any], rule: Rule) -> None:
    props = schema.get("properties")
    if not isinstance(props, dict):
        props = {}
        if rule.params or rule.defaults:
            schema["properties"] = props
    required = schema.get("required")
    required = list(required) if isinstance(required, list) else None
    for arg, change in rule.params.items():
        if change is None:
            props.pop(arg, None)
            if required is not None and arg in required:
                required.remove(arg)
            continue
        prop = props.get(arg)
        prop = dict(prop) if isinstance(prop, Mapping) else {}
        for key, value in change.items():
            if value is None:
                prop.pop(key, None)
            else:
                prop[key] = value
        props[arg] = prop
    for arg in rule.fixed:
        props.pop(arg, None)
        if required is not None and arg in required:
            required.remove(arg)
    for arg, value in rule.defaults.items():
        prop = props.get(arg)
        props[arg] = dict(prop if isinstance(prop, Mapping) else {}, default=value)
        if required is not None and arg in required:
            required.remove(arg)
    if required is not None:
        if required:
            schema["required"] = required
        else:
            schema.pop("required", None)


_SENTENCE_END = re.compile(r"[.!?](?=\s)|\n")


def shorten(text: str, limit: int) -> str:
    """``text`` cut to at most ``limit`` characters, at the last sentence end (or word end)
    that fits, with an ellipsis when something was cut."""
    if len(text) <= limit:
        return text
    room = text[: limit - 1]
    cut = -1
    for match in _SENTENCE_END.finditer(room):
        cut = match.end()
    if cut < limit // 2:  # no sentence end late enough: cut at a word instead
        space = room.rfind(" ")
        cut = space if space >= limit // 2 else len(room)
    return room[:cut].rstrip() + "…"


def estimate_tokens(tools: Sequence[Any]) -> int:
    """A rough token count for a tool list as clients send it to the model (4 chars each)."""
    text = json.dumps(list(tools), ensure_ascii=False, separators=(",", ":"))
    return (len(text) + 3) // 4
