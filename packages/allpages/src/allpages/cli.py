"""allpages: make MCP clients that ignore nextCursor see every tool, prompt and resource."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, List, Optional, TextIO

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

    h = sub.add_parser(
        "http", help="run a local HTTP proxy in front of a remote (Streamable HTTP) MCP server",
        description="Forward a local URL to a remote MCP server's URL and join its paginated "
                    "list replies, for clients (and agent platforms) that connect by URL. "
                    "Needs: pip install \"mcp-allpages[http]\". "
                    "Example: allpages http https://mcp.example.com/mcp --port 8080")
    h.add_argument("url", help="the server's MCP endpoint, e.g. https://mcp.example.com/mcp")
    h.add_argument("--port", type=int, default=8080, help="local port (default 8080)")
    h.add_argument("--host", default="127.0.0.1",
                   help="local address to listen on (default 127.0.0.1)")
    h.add_argument("--timeout", type=_positive, default=None, metavar="SECONDS",
                   help="give up on an upstream response after this long (default: no limit)")
    h.add_argument("--max-pages", type=int, default=100, metavar="N",
                   help="most pages to follow for one request (default 100); the reply then "
                        "keeps the nextCursor")
    h.add_argument("--only", action="append", choices=sorted(LISTS), metavar="METHOD",
                   help="follow pages only for this list method (repeatable; default: all four)")
    h.add_argument("--quiet", action="store_true", help="don't report on stderr")
    h.add_argument("--log", metavar="FILE", help="append reports to FILE, not stderr")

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

    if args.command == "http":
        if command:
            parser.error("http takes the server's URL, not a command after --")
        return _http(args, parser)
    if not command:
        parser.error(f"{args.command} needs the server command after --, e.g. "
                     f"allpages {args.command} -- npx -y @acme/gateway")
    if args.command == "check":
        from .check import main as check_main

        return check_main(command, timeout=args.timeout, as_json=args.json)

    log = _open_log(args, parser)
    from .proxy import run

    try:
        return run(command, max_pages=args.max_pages, methods=args.only, quiet=args.quiet,
                   log=log)
    finally:
        if log is not None:
            log.close()


def _open_log(args: argparse.Namespace, parser: argparse.ArgumentParser) -> Optional[TextIO]:
    if args.max_pages < 1:
        parser.error("--max-pages must be at least 1")
    if not args.log:
        return None
    try:
        return open(os.path.expanduser(args.log), "a", encoding="utf-8", buffering=1)
    except OSError as exc:
        parser.error(f"can't open {args.log}: {exc.strerror}")
        raise  # unreachable: parser.error exits


def build_app(url: str, *, max_pages: int = 100, methods: Optional[List[str]] = None,
              quiet: bool = False, log: Optional[TextIO] = None,
              timeout: Optional[float] = None, client: Any = None) -> Any:
    """The ``allpages http`` app: :class:`AllPages` around a :class:`Forward` to ``url``."""
    from .forward import Forward, split_url
    from .remote import AllPages

    origin, path = split_url(url)
    return AllPages(Forward(origin, client=client, timeout=timeout), max_pages=max_pages,
                    methods=methods, path=path, quiet=quiet, log=log)


def _http(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .forward import split_url

    try:
        _, path = split_url(args.url)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        import httpx  # noqa: F401
        import uvicorn
    except ImportError:
        print('allpages http needs extra packages: pip install "mcp-allpages[http]"',
              file=sys.stderr)
        return 2
    log = _open_log(args, parser)
    host = f"[{args.host}]" if ":" in args.host else args.host
    print(f"allpages: forwarding to {args.url}; point your client at "
          f"http://{host}:{args.port}{path}", file=sys.stderr, flush=True)
    app = build_app(args.url, max_pages=args.max_pages, methods=args.only, quiet=args.quiet,
                    log=log, timeout=args.timeout)
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        if log is not None:
            log.close()
    return 0
