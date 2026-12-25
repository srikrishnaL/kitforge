"""Durable per-subscription state: the cursor and the recently handled event ids."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

#: How many handled event ids are kept for de-duplication.
SEEN_LIMIT = 500


def default_dir() -> Path:
    env = os.environ.get("MCP_ON_EVENT_STATE_DIR")
    if env:
        return Path(env).expanduser()
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "mcp-on-event"
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(base) / "mcp-on-event"


def subscription_key(server: str, name: str, arguments: Dict[str, Any]) -> str:
    """A stable file name for one subscription: event name, server and arguments."""
    blob = json.dumps({"server": server, "name": name, "arguments": arguments},
                      sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")[:40] or "event"
    return f"{slug}-{digest}"


class State:
    """One subscription's cursor and seen event ids, saved as JSON after every change."""

    def __init__(self, path: Path, server: str, name: str, arguments: Dict[str, Any]):
        self.path = Path(path)
        self.server = server
        self.name = name
        self.arguments = arguments
        self.cursor: Optional[str] = None
        self.seen: List[str] = []
        self._seen_set = set()
        self.exists = False
        self._load()

    @classmethod
    def for_subscription(cls, server: str, name: str, arguments: Dict[str, Any],
                         path: Optional[str] = None) -> "State":
        p = Path(path).expanduser() if path else default_dir() / (
            subscription_key(server, name, arguments) + ".json")
        return cls(p, server, name, arguments)

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            raise ValueError(f"cannot read the state file {self.path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError(f"the state file {self.path} is not a JSON object")
        cursor = data.get("cursor")
        self.cursor = cursor if isinstance(cursor, str) else None
        seen = data.get("seen")
        self.seen = [s for s in seen if isinstance(s, str)][-SEEN_LIMIT:] if isinstance(seen, list) else []
        self._seen_set = set(self.seen)
        self.exists = True

    def is_seen(self, event_id: Any) -> bool:
        return isinstance(event_id, str) and event_id in self._seen_set

    def mark_seen(self, event_id: Any) -> None:
        if not isinstance(event_id, str) or event_id in self._seen_set:
            return
        self.seen.append(event_id)
        self._seen_set.add(event_id)
        if len(self.seen) > SEEN_LIMIT:
            for old in self.seen[:-SEEN_LIMIT]:
                self._seen_set.discard(old)
            self.seen = self.seen[-SEEN_LIMIT:]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "server": self.server,
            "event": self.name,
            "arguments": self.arguments,
            "cursor": self.cursor,
            "seen": self.seen,
            "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        fd, tmp = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        self.exists = True

    def reset(self) -> None:
        self.cursor = None
        self.seen = []
        self._seen_set = set()
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        self.exists = False
