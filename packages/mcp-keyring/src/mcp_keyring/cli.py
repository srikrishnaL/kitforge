"""Command line: run, set, get, delete, scan, migrate."""

import argparse
import getpass
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

from . import __version__, configs, store
from .expand import MissingSecrets, parse_env_file, resolve

PROG = "mcp-keyring"


def _err(msg: str) -> None:
    print(f"{PROG}: {msg}", file=sys.stderr, flush=True)


def build_env(env_files: List[str], override: bool, base: Optional[Dict[str, str]] = None
              ) -> Dict[str, str]:
    env = dict(os.environ if base is None else base)
    for f in env_files:
        try:
            values = parse_env_file(Path(f).expanduser().read_text(encoding="utf-8-sig"))
        except OSError as e:
            raise SystemExit(_fail(f"can't read env file {f}: {e.strerror or e}"))
        except ValueError as e:
            raise SystemExit(_fail(f"{f}: {e}"))
        for k, v in values.items():
            if override or k not in env:
                env[k] = v
    return env


def _fail(msg: str, code: int = 2) -> int:
    _err(msg)
    return code


def cmd_run(ns: argparse.Namespace) -> int:
    command = list(ns.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        return _fail("nothing to run: put the server command after `--`, "
                     "e.g. mcp-keyring run -- npx -y @modelcontextprotocol/server-github")
    env = build_env(ns.env_file, ns.override)
    cache: Dict[str, Optional[str]] = {}

    def lookup(entry: str) -> Optional[str]:
        if entry not in cache:
            cache[entry] = store.get(entry, ns.service)
        return cache[entry]

    try:
        env, args = resolve(env, command, lookup, expand_env=not ns.no_expand)
    except MissingSecrets as e:
        svc = store.service_name(ns.service)
        names = ", ".join(repr(n) for n in e.entries)
        lines = [f"missing from the OS keyring (service {svc!r}): {names}. Add with:"]
        lines += [f"  {PROG} set {shlex.quote(name)}" for name in e.entries]
        return _fail("\n".join(lines))
    except store.KeyringUnavailable as e:
        return _fail(str(e))
    exe = shutil.which(args[0], path=env.get("PATH"))
    if exe is None:
        if os.path.dirname(args[0]) and os.path.exists(args[0]):
            exe = args[0]
        else:
            return _fail(f"command not found: {args[0]} (PATH has {len(env.get('PATH', '').split(os.pathsep))} "
                         "entries; desktop clients often start with a short PATH, so give the full "
                         "path)", 127)
    if not ns.quiet and cache:
        _err(f"resolved {len(cache)} secret(s) from the keyring for {Path(args[0]).name}")
    if os.name == "nt" or ns.no_exec:
        try:
            return subprocess.call([exe] + args[1:], env=env)
        except KeyboardInterrupt:
            return 130
    os.execve(exe, [args[0]] + args[1:], env)
    return 0  # pragma: no cover


def _read_secret(entry: str) -> str:
    if sys.stdin.isatty():
        secret = getpass.getpass(f"Secret for {entry}: ")
    else:
        secret = sys.stdin.read()
        if secret.endswith("\r\n"):
            secret = secret[:-2]
        elif secret.endswith("\n"):
            secret = secret[:-1]
    return secret


def cmd_set(ns: argparse.Namespace) -> int:
    secret = _read_secret(ns.entry) if ns.value is None else ns.value
    if not secret:
        return _fail("empty secret; nothing stored")
    try:
        store.set(ns.entry, secret, ns.service)
    except store.KeyringUnavailable as e:
        return _fail(str(e))
    _err(f"stored {ns.entry!r} (service {store.service_name(ns.service)!r}). "
         f"Use it as \"keyring:{ns.entry}\" in an env value, or ${{keyring:{ns.entry}}} inside one")
    return 0


def cmd_get(ns: argparse.Namespace) -> int:
    try:
        secret = store.get(ns.entry, ns.service)
    except store.KeyringUnavailable as e:
        return _fail(str(e))
    if secret is None:
        return _fail(f"no secret named {ns.entry!r} (service {store.service_name(ns.service)!r})", 1)
    if ns.masked:
        print(configs.mask(secret))
    else:
        sys.stdout.write(secret + "\n")
    return 0


def cmd_delete(ns: argparse.Namespace) -> int:
    try:
        ok = store.delete(ns.entry, ns.service)
    except store.KeyringUnavailable as e:
        return _fail(str(e))
    if not ok:
        return _fail(f"no secret named {ns.entry!r}", 1)
    _err(f"deleted {ns.entry!r}")
    return 0


def _paths(given: List[str]) -> List[Path]:
    if given:
        return [Path(p).expanduser() for p in given]
    return [p for p in configs.known_paths() if p.is_file()]


def cmd_scan(ns: argparse.Namespace) -> int:
    paths = _paths(ns.paths)
    findings: List[configs.Finding] = []
    errors: List[str] = []
    for p in paths:
        try:
            findings += configs.scan(p)
        except (OSError, ValueError) as e:
            errors.append(f"{p}: {e}")
    if ns.json:
        print(json.dumps({"scanned": [str(p) for p in paths],
                          "findings": [f.as_dict() for f in findings],
                          "errors": errors}, indent=2))
    else:
        if not paths:
            print("No MCP client configs found. Pass the path of one to scan it.")
        for e in errors:
            print(f"! {e}")
        by_path: Dict[str, List[configs.Finding]] = {}
        for f in findings:
            by_path.setdefault(f.path, []).append(f)
        for path, fs in by_path.items():
            print(f"{path}")
            for f in fs:
                note = f"  ({f.note})" if f.note else ""
                print(f"  {f.server}: {f.where} {f.name} = {f.masked}{note}")
            if path.endswith(".toml"):
                print("  fix by hand (migrate edits JSON configs only):")
                for f in fs:
                    if f.where == "env":
                        print("    " + configs.toml_hint(f))
            elif any(f.fixable for f in fs):
                print(f"  fix: {PROG} migrate {shlex.quote(path)}")
        n = len(findings)
        if paths:
            print(f"{n} plaintext secret(s) in {len(by_path)} of {len(paths)} config file(s)"
                  if n else f"No plaintext secrets in {len(paths)} config file(s).")
    return 1 if findings else (2 if errors and not ns.json else 0)


def cmd_migrate(ns: argparse.Namespace) -> int:
    path = Path(ns.path).expanduser()
    if not path.is_file():
        return _fail(f"no such file: {path}")
    launcher = shlex.split(ns.launcher) if ns.launcher else None
    stored: Dict[str, str] = {}

    def keep(entry: str, secret: str) -> None:
        stored[entry] = secret

    try:
        plan = configs.plan_migration(path, ns.server or None, launcher, keep)
    except (ValueError, OSError) as e:
        return _fail(str(e))
    for label, entry, what in plan.moves:
        print(f"{label}: {what} -> keyring:{entry}")
    for label in plan.wrapped:
        print(f"{label}: now started through {PROG} run")
    for f in plan.skipped:
        print(f"{f.server}: left {f.where} {f.name} in place ({f.note})")
    if not plan.moves:
        print("Nothing to move.")
        return 0
    if ns.dry_run:
        print(f"Dry run: {len(plan.moves)} secret(s) would move; nothing was changed.")
        return 0
    try:
        for entry, secret in stored.items():
            store.set(entry, secret, ns.service)
        for entry, secret in stored.items():
            if store.get(entry, ns.service) != secret:
                return _fail(f"read-back of {entry!r} from the keyring did not match; "
                             f"{path} was not changed")
    except store.KeyringUnavailable as e:
        return _fail(f"{e}; {path} was not changed")
    backup = configs.write_back(plan)
    print(f"Moved {len(plan.moves)} secret(s) into the keyring (service "
          f"{store.service_name(ns.service)!r}) and updated {path}.")
    print(f"Backup: {backup} (it still holds the plaintext secrets: delete it once the servers "
          "start fine). Restart the client to pick up the change.")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=PROG,
        description="Keep MCP server API keys in the OS keyring (macOS Keychain, Windows "
                    "Credential Manager, Linux Secret Service) instead of plaintext client configs.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def service(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--service", help="keyring service name (default: $MCP_KEYRING_SERVICE "
                                          f"or {store.DEFAULT_SERVICE})")

    r = sub.add_parser("run", help="resolve keyring:NAME and ${VAR} references, then start the server",
                       description="Start a command with keyring:NAME env values and ${keyring:NAME} / "
                                   "${VAR} references resolved. Use it as the command of an MCP server.")
    r.add_argument("--env-file", action="append", default=[], metavar="FILE",
                   help="load KEY=value lines from a .env file (repeatable; values may be references)")
    r.add_argument("--override", action="store_true",
                   help="let --env-file values replace variables that are already set")
    r.add_argument("--no-expand", action="store_true",
                   help="don't expand ${VAR} in environment values (keyring: references still resolve)")
    r.add_argument("--no-exec", action="store_true",
                   help="run the command as a child process instead of replacing this one")
    r.add_argument("--quiet", "-q", action="store_true", help="print nothing on stderr unless it fails")
    service(r)
    r.add_argument("command", nargs=argparse.REMAINDER, help="-- COMMAND [ARGS...]")
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("set", help="store a secret (prompted, or read from stdin)")
    s.add_argument("entry", help="name to store it under, e.g. github or github/GITHUB_TOKEN")
    s.add_argument("--value", help=argparse.SUPPRESS)
    service(s)
    s.set_defaults(func=cmd_set)

    g = sub.add_parser("get", help="print a stored secret")
    g.add_argument("entry")
    g.add_argument("--masked", action="store_true", help="print only the first characters and length")
    service(g)
    g.set_defaults(func=cmd_get)

    d = sub.add_parser("delete", help="delete a stored secret")
    d.add_argument("entry")
    service(d)
    d.set_defaults(func=cmd_delete)

    sc = sub.add_parser("scan", help="list plaintext secrets in MCP client configs (exit 1 if any)")
    sc.add_argument("paths", nargs="*", help="config files (default: every known client config found)")
    sc.add_argument("--json", action="store_true", help="machine-readable output")
    sc.set_defaults(func=cmd_scan)

    m = sub.add_parser("migrate", help="move plaintext secrets of a JSON config into the keyring")
    m.add_argument("path", help="client config, e.g. claude_desktop_config.json or .cursor/mcp.json")
    m.add_argument("--server", action="append", metavar="NAME", help="only this server (repeatable)")
    m.add_argument("--dry-run", action="store_true", help="show what would change; change nothing")
    m.add_argument("--launcher", metavar="CMD",
                   help="how the client should start mcp-keyring (default: its full path, or "
                        "\"uvx mcp-keyring\" if it isn't installed)")
    service(m)
    m.set_defaults(func=cmd_migrate)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    ns = parser().parse_args(argv)
    return ns.func(ns)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
