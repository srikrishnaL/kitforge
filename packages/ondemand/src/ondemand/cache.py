"""The answers mcp-ondemand gives while the real server is not running.

One JSON file per server, under the user's cache folder. It keeps the server's results for
``initialize``, ``server/discover`` and the four list methods, keyed by method, protocol
version and cursor, so a client that asks again gets exactly what the server said last time.
Nothing the client sends is stored. Environment variables named with ``--key-env`` only
change the file name (their values are hashed into it); the file holds their names, never
their values.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

FORMAT = 1

# Methods whose results only change when the server changes.
LIST_METHODS = ("tools/list", "prompts/list", "resources/list", "resources/templates/list")
STATIC_METHODS = ("initialize", "server/discover") + LIST_METHODS

# What to tell the client when a list it was given from the cache turns out to be stale.
CHANGED = {
    "tools/list": "notifications/tools/list_changed",
    "prompts/list": "notifications/prompts/list_changed",
    "resources/list": "notifications/resources/list_changed",
    "resources/templates/list": "notifications/resources/list_changed",
}

VERSION_META = "io.modelcontextprotocol/protocolVersion"


def default_dir() -> Path:
    """``$MCP_ONDEMAND_CACHE``, else the platform's per-user cache folder."""
    env = os.environ.get("MCP_ONDEMAND_CACHE")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "mcp-ondemand" / "cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "mcp-ondemand"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "mcp-ondemand"


def env_fingerprint(names: List[str], environ: Optional[Dict[str, str]] = None
                    ) -> Dict[str, Optional[str]]:
    """SHA-256 of each named variable's value (None when it is not set), by name."""
    env = os.environ if environ is None else environ
    out: Dict[str, Optional[str]] = {}
    for name in names:
        value = env.get(name)
        out[name] = None if value is None else hashlib.sha256(value.encode()).hexdigest()
    return out


def cache_name(command: List[str], cwd: Optional[str] = None,
               key_env: Optional[List[str]] = None,
               environ: Optional[Dict[str, str]] = None) -> str:
    """A stable file name for a server: its command line and working folder, hashed.

    ``key_env`` names environment variables whose values also pick the file, for one command
    run with different settings (a token per account, a toolset list). Without it the name
    is the same as in 0.1.0.
    """
    data: Dict[str, Any] = {"command": list(command), "cwd": cwd or os.getcwd()}
    if key_env:
        data["env"] = env_fingerprint(sorted(set(key_env)), environ)
    raw = json.dumps(data, sort_keys=True)
    head = re.split(r"[\\/]", command[0])[-1] if command else "server"
    safe = "".join(c if c.isalnum() or c in "-_." else "-" for c in head)[:40] or "server"
    return f"{safe}-{hashlib.sha256(raw.encode()).hexdigest()[:12]}"


def key(method: str, version: Optional[str], cursor: Optional[str] = None) -> str:
    return f"{method} {version or '-'} {cursor or ''}".rstrip()


def split_key(k: str) -> Tuple[str, str, Optional[str]]:
    parts = k.split(" ", 2)
    method, version = parts[0], parts[1] if len(parts) > 1 else "-"
    return method, version, (parts[2] if len(parts) > 2 and parts[2] else None)


def strip_meta(result: Any) -> Any:
    """A result without its ``_meta``, for comparing two answers to the same question."""
    if isinstance(result, dict):
        return {k: v for k, v in result.items() if k != "_meta"}
    return result


def with_list_changed(result: dict) -> dict:
    """An initialize (or discover) result that promises list_changed notifications.

    mcp-ondemand sends ``notifications/tools/list_changed`` (and the prompts and resources
    ones) when the restarted server's lists differ from what the client was given, so it
    declares that it may.
    """
    out = copy.deepcopy(result)
    caps = out.get("capabilities")
    if isinstance(caps, dict):
        for name in ("tools", "prompts", "resources"):
            if isinstance(caps.get(name), dict):
                caps[name]["listChanged"] = True
    return out


class Cache:
    def __init__(self, path: Path, command: Optional[List[str]] = None,
                 key_env: Optional[List[str]] = None) -> None:
        self.path = Path(path)
        self.command = list(command or [])
        self.key_env = sorted(set(key_env or []))
        self.entries: Dict[str, Any] = {}
        self.saved: Optional[float] = None
        self._load()

    @classmethod
    def for_server(cls, command: List[str], folder: Optional[Path] = None,
                   name: Optional[str] = None,
                   key_env: Optional[List[str]] = None) -> "Cache":
        folder = Path(folder) if folder else default_dir()
        return cls(folder / f"{name or cache_name(command, key_env=key_env)}.json", command,
                   key_env)

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and data.get("format") == FORMAT and isinstance(
                data.get("entries"), dict):
            self.entries = data["entries"]
            self.saved = data.get("saved")
            if not self.command and isinstance(data.get("command"), list):
                self.command = data["command"]
            if not self.key_env and isinstance(data.get("key_env"), list):
                self.key_env = [str(n) for n in data["key_env"]]

    def get(self, k: str) -> Optional[Any]:
        value = self.entries.get(k)
        return copy.deepcopy(value) if value is not None else None

    def put(self, k: str, result: Any) -> bool:
        """Store ``result``; True if it differs from what was stored (``_meta`` aside)."""
        old = self.entries.get(k)
        self.entries[k] = result
        return old is None or strip_meta(old) != strip_meta(result)

    def drop(self, method: str, version: Optional[str], keep: Tuple[str, ...] = ()) -> None:
        """Forget every page of ``method`` for ``version`` except the keys in ``keep``."""
        for k in list(self.entries):
            m, v, _ = split_key(k)
            if m == method and v == (version or "-") and k not in keep:
                del self.entries[k]

    def lists(self, version: Optional[str]) -> Iterator[Tuple[str, str, Optional[str]]]:
        """(key, method, cursor) of every cached list page for ``version``."""
        for k in sorted(self.entries):
            m, v, cursor = split_key(k)
            if m in LIST_METHODS and v == (version or "-"):
                yield k, m, cursor

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.saved = time.time()
        data: Dict[str, Any] = {"format": FORMAT, "command": self.command,
                                "saved": self.saved, "entries": self.entries}
        if self.key_env:
            data["key_env"] = self.key_env
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def summary(self) -> dict:
        """What ``mcp-ondemand status`` prints for this file."""
        tools: Dict[str, int] = {}
        versions = set()
        name = ""
        for k, value in self.entries.items():
            m, v, _ = split_key(k)
            versions.add(v)
            if m == "tools/list" and isinstance(value, dict):
                tools[v] = tools.get(v, 0) + len(value.get("tools") or [])
            if m in ("initialize", "server/discover") and isinstance(value, dict):
                info = value.get("serverInfo") or {}
                name = name or " ".join(str(x) for x in (info.get("name"), info.get("version"))
                                        if x)
        return {"file": str(self.path), "command": self.command, "key_env": self.key_env,
                "server": name,
                "saved": self.saved, "versions": sorted(versions - {"-"}),
                "tools": max(tools.values()) if tools else 0}
