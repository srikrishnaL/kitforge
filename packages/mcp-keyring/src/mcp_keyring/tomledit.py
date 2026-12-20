"""Rewrite the MCP servers of a Codex ``config.toml`` in place, keeping everything else.

Codex keeps model settings, profiles, comments and MCP servers in one hand-edited file, so
``migrate`` must not regenerate it. Instead this module finds where each key's value sits in
the text and replaces only the values that changed (``command``, ``args`` and the secret
``env`` entries of the migrated servers). Comments, ordering, blank lines and every other
table stay as they were. The caller re-parses the result and checks it equals the planned
data before writing anything.
"""

import json
import re
from typing import Any, Dict, List, Optional, Tuple

BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")

# (full key path, value start, value end, how many path parts the [table] header gave)
Statement = Tuple[Tuple[str, ...], int, int, int]


class TomlEditError(ValueError):
    pass


def toml_str(s: str) -> str:
    # A JSON string literal is a valid TOML basic string (same escapes; \uXXXX for the rest).
    return json.dumps(s, ensure_ascii=False).replace("\x7f", "\\u007f")   # TOML bans raw DEL


def toml_key(k: str) -> str:
    return k if BARE_KEY.fullmatch(k) else toml_str(k)


def toml_value(v: Any) -> str:
    if isinstance(v, str):
        return toml_str(v)
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        if not v:
            return "{}"
        return "{ " + ", ".join(f"{toml_key(str(k))} = {toml_value(x)}" for k, x in v.items()) + " }"
    raise TomlEditError(f"can't write a {type(v).__name__} value")


def _skip_string(text: str, i: int) -> int:
    """``text[i]`` opens a string; return the index just past its end."""
    for quote in ('"""', "'''"):
        if text.startswith(quote, i):
            j = i + 3
            while True:
                k = text.find(quote, j)
                if k < 0:
                    raise TomlEditError("unterminated multi-line string")
                if quote == '"""' and _escaped(text, k):
                    j = k + 1
                    continue
                k += 3
                while text.startswith(quote[0], k):   # up to two quotes may end the content
                    k += 1
                return k
    q = text[i]
    j = i + 1
    while j < len(text):
        c = text[j]
        if c == "\n":
            break
        if q == '"' and c == "\\":
            j += 2
            continue
        if c == q:
            return j + 1
        j += 1
    raise TomlEditError("unterminated string")


def _escaped(text: str, k: int) -> bool:
    n = 0
    while k - 1 - n >= 0 and text[k - 1 - n] == "\\":
        n += 1
    return n % 2 == 1


def _value_end(text: str, i: int) -> int:
    """Index just past the value starting at ``text[i]``."""
    c = text[i]
    if c in "\"'":
        return _skip_string(text, i)
    if c in "[{":
        depth = 0
        j = i
        while j < len(text):
            c = text[j]
            if c in "\"'":
                j = _skip_string(text, j)
                continue
            if c == "#":
                nl = text.find("\n", j)
                j = len(text) if nl < 0 else nl
                continue
            if c in "[{":
                depth += 1
            elif c in "]}":
                depth -= 1
                if depth == 0:
                    return j + 1
            j += 1
        raise TomlEditError("unterminated array or inline table")
    m = re.compile(r"[^\s#,\]}]+").match(text, i)   # numbers, booleans, dates
    if not m:
        raise TomlEditError(f"can't read the value at offset {i}")
    j = m.end()
    m2 = re.compile(r"[ T]\d\d:\d\d[^\s#,\]}]*").match(text, j)   # "1979-05-27 07:32:00"
    return m2.end() if m2 else j


