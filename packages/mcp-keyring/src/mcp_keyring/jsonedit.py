"""Rewrite values in a JSON or JSONC file in place, keeping comments and layout.

VS Code ``mcp.json``, Zed ``settings.json`` and other editor configs are JSONC: they may hold
``//`` and ``/* */`` comments and trailing commas, which ``json.dumps`` would throw away.
``rewrite`` parses the text once, keeping where every value starts and ends, then walks the
old and new data side by side and replaces only the values that changed. A key that is new
in an object is added after its last member, on its own line with the same indent. Removed
keys are not supported (``migrate`` never removes any). The caller parses the result again
and checks it equals the new data before writing anything.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple


class JsonEditError(ValueError):
    pass


@dataclass
class Node:
    kind: str                      # object | array | value
    start: int
    end: int
    # object: (key, key start, value node); array: (None, -1, item node)
    members: List[Tuple[Optional[str], int, "Node"]] = field(default_factory=list)


_NUMBER = re.compile(r"-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?")


class _Parser:
    def __init__(self, text: str):
        self.text = text
        self.i = 0

    def fail(self, what: str) -> JsonEditError:
        line = self.text.count("\n", 0, self.i) + 1
        return JsonEditError(f"{what} at line {line}")

    def skip(self) -> None:
        """Skip whitespace and comments."""
        t, n = self.text, len(self.text)
        while self.i < n:
            c = t[self.i]
            if c in " \t\r\n\ufeff":
                self.i += 1
            elif t.startswith("//", self.i):
                j = t.find("\n", self.i)
                self.i = n if j < 0 else j
            elif t.startswith("/*", self.i):
                j = t.find("*/", self.i + 2)
                if j < 0:
                    raise self.fail("unterminated comment")
                self.i = j + 2
            else:
                return

    def string(self) -> str:
        t, start = self.text, self.i
        j = start + 1
        while j < len(t):
            c = t[j]
            if c == "\\":
                j += 2
                continue
            if c == '"':
                self.i = j + 1
                return json.loads(t[start:j + 1])
            if c == "\n":
                break
            j += 1
        raise self.fail("unterminated string")

    def value(self) -> Node:
        self.skip()
        t, start = self.text, self.i
        if start >= len(t):
            raise self.fail("unexpected end of file")
        c = t[start]
        if c == "{":
            return self.container("object", "}")
        if c == "[":
            return self.container("array", "]")
        if c == '"':
            self.string()
            return Node("value", start, self.i)
        for word in ("true", "false", "null"):
            if t.startswith(word, start):
                self.i = start + len(word)
                return Node("value", start, self.i)
        m = _NUMBER.match(t, start)
        if m and m.end() > start:
            self.i = m.end()
            return Node("value", start, self.i)
        raise self.fail(f"unexpected {c!r}")

    def container(self, kind: str, close: str) -> Node:
        node = Node(kind, self.i, -1)
        self.i += 1
        while True:
            self.skip()
            if self.i >= len(self.text):
                raise self.fail(f"missing {close!r}")
            if self.text[self.i] == close:
                self.i += 1
                node.end = self.i
                return node
            if node.members:
                if self.text[self.i] != ",":
                    raise self.fail("expected ','")
                self.i += 1
                self.skip()
                if self.i < len(self.text) and self.text[self.i] == close:
                    continue   # trailing comma
            if kind == "object":
                if self.i >= len(self.text) or self.text[self.i] != '"':
                    raise self.fail("expected a key")
                key_start = self.i
                key = self.string()
                self.skip()
                if self.i >= len(self.text) or self.text[self.i] != ":":
                    raise self.fail("expected ':'")
                self.i += 1
                node.members.append((key, key_start, self.value()))
            else:
                node.members.append((None, -1, self.value()))


def parse(text: str) -> Node:
    p = _Parser(text)
    root = p.value()
    p.skip()
    if p.i != len(text):
        raise p.fail("extra text after the value")
    return root


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _line_indent(text: str, pos: int) -> str:
    line_start = text.rfind("\n", 0, pos) + 1
    m = re.match(r"[ \t]*", text[line_start:pos])
    return m.group(0) if m else ""


def _edits(text: str, node: Node, old: Any, new: Any, out: List[Tuple[int, int, str]]) -> None:
    if old == new:
        return
    if node.kind == "object" and isinstance(old, dict) and isinstance(new, dict):
        missing = [k for k in old if k not in new]
        if missing:
            raise JsonEditError(f"can't remove keys in place: {', '.join(missing)}")
        last = {}
        for key, key_start, child in node.members:
            last[key] = (key_start, child)   # a repeated key: JSON keeps the last one
        added = []
        for key, value in new.items():
            if key in last:
                _edits(text, last[key][1], old[key], value, out)
            else:
                added.append((key, value))
        if added:
            if node.members:
                key_start, child = node.members[-1][1], node.members[-1][2]
                indent = _line_indent(text, key_start)
                same_line = "\n" not in text[node.start:child.end]
                sep = " " if same_line else "\n" + indent
                ins = "".join(f",{sep}{_dump(k)}: {_dump(v)}" for k, v in added)
                out.append((child.end, child.end, ins))
            else:
                ins = ", ".join(f"{_dump(k)}: {_dump(v)}" for k, v in added)
                out.append((node.start + 1, node.start + 1, ins))
        return
    out.append((node.start, node.end, _dump(new)))


def rewrite(text: str, old: Any, new: Any) -> str:
    """``text`` (whose data is ``old``) changed so its data is ``new``, layout kept."""
    root = parse(text)
    edits: List[Tuple[int, int, str]] = []
    _edits(text, root, old, new, edits)
    for start, end, repl in sorted(edits, key=lambda e: e[0], reverse=True):
        text = text[:start] + repl + text[end:]
    return text
