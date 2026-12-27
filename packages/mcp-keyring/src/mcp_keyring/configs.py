"""Find plaintext secrets in MCP client configs, and move them into the keyring.

Understands the config shapes of the common clients:

``migrate`` edits JSON and JSONC files (VS Code, Zed: comments, trailing commas) and Codex
``config.toml`` in place, replacing only the values it changes.

* ``mcpServers`` (Claude Desktop, Claude Code ``.mcp.json`` and ``~/.claude.json`` including
  its per-project ``projects.*.mcpServers``, Cursor, Windsurf, Gemini CLI, Kiro, Cline);
* ``servers`` (VS Code ``mcp.json``);
* ``context_servers`` (Zed);
* ``mcp`` with a ``command`` list and ``environment`` (opencode);
* ``[mcp_servers.NAME]`` tables in Codex ``config.toml``.
"""

import copy
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from . import jsonedit, tomledit
from .expand import PREFIX, refers_to_keyring

SECRET_NAME = re.compile(
    r"((^|_)(KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASS|PAT|CREDENTIALS?|AUTH|COOKIE|PRIVATE|DSN)|"
    r"APIKEY|ACCESSKEY|SECRETKEY|AUTHTOKEN)(_|$)", re.I)
NOT_SECRET_NAME = re.compile(r"(_|^)(URL|URI|HOST|PATH|FILE|DIR|ID|NAME|REGION|PORT|USER|USERNAME|"
                             r"EMAIL|MODE|TYPE|VERSION|ENDPOINT|DOMAIN|ORG|PROJECT|ACCOUNT)$", re.I)
# Shapes of well-known tokens, so a secret is found even under an odd name.
SECRET_VALUE = re.compile(
    r"^(sk-[A-Za-z0-9_-]{16,}|sk_(live|test)_[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{30,}|"
    r"github_pat_[A-Za-z0-9_]{30,}|glpat-[A-Za-z0-9_-]{20,}|xox[abposr]-[A-Za-z0-9-]{10,}|"
    r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|ntn_[A-Za-z0-9]{30,}|secret_[A-Za-z0-9]{30,}|"
    r"lin_api_[A-Za-z0-9]{30,}|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\..+)$")
SECRET_FLAG = re.compile(r"^--?[A-Za-z0-9-]*(key|token|secret|password|pat|auth)[A-Za-z0-9-]*$", re.I)
SECRET_HEADER = re.compile(r"^(authorization|proxy-authorization|cookie|x-[a-z0-9-]*(key|token|secret|auth)[a-z0-9-]*|"
                           r"[a-z0-9-]*api-?key)$", re.I)
SECRET_QUERY = re.compile(r"[?&]([A-Za-z0-9_]*(key|token|secret|password|auth)[A-Za-z0-9_]*)=([^&#]+)", re.I)


@dataclass
class Finding:
    path: str
    server: str
    where: str          # env | arg | header | url
    name: str           # variable, flag or header name
    masked: str
    fixable: bool       # migrate can move it into the keyring
    note: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"path": self.path, "server": self.server, "where": self.where, "name": self.name,
                "value": self.masked, "fixable": self.fixable, "note": self.note}


@dataclass
class Server:
    name: str
    data: Dict[str, Any]
    shape: str          # standard | opencode | zed-command

    def command(self) -> Tuple[Optional[str], List[str]]:
        d = self.data
        if self.shape == "opencode":
            cmd = d.get("command")
            if isinstance(cmd, list) and cmd:
                return str(cmd[0]), [str(a) for a in cmd[1:]]
            return None, []
        if self.shape == "zed-command":
            c = d["command"]
            return c.get("path"), [str(a) for a in c.get("args") or []]
        cmd = d.get("command")
        if isinstance(cmd, str) and cmd:
            return cmd, [str(a) for a in d.get("args") or []]
        return None, []

    def set_command(self, cmd: str, args: List[str]) -> None:
        if self.shape == "opencode":
            self.data["command"] = [cmd] + args
        elif self.shape == "zed-command":
            self.data["command"]["path"] = cmd
            self.data["command"]["args"] = args
        else:
            self.data["command"] = cmd
            self.data["args"] = args

    def env(self) -> Dict[str, Any]:
        if self.shape == "opencode":
            return self.data.setdefault("environment", {})
        if self.shape == "zed-command":
            return self.data["command"].setdefault("env", {})
        return self.data.setdefault("env", {})

    def peek_env(self) -> Dict[str, Any]:
        if self.shape == "opencode":
            env = self.data.get("environment")
        elif self.shape == "zed-command":
            env = self.data["command"].get("env")
        else:
            env = self.data.get("env")
        return env if isinstance(env, dict) else {}

    def headers(self) -> Dict[str, Any]:
        h = self.data.get("headers")
        if not isinstance(h, dict):
            h = self.data.get("http_headers")   # Codex
        return h if isinstance(h, dict) else {}

    def url(self) -> Optional[str]:
        for k in ("url", "serverUrl", "httpUrl"):
            if isinstance(self.data.get(k), str):
                return self.data[k]
        return None


