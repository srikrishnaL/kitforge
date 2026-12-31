"""mcp-resource-tools: give an MCP server's resources and prompts to clients that only call
tools."""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import Any, List, Optional, TextIO

from . import __version__
from .bridge import DEFAULT_MAX_CHARS, GROUPS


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
    _common(p)

    h = sub.add_parser(
        "http", help="run a local HTTP proxy that adds tools for a remote (Streamable HTTP) "
                     "MCP server's resources and prompts",
        description="Forward a local URL to a remote MCP server's URL and add list_resources, "
                    "read_resource, list_prompts and get_prompt to its tool list, for clients "
                    "that connect by URL. The tools ask the server with the client's own "
                    "headers (session, Authorization). "
                    "Needs: pip install \"mcp-resource-tools[http]\". "
                    "Example: mcp-resource-tools http https://mcp.example.com/mcp --port 8080")
    h.add_argument("url", help="the server's MCP endpoint, e.g. https://mcp.example.com/mcp")
    h.add_argument("--port", type=int, default=8080, help="local port (default 8080)")
    h.add_argument("--host", default="127.0.0.1",
                   help="local address to listen on (default 127.0.0.1)")
    h.add_argument("--timeout", type=float, default=30.0, metavar="SECONDS",
                   help="give up on each request the added tools send to the server after "
                        "this long (default 30)")
    _common(h)
    args = parser.parse_args(argv)

    if args.prefix and not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", args.prefix):
        parser.error("--prefix may use letters, digits, _ . and - (up to 40)")
    if args.command == "http":
        if command:
            parser.error("http takes the server's URL, not a command after --")
        return _http(args, parser)
    if not command:
        parser.error("proxy needs the server command after --, e.g. "
                     "mcp-resource-tools proxy -- npx -y @acme/docs-server")
    log = _open_log(args, parser)

    from .proxy import run

    try:
        return run(command, groups=args.only, prefix=args.prefix, quiet=args.quiet, log=log,
                   max_chars=args.max_chars)
    finally:
        if log is not None:
            log.close()


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--only", action="append", choices=sorted(GROUPS), metavar="GROUP",
                   help="add tools only for resources or only for prompts (repeatable; "
                        "default: both)")
    p.add_argument("--prefix", default="", metavar="TEXT",
                   help="put TEXT in front of each added tool name, e.g. --prefix docs_ "
                        "gives docs_read_resource (for servers with tools of those names, or "
                        "several proxied servers in one client)")
    p.add_argument("--max-chars", type=_chars, default=DEFAULT_MAX_CHARS, metavar="N",
                   help="read_resource returns at most N characters of text per call; the "
                        "model reads the rest with its offset argument (default "
                        f"{DEFAULT_MAX_CHARS}; 0: no limit)")
    p.add_argument("--quiet", action="store_true", help="don't report on stderr")
    p.add_argument("--log", metavar="FILE", help="append reports to FILE, not stderr")


def _chars(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}")
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def _open_log(args: argparse.Namespace, parser: argparse.ArgumentParser) -> Optional[TextIO]:
    if not args.log:
        return None
    try:
        return open(os.path.expanduser(args.log), "a", encoding="utf-8", buffering=1)
    except OSError as exc:
        parser.error(f"can't open {args.log}: {exc.strerror}")
    return None


def build_app(url: str, *, groups: Optional[List[str]] = None, prefix: str = "",
              timeout: float = 30.0, quiet: bool = False, log: Optional[TextIO] = None,
              client: Any = None, max_chars: Optional[int] = DEFAULT_MAX_CHARS) -> Any:
    """The ``mcp-resource-tools http`` app: :class:`RemoteResourceTools` around a
    :class:`Forward` to ``url``."""
    from .forward import Forward, split_url
    from .remote import RemoteResourceTools

    origin, path = split_url(url)
    return RemoteResourceTools(Forward(origin, client=client), groups=groups, prefix=prefix,
                               timeout=timeout, path=path, quiet=quiet, log=log,
                               max_chars=max_chars)


def _http(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .forward import split_url

    try:
        _, path = split_url(args.url)
    except ValueError as exc:
        parser.error(str(exc))
    if args.timeout <= 0:
        parser.error("--timeout must be more than 0")
    try:
        import httpx  # noqa: F401
        import uvicorn
    except ImportError:
        print('mcp-resource-tools http needs extra packages: '
              'pip install "mcp-resource-tools[http]"', file=sys.stderr)
        return 2
    log = _open_log(args, parser)
    host = f"[{args.host}]" if ":" in args.host else args.host
    if not args.quiet:
        print(f"mcp-resource-tools: forwarding to {args.url}; point your client at "
              f"http://{host}:{args.port}{path}", file=log or sys.stderr, flush=True)
    app = build_app(args.url, groups=args.only, prefix=args.prefix, timeout=args.timeout,
                    quiet=args.quiet, log=log, max_chars=args.max_chars)
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        if log is not None:
            log.close()
    return 0
