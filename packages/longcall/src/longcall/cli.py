"""longcall: keep slow MCP tool calls from failing on the client's timeout."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Dict, List, Optional

from . import __version__
from .keeper import RESULT_TOOL


def _seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of seconds: {text!r}")
    if value <= 0:
        raise argparse.ArgumentTypeError("must be more than 0 seconds")
    return value


def _tools(specs: List[str], parser: argparse.ArgumentParser) -> Dict[str, Optional[float]]:
    out: Dict[str, Optional[float]] = {}
    for spec in specs:
        name, sep, value = spec.rpartition("=")
        if not sep or not name:
            parser.error(f"--tool wants NAME=SECONDS or NAME=off, got {spec!r}")
        if value.strip().lower() == "off":
            out[name] = None
            continue
        try:
            out[name] = _seconds(value)
        except argparse.ArgumentTypeError as exc:
            parser.error(f"--tool {spec}: {exc}")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="longcall",
        description="Keep slow MCP tool calls from failing on the client's timeout "
                    "(\"MCP error -32001: Request timed out\", \"No result received ... after "
                    "waiting 4 minutes\").")
    parser.add_argument("--version", action="version", version=f"longcall {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser(
        "proxy", help="run a stdio MCP server and answer slow tool calls before the client "
                      "gives up",
        description="Start the MCP server given after -- and sit between it and the client. "
                    "A tool call still running after --timeout seconds is answered with a job "
                    f"id; the model gets the real result later from the {RESULT_TOOL} tool "
                    "the proxy adds. With --mode error the call is cancelled and the model "
                    "gets an error that names the timeout instead. "
                    "Example: longcall proxy --timeout 50 -- npx -y @acme/server")
    _options(p)
    h = sub.add_parser(
        "http", help="run a local HTTP proxy in front of a remote (Streamable HTTP) MCP server",
        description="Forward every request to the MCP server at URL and answer slow tool "
                    "calls before the client gives up, as proxy does. Point the client at the "
                    "printed local URL. Needs: pip install \"longcall[http]\". "
                    "Example: longcall http https://mcp.example.com/mcp --port 8080")
    h.add_argument("url", help="the server's MCP endpoint, e.g. https://mcp.example.com/mcp")
    h.add_argument("--host", default="127.0.0.1", help="address to listen on (default 127.0.0.1)")
    h.add_argument("--port", type=int, default=8080, help="port to listen on (default 8080)")
    _options(h)
    args = parser.parse_args(argv)

    if args.command == "http" and command:
        parser.error("http takes the server's URL, not a command after --")
    if args.command == "proxy" and not command:
        parser.error("proxy needs the server command after --, e.g. "
                     "longcall proxy -- npx -y @acme/server")
    if args.keep < 1:
        parser.error("--keep must be at least 1")
    tools = _tools(args.tool, parser)
    log = None
    if args.log:
        try:
            log = open(os.path.expanduser(args.log), "a", encoding="utf-8", buffering=1)
        except OSError as exc:
            parser.error(f"can't open {args.log}: {exc.strerror}")
    options = dict(timeout=args.timeout, tools=tools, mode=args.mode,
                   cancel_after=args.cancel_after, wait=args.wait, keep=args.keep,
                   result_tool=args.result_tool, quiet=args.quiet, log=log)
    try:
        if args.command == "http":
            return _http(args, parser, options)
        from .proxy import run

        return run(command, **options)
    finally:
        if log is not None:
            log.close()


def _options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--timeout", type=_seconds, default=50.0, metavar="SECONDS",
                   help="answer a call still running after this long (default 50, under the "
                        "60-second request timeout of many clients)")
    p.add_argument("--tool", action="append", default=[], metavar="NAME=SECONDS|off",
                   help="a different timeout for one tool, or off to pass its calls through "
                        "untouched (repeatable)")
    p.add_argument("--mode", choices=("background", "error"), default="background",
                   help="background (default): keep the call running and return a job id; "
                        "error: cancel it and return an error the model can read")
    p.add_argument("--cancel-after", type=_seconds, metavar="SECONDS",
                   help="background mode: cancel a call still running after this long in all "
                        "(default: never)")
    p.add_argument("--wait", type=_seconds, metavar="SECONDS",
                   help=f"longest time one {RESULT_TOOL} call waits for a result "
                        "(default and maximum: --timeout)")
    p.add_argument("--keep", type=int, default=100, metavar="N",
                   help="finished results to keep for the model to fetch (default 100)")
    p.add_argument("--result-tool", default=RESULT_TOOL, metavar="NAME",
                   help=f"name of the added tool (default {RESULT_TOOL})")
    p.add_argument("--quiet", action="store_true", help="don't report on stderr")
    p.add_argument("--log", metavar="FILE", help="append reports to FILE, not stderr")


def _http(args: argparse.Namespace, parser: argparse.ArgumentParser, options: dict) -> int:
    from .forward import split_url

    try:
        _, path = split_url(args.url)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        import httpx  # noqa: F401
        import uvicorn
    except ImportError:
        print('longcall http needs extra packages: pip install "longcall[http]"',
              file=sys.stderr)
        return 2
    from .keeper import Keeper
    from .remote import Longcall

    host = f"[{args.host}]" if ":" in args.host else args.host
    app = Longcall(args.url, Keeper(**options))
    if not args.quiet:
        print(f"longcall: forwarding to {args.url}; point your client at "
              f"http://{host}:{args.port}{path}", file=sys.stderr, flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0