def mask(value: str) -> str:
    value = str(value)
    if len(value) <= 8:
        return "****"
    return value[:4] + "…" + f"({len(value)} chars)"


def strip_jsonc(text: str) -> Tuple[str, bool]:
    """Remove // and /* */ comments and trailing commas outside strings.

    Returns the cleaned text and whether anything was removed.
    """
    out: List[str] = []
    i, n, changed = 0, len(text), False
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            changed = True
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            changed = True
        else:
            out.append(ch)
            i += 1
    cleaned = "".join(out)
    no_trailing = re.sub(r",(\s*[}\]])", r"\1", cleaned)
    return no_trailing, changed or no_trailing != cleaned


def _toml_loads(text: str) -> Any:
    try:
        import tomllib  # type: ignore[import-not-found]
    except ImportError:  # Python < 3.11
        try:
            import tomli as tomllib  # type: ignore[import-not-found,no-redef]
        except ImportError:
            raise ValueError("reading TOML needs Python 3.11+ (or `pip install tomli`)") from None
    return tomllib.loads(text)


def load(path: Path) -> Tuple[Any, bool]:
    """Load a JSON/JSONC or TOML config. Returns (data, had_comments)."""
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".toml":
        return _toml_loads(text), False
    try:
        return json.loads(text), False
    except json.JSONDecodeError:
        cleaned, changed = strip_jsonc(text)
        return json.loads(cleaned), changed


def servers(data: Any) -> Iterator[Tuple[str, Server]]:
    """Yield (label, server) for every MCP server in a loaded config."""
    if not isinstance(data, dict):
        return

    def from_map(m: Any, prefix: str, shape: str = "standard") -> Iterator[Tuple[str, Server]]:
        if not isinstance(m, dict):
            return
        for name, entry in m.items():
            if not isinstance(entry, dict):
                continue
            s = shape
            if shape == "standard" and isinstance(entry.get("command"), dict):
                s = "zed-command"
            elif shape == "standard" and isinstance(entry.get("command"), list):
                s = "opencode"
            yield prefix + str(name), Server(str(name), entry, s)

    yield from from_map(data.get("mcpServers"), "")
    yield from from_map(data.get("servers"), "")
    yield from from_map(data.get("context_servers"), "")
    yield from from_map(data.get("mcp_servers"), "")   # Codex config.toml
    if isinstance(data.get("mcp"), dict):
        yield from from_map(data["mcp"], "", "opencode")
    projects = data.get("projects")
    if isinstance(projects, dict):  # ~/.claude.json
        for proj, pdata in projects.items():
            if isinstance(pdata, dict):
                yield from from_map(pdata.get("mcpServers"), f"{proj} › ")


def is_secret(name: str, value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    if refers_to_keyring(value) or value.startswith("${") or value.startswith("$"):
        return False
    if SECRET_VALUE.match(value.strip()):
        return True
    if NOT_SECRET_NAME.search(name) and not re.search(r"(KEY|TOKEN|SECRET|PASSWORD)$", name, re.I):
        return False
    return bool(SECRET_NAME.search(name))


def _plain(value: str) -> bool:
    """A literal value, not a reference (keyring:, ${VAR}, ${input:x}, $VAR)."""
    return bool(value) and not refers_to_keyring(value) and not value.startswith("$")


def _arg_secrets(args: List[str]) -> Iterator[Tuple[int, str, str]]:
    """Yield (index, flag, value) for secrets passed as command arguments."""
    taken = -1
    for i, a in enumerate(args):
        if i == taken or refers_to_keyring(a):
            continue
        if a.startswith("-") and "=" in a:
            flag, _, value = a.partition("=")
            if SECRET_FLAG.match(flag) and _plain(value):
                yield i, flag, value
        elif SECRET_FLAG.match(a) and i + 1 < len(args):
            nxt = args[i + 1]
            if _plain(nxt) and not nxt.startswith("-"):
                taken = i + 1
                yield i + 1, a, nxt
        elif SECRET_VALUE.match(a):
            yield i, f"argument {i + 1}", a
        elif "=" in a and not a.startswith("-"):  # KEY=value passed to env wrappers / docker -e
            k, _, v = a.partition("=")
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) and is_secret(k, v):
                yield i, k, v


