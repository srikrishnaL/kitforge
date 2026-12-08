"""allpages: make MCP clients that ignore nextCursor see every tool, prompt and resource."""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from . import __version__
from .pager import LISTS


def _positive(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}")
    if value <= 0:
        raise argparse.ArgumentTypeError("must be more than 0")
    return value


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="allpages",
        description="Make MCP clients that ignore nextCursor (Codex and others) see every "
                    "tool, prompt and resource of a server that pages its lists.")
    parser.add_argument("--version", action="version", version=f"allpages {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "proxy", help="run a stdio MCP server and give the client every page of its lists",
        description="Start the MCP server given after -- and sit between it and the client. "
                    "When the server answers tools/list, prompts/list, resources/list or "
                    "resources/templates/list with a nextCursor, the proxy fetches the next "
                    "pages itself and sends the client one reply with every item. "
                    "Example: allpages proxy -- npx -y @acme/gateway")
    p.add_argument("--max-pages", type=int, default=100, metavar="N",
                   help="most pages to follow for one request (default 100); the reply then "
                        "keeps the nextCursor")
    p.add_argument("--only", action="append", choices=sorted(LISTS), metavar="METHOD",
                   help="follow pages only for this list method (repeatable; default: "
                        "tools/list, prompts/list, resources/list, resources/templates/list)")
    p.add_argument("--quiet", action="store_true", help="don't report on stderr")
    p.add_argument("--log", metavar="FILE", help="append reports to FILE, not stderr")

    c = sub.add_parser(
        "check", help="show whether a server paginates its lists and what clients miss",
        description="Start the MCP server given after --, follow nextCursor on every list it "
                    "announces and print the items per page. Exit code 0: nothing paginated, "
                    "1: paginated (use allpages proxy), 2: the check failed. "
                    "Example: allpages check -- npx -y @acme/gateway")
    c.add_argument("--timeout", type=_positive, default=30.0, metavar="SECONDS",
                   help="how long to wait for each reply (default 30)")
    c.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    if not command:
        parser.error(f"{args.command} needs the server command after --, e.g. "
                     f"allpages {args.command} -- npx -y @acme/gateway")
    if args.command == "check":
        from .check import main as check_main

        return check_main(command, timeout=args.timeout, as_json=args.json)

    if args.max_pages < 1:
        parser.error("--max-pages must be at least 1")
    log = None
    if args.log:
        try:
            log = open(os.path.expanduser(args.log), "a", encoding="utf-8", buffering=1)
        except OSError as exc:
            parser.error(f"can't open {args.log}: {exc.strerror}")
    from .proxy import run

    try:
        return run(command, max_pages=args.max_pages, methods=args.only, quiet=args.quiet,
                   log=log)
    finally:
        if log is not None:
            log.close()
