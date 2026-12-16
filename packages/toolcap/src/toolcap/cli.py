"""toolcap proxy / toolcap http: page the oversized tool results of any MCP server."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Dict, List, Optional, TextIO

from . import __version__
from .core import Cap


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="toolcap",
        description="Keep MCP tool results under the client's token limit.")
    parser.add_argument("--version", action="version", version=f"toolcap {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser(
        "proxy", help="run an MCP server with its long tool results paged",
        description="Start the MCP server given after -- and sit between it and the client. "
                    "Tool results over the budget are split into pages the model can follow "
                    "with a cursor. Example: toolcap proxy --max-tokens 20000 -- "
                    "npx -y @playwright/mcp")
    _budget_args(p)
    h = sub.add_parser(
        "http", help="run a local HTTP proxy that pages a remote (Streamable HTTP) MCP "
                     "server's long tool results",
        description="Forward a local URL to a remote MCP server's URL and page its tool "
                    "results that are over the budget, for clients that connect by URL. "
                    "Needs: pip install \"toolcap[http]\". "
                    "Example: toolcap http http://localhost:6006/mcp --port 8080")
    h.add_argument("url", help="the server's MCP endpoint, e.g. https://mcp.example.com/mcp")
    h.add_argument("--port", type=int, default=8080, help="local port (default 8080)")
    h.add_argument("--host", default="127.0.0.1",
                   help="local address to listen on (default 127.0.0.1)")
    h.add_argument("--timeout", type=_positive, default=None, metavar="SECONDS",
                   help="give up on an upstream response after this long (default: no limit)")
    _budget_args(h)
    h.add_argument("--log", metavar="FILE", help="append reports to FILE, not stderr")
    args = parser.parse_args(argv)

    try:
        cap = Cap(args.max_tokens, cursor_param=args.cursor_param)
        tools = _tool_caps(args.tool, args.cursor_param)
    except ValueError as exc:
        parser.error(str(exc))
    if args.command == "http":
        if command:
            parser.error("http takes the server's URL, not a command after --")
        return _http(args, parser, cap, tools)
    if not command:
        parser.error("proxy needs the server command after --, e.g. "
                     "toolcap proxy -- npx -y @acme/server")
    from .proxy import run
    return run(command, cap, trim=args.trim, quiet=args.quiet, tools=tools)


def _budget_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--max-tokens", type=int, default=None,
                   help="budget for one result (default: TOOLCAP_MAX_TOKENS, else 20000)")
    p.add_argument("--cursor-param", default="cursor",
                   help="name of the parameter added to each tool (default: cursor)")
    p.add_argument("--trim", action="store_true",
                   help="cut long results to fit instead of paging them (adds no parameter)")
    p.add_argument("--tool", action="append", default=[], metavar="NAME=TOKENS|off",
                   help="budget for one tool, overriding --max-tokens; 'off' passes that tool "
                        "through untouched (no cursor parameter). Repeat for more tools")
    p.add_argument("--quiet", action="store_true", help="don't log cut results")


def _positive(value: str) -> float:
    try:
        n = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {value!r}") from None
    if n <= 0:
        raise argparse.ArgumentTypeError("must be more than 0")
    return n


def _tool_caps(specs: List[str], cursor_param: str) -> Dict[str, Optional[Cap]]:
    tools: Dict[str, Optional[Cap]] = {}
    for spec in specs:
        name, sep, value = spec.rpartition("=")
        if not sep or not name:
            raise ValueError(f"--tool needs NAME=TOKENS or NAME=off, got {spec!r}")
        value = value.strip().lower()
        if value == "off":
            tools[name] = None
            continue
        try:
            tokens = int(value.replace("_", "").replace(",", ""))
        except ValueError:
            raise ValueError(f"--tool {spec!r}: {value!r} is not a number of tokens or 'off'") from None
        tools[name] = Cap(tokens, cursor_param=cursor_param)
    return tools


def build_app(url: str, *, max_tokens: Optional[int] = None, cursor_param: str = "cursor",
              trim: bool = False, tools: Optional[Dict[str, Optional[int]]] = None,
              quiet: bool = False, log: Optional[TextIO] = None,
              timeout: Optional[float] = None, client: Any = None) -> Any:
    """The ``toolcap http`` app: :class:`ToolCap` around a :class:`Forward` to ``url``."""
    from .forward import Forward, split_url
    from .remote import ToolCap

    origin, path = split_url(url)
    return ToolCap(Forward(origin, client=client, timeout=timeout), max_tokens=max_tokens,
                   cursor_param=cursor_param, trim=trim, tools=tools, path=path, quiet=quiet,
                   log=log)


def _http(args: argparse.Namespace, parser: argparse.ArgumentParser, cap: Cap,
          tools: Dict[str, Optional[Cap]]) -> int:
    from .forward import split_url

    try:
        _, path = split_url(args.url)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        import httpx  # noqa: F401
        import uvicorn
    except ImportError:
        print('toolcap http needs extra packages: pip install "toolcap[http]"', file=sys.stderr)
        return 2
    log: Optional[TextIO] = None
    if args.log:
        try:
            log = open(os.path.expanduser(args.log), "a", encoding="utf-8", buffering=1)
        except OSError as exc:
            parser.error(f"can't open {args.log}: {exc.strerror}")
    host = f"[{args.host}]" if ":" in args.host else args.host
    print(f"toolcap: forwarding to {args.url}, tool results over {cap.max_tokens:,} tokens "
          f"{'cut' if args.trim else 'paged'}; point your client at "
          f"http://{host}:{args.port}{path}", file=sys.stderr, flush=True)
    budgets = {name: (None if c is None else c.max_tokens) for name, c in tools.items()}
    app = build_app(args.url, max_tokens=cap.max_tokens, cursor_param=args.cursor_param,
                    trim=args.trim, tools=budgets, quiet=args.quiet, log=log,
                    timeout=args.timeout)
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        if log is not None:
            log.close()
    return 0
