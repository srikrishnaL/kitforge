"""mcp-ondemand: start stdio MCP servers on the first tool call and stop them when idle."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional

from . import __version__
from .cache import Cache, default_dir
from .supervisor import serve


def _idle(text: str) -> Optional[float]:
    if text.strip().lower() in ("off", "never", "0"):
        return None
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of seconds: {text!r}")
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more seconds")
    return value


def _positive(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of seconds: {text!r}")
    if value <= 0:
        raise argparse.ArgumentTypeError("must be more than 0 seconds")
    return value


def _logger(quiet: bool, path: Optional[str]) -> Callable[[str], None]:
    lock = threading.Lock()

    def log(text: str) -> None:
        line = f"mcp-ondemand: {text}"
        with lock:
            if not quiet:
                print(line, file=sys.stderr, flush=True)
            if path:
                with open(path, "a", encoding="utf-8") as f:
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    return log


def _status(folder: Path, as_json: bool) -> int:
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    rows = [Cache(p).summary() for p in files]
    if as_json:
        print(json.dumps({"folder": str(folder), "servers": rows}, indent=2))
        return 0
    print(f"cache folder: {folder}")
    if not rows:
        print("nothing cached yet: each server is cached the first time a client uses it")
        return 0
    for r in rows:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["saved"])) if r["saved"] else "?"
        print(f"- {Path(r['file']).stem}: {r['server'] or 'unknown server'}, {r['tools']} tools, "
              f"protocol {', '.join(r['versions']) or '?'}, saved {when}")
        print(f"    {' '.join(r['command'])}")
        if r["key_env"]:
            print(f"    keyed by {', '.join(r['key_env'])}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="mcp-ondemand",
        description="Start a stdio MCP server on the first tool call instead of at client "
                    "start-up, and stop it again when it has been idle. The tool list is "
                    "served from a cache meanwhile, so the client sees every tool at once.")
    parser.add_argument("--version", action="version", version=f"mcp-ondemand {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser(
        "run", help="run a stdio MCP server on demand",
        description="Answer initialize, the tool/prompt/resource lists and ping from the cache "
                    "while the server is not running; start it for anything else and stop it "
                    "after --idle seconds without traffic. The first session fills the cache. "
                    "Example: mcp-ondemand run --idle 300 -- npx -y @acme/server")
    r.add_argument("--idle", type=_idle, default=600.0, metavar="SECONDS",
                   help="stop the server after this many seconds without traffic "
                        "(default 600; 'off' keeps it running once started)")
    r.add_argument("--watch", action="append", default=[], metavar="PATH",
                   help="restart the server when a file under PATH changes, and tell the "
                        "client if its tools changed (repeatable)")
    r.add_argument("--name", metavar="NAME",
                   help="cache file name (default: made from the command and folder)")
    r.add_argument("--key-env", action="append", default=[], metavar="VAR",
                   help="also pick the cache by this environment variable's value, for one "
                        "command run with different settings (repeatable; values are only "
                        "hashed, never stored)")
    r.add_argument("--cache-dir", metavar="DIR",
                   help=f"where cache files go (default {default_dir()}, or $MCP_ONDEMAND_CACHE)")
    r.add_argument("--start-timeout", type=_positive, default=60.0, metavar="SECONDS",
                   help="give up on a server that has not answered initialize by then "
                        "(default 60)")
    r.add_argument("--quiet", action="store_true", help="don't log to stderr")
    r.add_argument("--log", metavar="FILE", help="also append log lines to FILE")
    s = sub.add_parser("status", help="list the cached servers",
                       description="Show each cached server: name, tool count, protocol "
                                   "versions, when it was saved and its command.")
    s.add_argument("--cache-dir", metavar="DIR", help="cache folder to read")
    s.add_argument("--json", action="store_true", help="print JSON")
    c = sub.add_parser("forget", help="delete cached answers",
                       description="Delete one server's cache file (by --name or the command "
                                   "after --), or all of them with --all. The next session "
                                   "then starts the server at initialize again.")
    c.add_argument("--name", metavar="NAME", help="the cache file name shown by status")
    c.add_argument("--all", action="store_true", help="delete every cache file")
    c.add_argument("--key-env", action="append", default=[], metavar="VAR",
                   help="with a command after --: the --key-env names given to run, read from "
                        "this environment")
    c.add_argument("--cache-dir", metavar="DIR", help="cache folder")
    args = parser.parse_args(argv)
    folder = Path(args.cache_dir) if args.cache_dir else default_dir()

    if args.command == "status":
        return _status(folder, args.json)

    if args.command == "forget":
        if args.all:
            files = sorted(folder.glob("*.json")) if folder.is_dir() else []
        elif args.name or command:
            files = [Cache.for_server(command, folder, args.name, args.key_env).path]
        else:
            parser.error("forget needs --name NAME, --all, or the server command after --")
        gone = 0
        for p in files:
            try:
                p.unlink()
                gone += 1
            except FileNotFoundError:
                pass
        print(f"deleted {gone} cache file{'s' if gone != 1 else ''} in {folder}")
        return 0

    if not command:
        parser.error("run needs the server command after --, e.g. "
                     "mcp-ondemand run -- npx -y @acme/server")
    log = _logger(args.quiet, args.log)
    if args.name and args.key_env:
        parser.error("--key-env picks the cache name, so it can't be used with --name")
    cache = Cache.for_server(command, folder, args.name, args.key_env)
    sup_box = []

    def on_hup(signum, frame):
        if sup_box:
            sup_box[0].reload()

    def on_term(signum, frame):
        raise SystemExit(0)

    if threading.current_thread() is threading.main_thread():
        if hasattr(signal, "SIGHUP"):
            signal.signal(signal.SIGHUP, on_hup)
        signal.signal(signal.SIGTERM, on_term)
    try:
        serve(command, cache=cache, idle=args.idle, watch=args.watch,
              start_timeout=args.start_timeout, log=log, ready=sup_box.append)
    except ValueError as exc:
        print(f"mcp-ondemand: {exc}", file=sys.stderr)
        return 2
    return 0
