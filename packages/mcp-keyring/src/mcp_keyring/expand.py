"""Secret references, ${VAR} expansion and .env files.

A value can point at a secret in the OS keyring in two ways:

* the whole value is ``keyring:ENTRY`` (handy in a client's ``env`` block);
* ``${keyring:ENTRY}`` anywhere inside a longer value, e.g. ``Bearer ${keyring:github}``.

``${NAME}`` and ``${NAME:-default}`` expand environment variables. A ``${NAME}`` whose
variable is not set and that has no default is left as it is, so values that only happen
to contain ``${`` are not damaged. A missing keyring entry is an error, because a server
started without its key fails in confusing ways.
"""

import re
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Tuple

PREFIX = "keyring:"

_TOKEN = re.compile(r"\$\{(keyring:(?P<entry>[^}]+)|(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?::-(?P<default>[^}]*))?)\}")

Lookup = Callable[[str], Optional[str]]


class MissingSecrets(Exception):
    """One or more keyring entries a value refers to do not exist."""

    def __init__(self, entries: Iterable[str]):
        self.entries = sorted(set(entries))
        super().__init__(", ".join(self.entries))


def refers_to_keyring(value: str) -> bool:
    return value.startswith(PREFIX) or "${" + PREFIX in value


def expand(value: str, env: Mapping[str, str], lookup: Lookup, missing: List[str]) -> str:
    """Expand one value. Names of missing keyring entries are appended to ``missing``."""
    if value.startswith(PREFIX):
        entry = value[len(PREFIX):].strip()
        secret = lookup(entry)
        if secret is None:
            missing.append(entry)
            return value
        return secret

    def sub(m: "re.Match[str]") -> str:
        entry = m.group("entry")
        if entry is not None:
            secret = lookup(entry.strip())
            if secret is None:
                missing.append(entry.strip())
                return m.group(0)
            return secret
        name = m.group("name")
        if name in env and env[name] != "":
            return env[name]
        if m.group("default") is not None:
            return m.group("default")
        return env[name] if name in env else m.group(0)

    return _TOKEN.sub(sub, value)


def resolve(env: Mapping[str, str], args: List[str], lookup: Lookup,
            expand_env: bool = True) -> Tuple[Dict[str, str], List[str]]:
    """Return ``(env, args)`` with every reference resolved.

    Environment values are expanded against the environment as it was before expansion, so
    the order of variables never matters. With ``expand_env=False`` only ``keyring:``
    references in the environment are resolved (``${NAME}`` is left alone there); arguments
    are always expanded. Raises :class:`MissingSecrets` naming every missing entry.
    """
    missing: List[str] = []
    out: Dict[str, str] = {}
    for key, value in env.items():
        if expand_env or refers_to_keyring(value):
            out[key] = expand(value, env, lookup, missing)
        else:
            out[key] = value
    new_args = [expand(a, out, lookup, missing) for a in args]
    if missing:
        raise MissingSecrets(missing)
    return out, new_args


# --- .env files -----------------------------------------------------------------------

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_.-]*)\s*=\s*(.*)$")
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "$": "$"}


def parse_env_file(text: str) -> Dict[str, str]:
    """Parse a .env file: ``KEY=value``, ``export KEY=value``, comments, quotes.

    Double-quoted values understand ``\\n``, ``\\t``, ``\\"`` and ``\\\\`` and may span lines;
    single-quoted values are taken literally; ``#`` starts a comment in an unquoted value
    only after whitespace (so ``URL=http://x/#a`` keeps its ``#a``).
    """
    result: Dict[str, str] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        i += 1
        if raw.startswith("﻿"):
            raw = raw[1:]
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        m = _LINE.match(raw)
        if not m:
            raise ValueError(f"line {i}: expected KEY=value, got {raw.strip()[:40]!r}")
        key, rest = m.group(1), m.group(2)
        if rest.startswith('"'):
            body = rest[1:]
            while True:
                end = _closing_quote(body)
                if end >= 0 or i >= len(lines):
                    break
                body += "\n" + lines[i]
                i += 1
            if end < 0:
                raise ValueError(f"{key}: missing closing double quote")
            result[key] = re.sub(r"\\(.)", lambda e: _ESCAPES.get(e.group(1), "\\" + e.group(1)),
                                 body[:end])
        elif rest.startswith("'"):
            end = rest.find("'", 1)
            if end < 0:
                raise ValueError(f"{key}: missing closing single quote")
            result[key] = rest[1:end]
        else:
            value = re.split(r"\s+#", rest, maxsplit=1)[0]
            result[key] = value.strip()
    return result


def _closing_quote(body: str) -> int:
    escaped = False
    for pos, ch in enumerate(body):
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == '"':
            return pos
    return -1