def scan_data(data: Any, path: str) -> List[Finding]:
    found: List[Finding] = []
    for label, srv in servers(data):
        cmd, args = srv.command()
        for k, v in srv.peek_env().items():
            if is_secret(str(k), v):
                found.append(Finding(path, label, "env", str(k), mask(v), cmd is not None))
        for _, flag, value in _arg_secrets(args):
            found.append(Finding(path, label, "arg", flag, mask(value), cmd is not None))
        for k, v in srv.headers().items():
            if isinstance(v, str) and (SECRET_HEADER.match(str(k)) or SECRET_VALUE.match(v)) \
                    and not refers_to_keyring(v) and "${" not in v:
                found.append(Finding(path, label, "header", str(k), mask(v), False,
                                     "remote server: a launcher can't set headers"))
        url = srv.url()
        if url:
            for m in SECRET_QUERY.finditer(url):
                found.append(Finding(path, label, "url", m.group(1), mask(m.group(3)), False,
                                     "remote server: key is in the URL"))
    return found


def scan(path: Path) -> List[Finding]:
    data, _ = load(path)
    return scan_data(data, str(path))


# --- migrate ----------------------------------------------------------------------------

def entry_name(server: str, name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "-", name.lstrip("-")).strip("-") or "secret"
    return f"{server}/{clean}"


def default_launcher() -> List[str]:
    """How a client should start mcp-keyring: its absolute path if installed, else uvx.

    The absolute path matters because desktop clients (Claude Desktop on macOS) do not
    inherit the shell's PATH.
    """
    found = shutil.which("mcp-keyring")
    if found:
        return [os.path.abspath(found)]
    here = Path(sys.argv[0]).resolve() if sys.argv and sys.argv[0] else None
    if here and here.name.startswith("mcp-keyring") and here.exists():
        return [str(here)]
    return ["uvx", "mcp-keyring"]


def is_wrapped(cmd: Optional[str], args: List[str]) -> bool:
    if not cmd:
        return False
    name = re.split(r"[\\/]", cmd)[-1].lower()
    if re.fullmatch(r"mcp-keyring(\.exe|\.cmd)?", name):
        return True
    return name in ("uvx", "uvx.exe", "pipx", "pipx.exe") and any(
        a == "mcp-keyring" or a.startswith("mcp-keyring==") or a.startswith("mcp-keyring@")
        for a in args[:3])


@dataclass
class Plan:
    path: Path
    moves: List[Tuple[str, str, str]] = field(default_factory=list)   # (server, entry, where:name)
    wrapped: List[str] = field(default_factory=list)
    skipped: List[Finding] = field(default_factory=list)
    data: Any = None
    text: Optional[str] = None   # the edited file, comments and all


def plan_migration(path: Path, only: Optional[List[str]] = None,
                   launcher: Optional[List[str]] = None,
                   store: Optional[Callable[[str, str], None]] = None) -> Plan:
    """Rewrite the loaded config in memory, calling ``store(entry, secret)`` for each secret.

    With ``store=None`` nothing is stored (dry run) but the plan is the same.
    """
    data, had_comments = load(path)
    original = copy.deepcopy(data)
    plan = Plan(path=path, data=data)
    launcher = launcher or default_launcher()
    for label, srv in servers(data):
        if only and srv.name not in only and label not in only:
            continue
        cmd, args = srv.command()
        if cmd is None:
            for f in scan_data({"mcpServers": {srv.name: srv.data}}, str(path)):
                f.server = label
                plan.skipped.append(f)
            continue
        moved = False
        env = srv.peek_env()
        for k in list(env):
            v = env[k]
            if is_secret(str(k), v):
                entry = entry_name(srv.name, str(k))
                if store:
                    store(entry, v)
                srv.env()[k] = PREFIX + entry
                plan.moves.append((label, entry, f"env {k}"))
                moved = True
        for i, flag, value in list(_arg_secrets(args)):
            entry = entry_name(srv.name, flag)
            if store:
                store(entry, value)
            ref = "${" + PREFIX + entry + "}"
            a = args[i]
            if a.endswith("=" + value):
                args[i] = a[: len(a) - len(value)] + ref
            else:
                args[i] = ref
            plan.moves.append((label, entry, f"arg {flag}"))
            moved = True
        if moved and not is_wrapped(cmd, args):
            srv.set_command(launcher[0], launcher[1:] + ["run", "--", cmd] + args)
            plan.wrapped.append(label)
        elif moved:
            srv.set_command(cmd, args)
        for f in scan_data({"mcpServers": {srv.name: {k: v for k, v in srv.data.items()
                                                      if k in ("headers", "http_headers", "url",
                                                               "serverUrl", "httpUrl")}}}, str(path)):
            f.server = label
            plan.skipped.append(f)
    if path.suffix == ".toml" and plan.moves:
        plan.text = toml_text(path, original, data)
    elif plan.moves:
        plan.text = json_text(path, original, data, had_comments)
    return plan


