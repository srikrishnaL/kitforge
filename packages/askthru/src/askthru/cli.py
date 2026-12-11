"""askthru: let MCP servers ask the user questions in clients that can't show them."""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from . import __version__
from .bridge import ANSWER_TOOL


def _seconds(text: str) -> Optional[float]:
    if text.strip().lower() in ("never", "off", "0"):
        return None
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of seconds: {text!r}")
    if value <= 0:
        raise argparse.ArgumentTypeError("must be more than 0 seconds, or never")
    return value


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="askthru",
        description="Let MCP servers ask the user questions (MCP elicitation: confirmations, "
                    "missing values, sign-in links) in clients that don't support "
                    "elicitation or decline it without asking.")
    parser.add_argument("--version", action="version", version=f"askthru {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser(
        "proxy", help="run a stdio MCP server and pass its questions to the user through the "
                      "model",
        description="Start the MCP server given after -- and sit between it and the client. "
                    "When the client can't answer elicitations, the server is told it can; "
                    "a question the server asks during a tool call comes back to the model "
                    f"as that call's result, and the model sends the user's answer with the "
                    f"{ANSWER_TOOL} tool the proxy adds. "
                    "Example: askthru proxy -- npx -y @acme/server")
    p.add_argument("--always", action="store_true",
                   help="relay every question through the model, even when the client says "
                        "it can show them (for clients that decline without asking)")
    p.add_argument("--expire", type=_seconds, default=600.0, metavar="SECONDS",
                   help="answer cancel to a question still open after this long (default "
                        "600; never to keep it open)")
    p.add_argument("--keep", type=int, default=100, metavar="N",
                   help="answered questions to remember, so a repeated answer call gets the "
                        "tool's result again (default 100)")
    p.add_argument("--answer-tool", default=ANSWER_TOOL, metavar="NAME",
                   help=f"name of the added tool (default {ANSWER_TOOL})")
    p.add_argument("--quiet", action="store_true", help="don't report on stderr")
    p.add_argument("--log", metavar="FILE", help="append reports to FILE, not stderr")
    args = parser.parse_args(argv)

    if not command:
        parser.error("proxy needs the server command after --, e.g. "
                     "askthru proxy -- npx -y @acme/server")
    if args.keep < 1:
        parser.error("--keep must be at least 1")
    if not args.answer_tool.strip():
        parser.error("--answer-tool can't be empty")
    log = None
    if args.log:
        try:
            log = open(os.path.expanduser(args.log), "a", encoding="utf-8", buffering=1)
        except OSError as exc:
            parser.error(f"can't open {args.log}: {exc.strerror}")
    try:
        from .proxy import run

        return run(command, always=args.always, expire=args.expire, keep=args.keep,
                   answer_tool=args.answer_tool, quiet=args.quiet, log=log)
    finally:
        if log is not None:
            log.close()
