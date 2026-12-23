"""flatresult: make MCP tool results readable by clients that only show text blocks."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, List, Optional, TextIO

from . import __version__
from .core import DEFAULT_MAX_TEXT, STRUCTURED_MODES, flatten


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="flatresult",
        description="Rewrite MCP tool results (structuredContent without text, resource_link, "
                    "embedded resources, audio) into text and image blocks every client shows.")
    parser.add_argument("--version", action="version", version=f"flatresult {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "proxy", help="run a stdio MCP server and flatten the result of every tool call",
        description="Start the MCP server given after -- and sit between it and the client. "
                    "Tool results whose data is only in structuredContent, resource_link "
                    "blocks, embedded resources or audio get text (or image) blocks the "
                    "client can show. Linked resources are read from the server and put "
                    "inline. Example: flatresult proxy -- npx -y mcp-remote "
                    "https://mcp.example.com/mcp")
    _common(p)
    _proxy_common(p)

    h = sub.add_parser(
        "http", help="run a local HTTP proxy that flattens a remote (Streamable HTTP) MCP "
                     "server's tool results",
        description="Forward a local URL to a remote MCP server's URL and flatten the result "
                    "of every tool call, for clients and agent platforms that connect by URL. "
                    "Linked resources are read from the server with the client's own headers. "
                    "Needs: pip install \"flatresult[http]\". "
                    "Example: flatresult http https://mcp.example.com/mcp --port 8080")
    h.add_argument("url", help="the server's MCP endpoint, e.g. https://mcp.example.com/mcp")
    h.add_argument("--port", type=int, default=8080, help="local port (default 8080)")
    h.add_argument("--host", default="127.0.0.1",
                   help="local address to listen on (default 127.0.0.1)")
    h.add_argument("--upstream-timeout", type=float, default=None, metavar="SECONDS",
                   help="give up on an upstream response after this long (default: no limit)")
    _common(h)
    _proxy_common(h)

    c = sub.add_parser(
        "check", help="flatten one tool result (JSON) and print it",
        description="Read a tools/call result, or a whole JSON-RPC response, from FILE or "
                    "stdin, print the flattened result and list each rewrite on stderr. Exit "
                    "code 0 when every client can already read it, 2 when it was rewritten.")
    _common(c)
    c.add_argument("file", nargs="?", metavar="FILE", help="the result as JSON (default: stdin)")
    args = parser.parse_args(argv)

    if args.command == "check":
        return _check(args, parser)
    if args.max_links < 0:
        parser.error("--max-links must be 0 or more")
    if args.command == "http":
        if command:
            parser.error("http takes the server's URL, not a command after --")
        return _http(args, parser)
    if not command:
        parser.error("proxy needs the server command after --, e.g. "
                     "flatresult proxy -- npx -y @acme/server")
    from .proxy import run

    log = _open_log(args, parser)
    try:
        return run(command, keep=args.keep, inline=not args.no_inline,
                   max_links=args.max_links, max_text=args.max_text, timeout=args.timeout,
                   quiet=args.quiet, structured=args.structured, join=args.join, log=log)
    finally:
        if log is not None:
            log.close()


def _proxy_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--no-inline", action="store_true",
                   help="don't read linked resources; turn each link into a text line")
    p.add_argument("--max-links", type=int, default=5, metavar="N",
                   help="read at most N linked resources per result (default 5)")
    p.add_argument("--timeout", type=float, default=10.0, metavar="SECONDS",
                   help="send the result without link contents if the server has not "
                        "answered resources/read by then (default 10)")
    p.add_argument("--quiet", action="store_true", help="don't report rewrites on stderr")
    p.add_argument("--log", metavar="FILE", help="append rewrite reports to FILE, not stderr")


def _open_log(args: argparse.Namespace, parser: argparse.ArgumentParser) -> Optional[TextIO]:
    if not args.log:
        return None
    try:
        return open(os.path.expanduser(args.log), "a", encoding="utf-8", buffering=1)
    except OSError as exc:
        parser.error(f"can't open {args.log}: {exc.strerror}")
    return None


def build_app(url: str, *, keep: bool = False, inline: bool = True, max_links: int = 5,
              max_text: int = DEFAULT_MAX_TEXT, structured: str = "missing", join: bool = False,
              timeout: float = 10.0, quiet: bool = False, log: Optional[TextIO] = None,
              upstream_timeout: Optional[float] = None, client: Any = None) -> Any:
    """The ``flatresult http`` app: :class:`FlatResult` around a :class:`Forward` to ``url``."""
    from .forward import Forward, split_url
    from .remote import FlatResult

    origin, path = split_url(url)
    return FlatResult(Forward(origin, client=client, timeout=upstream_timeout), keep=keep,
                      inline=inline, max_links=max_links, max_text=max_text,
                      structured=structured, join=join, timeout=timeout, path=path, quiet=quiet, log=log)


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
        print('flatresult http needs extra packages: pip install "flatresult[http]"',
              file=sys.stderr)
        return 2
    log = _open_log(args, parser)
    host = f"[{args.host}]" if ":" in args.host else args.host
    print(f"flatresult: forwarding to {args.url}; point your client at "
          f"http://{host}:{args.port}{path}", file=sys.stderr, flush=True)
    app = build_app(args.url, keep=args.keep, inline=not args.no_inline,
                    max_links=args.max_links, max_text=args.max_text,
                    structured=args.structured, join=args.join, timeout=args.timeout,
                    quiet=args.quiet,
                    log=log, upstream_timeout=args.upstream_timeout)
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        if log is not None:
            log.close()
    return 0


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--keep", action="store_true",
                   help="keep the original blocks and add the text after them (for clients "
                        "that skip unknown blocks instead of failing on them)")
    p.add_argument("--max-text", type=int, default=DEFAULT_MAX_TEXT, metavar="CHARS",
                   help=f"cut resource text put inline after CHARS characters "
                        f"(default {DEFAULT_MAX_TEXT:,})")
    p.add_argument("--structured", choices=STRUCTURED_MODES, default="missing",
                   help="when to add the JSON of structuredContent as a text block: missing "
                        "(default) when the result has no text block; always also after a "
                        "text block that only summarises it, unless a text block already "
                        "holds the same JSON; off never")
    p.add_argument("--join", action="store_true",
                   help="put all text blocks of a result into one (for clients such as "
                        "Gemini that read only one text block)")


def _check(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.file:
        try:
            with open(os.path.expanduser(args.file), encoding="utf-8") as fh:
                text = fh.read()
        except OSError as exc:
            parser.error(f"can't read {args.file}: {exc.strerror}")
    else:
        text = sys.stdin.read()
    try:
        doc: Any = json.loads(text)
    except ValueError as exc:
        parser.error(f"input is not JSON: {exc}")
    if isinstance(doc, dict) and isinstance(doc.get("result"), dict) and "jsonrpc" in doc:
        doc = doc["result"]
    flat = flatten(doc, keep=args.keep, max_text=args.max_text,
                   structured=args.structured, join=args.join)
    for change in flat.changes:
        print(f"rewrote {change}", file=sys.stderr)
    print(json.dumps(flat.result, ensure_ascii=False, indent=2))
    return 2 if flat.changed else 0