def _parse_key(text: str, i: int, stop: str) -> Tuple[Tuple[str, ...], int]:
    """Parse a dotted key from ``text[i]`` up to the ``stop`` character; return (parts, index of stop)."""
    parts: List[str] = []
    n = len(text)
    while True:
        while i < n and text[i] in " \t":
            i += 1
        if i < n and text[i] in "\"'":
            end = _skip_string(text, i)
            raw = text[i:end]
            parts.append(json.loads(raw) if raw[0] == '"' else raw[1:-1])
            i = end
        else:
            m = BARE_KEY.match(text, i)
            if not m:
                raise TomlEditError(f"can't read a key at offset {i}")
            parts.append(m.group())
            i = m.end()
        while i < n and text[i] in " \t":
            i += 1
        if i < n and text[i] == ".":
            i += 1
            continue
        if i < n and text[i] == stop:
            return tuple(parts), i
        raise TomlEditError(f"expected {stop!r} at offset {i}")


def statements(text: str) -> List[Statement]:
    """Every ``key = value`` in the document, with its full key path and value span."""
    out: List[Statement] = []
    table: Tuple[str, ...] = ()
    i, n = 0, len(text)
    while i < n:
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        c = text[i]
        if c == "#":
            nl = text.find("\n", i)
            i = n if nl < 0 else nl + 1
            continue
        if text.startswith("[[", i):
            key, j = _parse_key(text, i + 2, "]")
            if not text.startswith("]]", j):
                raise TomlEditError("bad array-of-tables header")
            table = ("[[",) + key   # never matches an MCP server path
            i = j + 2
        elif c == "[":
            table, j = _parse_key(text, i + 1, "]")
            i = j + 1
        else:
            key, j = _parse_key(text, i, "=")
            j += 1
            while j < n and text[j] in " \t":
                j += 1
            end = _value_end(text, j)
            out.append((table + key, j, end, len(table)))
            i = end
        nl = text.find("\n", i)   # rest of the line: whitespace or a comment
        i = n if nl < 0 else nl + 1
    return out


def _line_end(text: str, i: int) -> int:
    nl = text.find("\n", i)
    return len(text) if nl < 0 else nl


def rewrite_servers(text: str, old: Dict[str, Any], new: Dict[str, Any],
                    root: str = "mcp_servers") -> str:
    """Return ``text`` with the changed ``command``/``args``/``env`` of ``new`` servers applied.

    ``old`` and ``new`` map server names to their tables as parsed / as planned.
    """
    stmts = statements(text)
    by_path: Dict[Tuple[str, ...], Tuple[int, int, int]] = {p: (s, e, t) for p, s, e, t in stmts}
    edits: List[Tuple[int, int, str]] = []   # (start, end, replacement)

    for name, srv in new.items():
        before = old.get(name) or {}
        if srv == before:
            continue
        base = (root, name)
        for key in ("command", "args"):
            if srv.get(key) == before.get(key):
                continue
            span = by_path.get(base + (key,))
            if span:
                edits.append((span[0], span[1], toml_value(srv[key])))
            elif key == "args":
                cmd = by_path.get(base + ("command",))
                if not cmd:
                    raise TomlEditError(f"can't find where [{root}.{name}] sets command")
                # same dotted prefix as the command line, e.g. mcp_servers.x.args at the root
                rel = (base + ("args",))[cmd[2]:]
                at = _line_end(text, cmd[1])
                edits.append((at, at, "\n" + ".".join(toml_key(k) for k in rel) + " = "
                              + toml_value(srv["args"])))
            else:
                raise TomlEditError(f"can't find where [{root}.{name}] sets {key}")
        env_old = before.get("env") or {}
        env_new = srv.get("env") or {}
        if env_new != env_old:
            whole = by_path.get(base + ("env",))
            if whole:   # env = { ... } inline table
                edits.append((whole[0], whole[1], toml_value(env_new)))
            else:       # [mcp_servers.NAME.env] table, or env.KEY = "..." dotted keys
                for k, v in env_new.items():
                    if env_old.get(k) == v:
                        continue
                    span = by_path.get(base + ("env", k))
                    if not span:
                        raise TomlEditError(f"can't find where [{root}.{name}] sets env {k}")
                    edits.append((span[0], span[1], toml_value(v)))
    out = text
    for start, end, repl in sorted(edits, key=lambda e: e[0], reverse=True):
        out = out[:start] + repl + out[end:]
    return out
