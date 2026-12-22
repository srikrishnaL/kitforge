"""mcp-resource-tools: give an MCP server's resources and prompts to clients that only call
tools."""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import List, Optional

from . import __version__
from .bridge import GROUPS


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="mcp-resource-tools",
        description="Give an MCP server's resources and prompts to clients that only call "
                    "tools (GitHub Copilot CLI and others): adds list_resources, "
                    "read_resource, list_prompts and get_prompt tools.")
    parser.add_argument("--version", action="version", version=f"mcp-resource-tools {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "proxy", help="run a stdio MCP server and add tools for its resources and prompts",
        description="Start the MCP server given after -- and sit between it and the client. "
                    "Adds list_resources and read_resource if the server has resources, and "
                    "list_prompts and get_prompt if it has prompts, to its tool list, and "
                    "answers them by asking the server. "
                    "Example: mcp-resource-tools proxy -- npx -y @acme/docs-server")
    p.add_argument("--only", action="append", choices=sorted(GROUPS), metavar="GROUP",
                   help="add tools only for resources or only for prompts (repeatable; "
                        "default: both)")
    p.add_argument("--prefix", default="", metavar="TEXT",
                   help="put TEXT in front of each added tool name, e.g. --prefix docs_ "
                        "gives docs_read_resource (for servers with tools of those names, or "
                        "several proxied servers in one client)")
    p.add_argument("--quiet", action="store_true", help="don't report on stderr")
    p.add_argument("--log", metavar="FILE", help="append reports to FILE, not stderr")
    args = parser.parse_args(argv)

    if not command:
        parser.error("proxy needs the server command after --, e.g. "
                     "mcp-resource-tools proxy -- npx -y @acme/docs-server")
    if args.prefix and not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", args.prefix):
        parser.error("--prefix may use letters, digits, _ . and - (up to 40)")
    log = None
    if args.log:
        try:
            log = open(os.path.expanduser(args.log), "a", encoding="utf-8", buffering=1)
        except OSError as exc:
            parser.error(f"can't open {args.log}: {exc.strerror}")

    from .proxy import run

    try:
        return run(command, groups=args.only, prefix=args.prefix, quiet=args.quiet, log=log)
    finally:
        if log is not None:
            log.close()