def json_text(path: Path, original: Any, data: Any, had_comments: bool) -> Optional[str]:
    """The JSON/JSONC file with only the migrated values replaced, checked by parsing it again.

    ``None`` (write the data out whole) for a plain JSON file that can't be edited in place;
    a file with comments is refused instead, since writing it whole would drop them.
    """
    text = path.read_text(encoding="utf-8-sig")
    try:
        new: Optional[str] = jsonedit.rewrite(text, original, data)
        try:
            reparsed = json.loads(strip_jsonc(new)[0])
        except ValueError:
            reparsed = None
        if reparsed != data:
            new = None
    except jsonedit.JsonEditError:
        new = None
    if new is None and had_comments:
        raise ValueError(f"{path}: can't edit this file in place without losing its comments; "
                         "nothing was changed. Move the secrets by hand with `mcp-keyring set`")
    return new


def toml_text(path: Path, original: Dict[str, Any], data: Dict[str, Any]) -> str:
    """The TOML file with only the migrated values replaced, checked by parsing it again."""
    text = path.read_text(encoding="utf-8-sig")
    try:
        new = tomledit.rewrite_servers(text, original.get("mcp_servers") or {},
                                       data.get("mcp_servers") or {})
    except tomledit.TomlEditError as e:
        raise ValueError(f"{path}: can't edit this TOML in place ({e}); move the secrets by "
                         "hand with `mcp-keyring set`") from None
    try:
        reparsed = _toml_loads(new)
    except Exception:
        reparsed = None
    if reparsed != data:
        raise ValueError(f"{path}: editing this TOML in place would not give the expected "
                         "result; nothing was changed. Move the secrets by hand with "
                         "`mcp-keyring set`")
    return new


def write_back(plan: Plan) -> Path:
    """Write the rewritten config, keeping a backup. Returns the backup path."""
    path = plan.path
    backup = path.with_name(path.name + ".bak")
    n = 1
    while backup.exists():
        backup = path.with_name(f"{path.name}.bak{n}")
        n += 1
    original = path.read_bytes()
    backup.write_bytes(original)
    try:
        os.chmod(backup, 0o600)
    except OSError:
        pass
    if plan.text is not None:
        text = plan.text
    else:
        text = json.dumps(plan.data, indent=2, ensure_ascii=False) + "\n"
    tmp = path.with_name(path.name + ".mcp-keyring.tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        os.chmod(tmp, os.stat(path).st_mode & 0o777)
    except OSError:
        pass
    os.replace(tmp, path)
    return backup


def known_paths(cwd: Optional[Path] = None) -> List[Path]:
    """Config files of common MCP clients, user-wide and in the current project."""
    home = Path.home()
    cwd = cwd or Path.cwd()
    appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    paths = [
        home / "Library/Application Support/Claude/claude_desktop_config.json",
        appdata / "Claude/claude_desktop_config.json",
        xdg / "Claude/claude_desktop_config.json",
        home / ".claude.json",
        home / ".cursor/mcp.json",
        home / ".codeium/windsurf/mcp_config.json",
        home / ".gemini/settings.json",
        home / ".kiro/settings/mcp.json",
        home / ".codex/config.toml",
        xdg / "opencode/opencode.json",
        xdg / "zed/settings.json",
        home / "Library/Application Support/Code/User/mcp.json",
        appdata / "Code/User/mcp.json",
        xdg / "Code/User/mcp.json",
        cwd / ".mcp.json",
        cwd / ".cursor/mcp.json",
        cwd / ".vscode/mcp.json",
        cwd / ".kiro/settings/mcp.json",
        cwd / ".gemini/settings.json",
        cwd / "opencode.json",
    ]
    seen, out = set(), []
    for p in paths:
        key = str(p.resolve()) if p.exists() else str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out
