"""mcp-outputguard: stop MCP clients rejecting tool results that don't match outputSchema."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, List, Optional, TextIO

from . import __version__
from .core import guard, problems, relax
from .proxy import SCHEMA_MODES


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="mcp-outputguard",
        description="Fix 'Structured content does not match the tool's output schema' "
                    "(-32602): relax the output schemas an MCP server lists and repair its "
                    "tool results so clients accept them.")
    parser.add_argument("--version", action="version", version=f"mcp-outputguard {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "proxy", help="run a stdio MCP server and keep its tool results acceptable to the client",
        description="Start the MCP server given after -- and sit between it and the client. "
                    "Output schemas in tools/list are relaxed (extra and missing fields, null, "
                    "formats are accepted), and each tool result is repaired to match the "
                    "schema the client got. Example: mcp-outputguard proxy -- npx -y "
                    "mcp-remote https://mcp.example.com/mcp")
    _proxy_options(p)

    h = sub.add_parser(
        "http", help="run a local HTTP proxy that keeps a remote (Streamable HTTP) MCP "
                     "server's tool results acceptable to the client",
        description="Forward a local URL to a remote MCP server's URL, relax the output "
                    "schemas it lists and repair its tool results, for clients and agent "
                    "platforms that connect by URL. Needs: pip install "
                    "\"mcp-outputguard[http]\". Example: mcp-outputguard http "
                    "https://mcp.example.com/mcp --port 8080")
    h.add_argument("url", help="the server's MCP endpoint, e.g. https://mcp.example.com/mcp")
    h.add_argument("--port", type=int, default=8080, help="local port (default 8080)")
    h.add_argument("--host", default="127.0.0.1",
                   help="local address to listen on (default 127.0.0.1)")
    h.add_argument("--upstream-timeout", type=float, default=None, metavar="SECONDS",
                   help="give up on an upstream response after this long (default: no limit)")
    _proxy_options(h)

    c = sub.add_parser(
        "check", help="check one tool result against a tool's output schema",
        description="List every way a tool result breaks the tool's output schema (as SDK "
                    "clients check it) on stderr, and print the repaired result the proxy "
                    "would send. Exit code 0 when it already matches, 2 when it does not.")
    c.add_argument("schema", metavar="SCHEMA",
                   help="a JSON file with the output schema, a tool from tools/list, or a "
                        "whole tools/list result (then give --tool)")
    c.add_argument("result", nargs="?", metavar="RESULT",
                   help="a JSON file with the tools/call result, its JSON-RPC response, or just "
                        "the structuredContent (default: stdin)")
    c.add_argument("--tool", metavar="NAME", help="which tool, when SCHEMA lists several")
    c.add_argument("--no-null", action="store_true",
                   help="repair against the relaxed schema without null for every value")

    r = sub.add_parser("relax", help="print the relaxed form of an output schema",
                       description="Print the schema the proxy gives clients instead of SCHEMA.")
    r.add_argument("schema", metavar="SCHEMA", help="as for check (default: stdin)", nargs="?")
    r.add_argument("--tool", metavar="NAME", help="which tool, when SCHEMA lists several")
    r.add_argument("--no-null", action="store_true", help="don't allow null for every value")
    args = parser.parse_args(argv)

    if args.command == "check":
        return _check(args, parser)
    if args.command == "relax":
        schema = _schema(_load(args.schema, parser), args.tool, parser)
        print(json.dumps(relax(schema, nullable=not args.no_null), ensure_ascii=False, indent=2))
        return 0
    if args.command == "http":
        if command:
            parser.error("http takes the server's URL, not a command after --")
        return _http(args, parser)
    if not command:
        parser.error("proxy needs the server command after --, e.g. "
                     "mcp-outputguard proxy -- npx -y @acme/server")
    from .proxy import run

    log = _open_log(args.log, parser)
    try:
        return run(command, schemas=args.schemas, nullable=not args.no_null,
                   quiet=args.quiet, log=log)
    finally:
        if log is not None:
            log.close()


def _proxy_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--schemas", choices=SCHEMA_MODES, default="relax",
                   help="what to do with each tool's outputSchema in tools/list: relax "
                        "(default), strip (remove it, so the client checks nothing) or keep")
    p.add_argument("--no-null", action="store_true",
                   help="when relaxing, don't also allow null for every typed value")
    p.add_argument("--quiet", action="store_true", help="don't report rewrites on stderr")
    p.add_argument("--log", metavar="FILE", help="append rewrite reports to FILE, not stderr")


def build_app(url: str, *, schemas: str = "relax", nullable: bool = True, quiet: bool = False,
              log: Optional[TextIO] = None, upstream_timeout: Optional[float] = None,
              client: Any = None) -> Any:
    """The ``mcp-outputguard http`` app: :class:`OutputGuard` around a :class:`Forward`."""
    from .forward import Forward, split_url
    from .remote import OutputGuard

    origin, path = split_url(url)
    return OutputGuard(Forward(origin, client=client, timeout=upstream_timeout),
                       schemas=schemas, nullable=nullable, path=path, quiet=quiet, log=log)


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
        print('mcp-outputguard http needs extra packages: pip install "mcp-outputguard[http]"',
              file=sys.stderr)
        return 2
    log = _open_log(args.log, parser)
    host = f"[{args.host}]" if ":" in args.host else args.host
    print(f"mcp-outputguard: forwarding to {args.url}; point your client at "
          f"http://{host}:{args.port}{path}", file=sys.stderr, flush=True)
    app = build_app(args.url, schemas=args.schemas, nullable=not args.no_null,
                    quiet=args.quiet, log=log, upstream_timeout=args.upstream_timeout)
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        if log is not None:
            log.close()
    return 0


def _open_log(path: Optional[str], parser: argparse.ArgumentParser) -> Optional[TextIO]:
    if not path:
        return None
    try:
        return open(os.path.expanduser(path), "a", encoding="utf-8", buffering=1)
    except OSError as exc:
        parser.error(f"can't open {path}: {exc.strerror}")
    return None


def _load(path: Optional[str], parser: argparse.ArgumentParser) -> Any:
    if path and path != "-":
        try:
            with open(os.path.expanduser(path), encoding="utf-8") as fh:
                text = fh.read()
        except OSError as exc:
            parser.error(f"can't read {path}: {exc.strerror}")
    else:
        text = sys.stdin.read()
    try:
        doc = json.loads(text)
    except ValueError as exc:
        parser.error(f"{path or 'stdin'} is not JSON: {exc}")
    if isinstance(doc, dict) and "jsonrpc" in doc and isinstance(doc.get("result"), dict):
        doc = doc["result"]
    return doc


def _schema(doc: Any, tool: Optional[str], parser: argparse.ArgumentParser) -> Any:
    if isinstance(doc, dict) and isinstance(doc.get("tools"), list):
        tools = [t for t in doc["tools"] if isinstance(t, dict)]
        if tool is None:
            with_schema = [t for t in tools if isinstance(t.get("outputSchema"), dict)]
            if len(with_schema) != 1:
                names = ", ".join(str(t.get("name")) for t in with_schema) or "none"
                parser.error(f"the list has {len(with_schema)} tools with an output schema "
                             f"({names}); pick one with --tool")
            doc = with_schema[0]
        else:
            match = [t for t in tools if t.get("name") == tool]
            if not match:
                parser.error(f"no tool named {tool!r} in the list")
            doc = match[0]
    if isinstance(doc, dict) and "name" in doc and ("inputSchema" in doc or "outputSchema" in doc):
        if not isinstance(doc.get("outputSchema"), dict):
            parser.error(f"tool {doc['name']!r} has no output schema")
        doc = doc["outputSchema"]
    if not isinstance(doc, dict):
        parser.error("the schema must be a JSON object")
    return doc


def _check(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    schema = _schema(_load(args.schema, parser), args.tool, parser)
    doc = _load(args.result, parser)
    is_result = isinstance(doc, dict) and any(
        k in doc for k in ("content", "structuredContent", "isError"))
    if not is_result:
        doc = {"content": [], "structuredContent": doc}
    found: List[str] = []
    if doc.get("isError") is True:
        if "structuredContent" in doc:
            found.append("isError result has structuredContent (TypeScript SDK 1.x clients "
                         "check it against the success schema)")
    elif doc.get("structuredContent") is None:
        found.append("no structuredContent, but the tool has an output schema")
    else:
        found = problems(doc["structuredContent"], schema)
    for line in found:
        print(line, file=sys.stderr)
    fixed = guard(doc, relax(schema, nullable=not args.no_null))
    print(json.dumps(fixed.result if is_result else fixed.result.get("structuredContent"),
                     ensure_ascii=False, indent=2))
    return 2 if found else 0
