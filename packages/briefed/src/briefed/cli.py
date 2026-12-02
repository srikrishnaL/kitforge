"""briefed: deliver an MCP server's instructions to clients that drop them."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
from typing import Any, List, Optional

from . import __version__
from .core import DEFAULT_TOOL_NAME, INLINE_LIMIT, MODES, Brief


def _text(value: Optional[str], parser: argparse.ArgumentParser) -> Optional[str]:
    """``@file`` reads a file, ``-`` is not allowed (stdin is the MCP channel), else literal."""
    if value is None:
        return None
    if value.startswith("@"):
        try:
            with open(os.path.expanduser(value[1:]), encoding="utf-8") as fh:
                return fh.read()
        except OSError as exc:
            parser.error(f"can't read {value[1:]}: {exc.strerror}")
    return value


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="briefed",
        description="Deliver an MCP server's instructions to clients that drop or cut them, "
                    "by folding them into the tool list.")
    parser.add_argument("--version", action="version", version=f"briefed {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "proxy", help="run a stdio MCP server with its instructions folded into the tool list",
        description="Start the MCP server given after -- and sit between it and the client. "
                    "The server's instructions (or your own) reach the model through the tool "
                    "list. Example: briefed proxy -- npx -y @acme/server")
    _brief_options(p)

    h = sub.add_parser(
        "http", help="run a local HTTP proxy in front of a remote (Streamable HTTP) MCP server",
        description="Forward every request to the MCP server at URL, with its instructions "
                    "(or your own) folded into the tool list. Point the client at the printed "
                    "local URL. Needs: pip install \"briefed[http]\". "
                    "Example: briefed http https://mcp.example.com/mcp --port 8080")
    h.add_argument("url", help="the server's MCP endpoint, e.g. https://mcp.example.com/mcp")
    h.add_argument("--host", default="127.0.0.1", help="address to listen on (default 127.0.0.1)")
    h.add_argument("--port", type=int, default=8080, help="port to listen on (default 8080)")
    h.add_argument("--timeout", type=float, default=None,
                   help="upstream read timeout in seconds (default: none, for SSE streams)")
    _brief_options(h)

    s = sub.add_parser(
        "show", help="print the instructions a stdio MCP server sends, and how big they are",
        description="Start the MCP server given after --, run the initialize handshake, and "
                    "print its instructions. Exits 1 if it sends none.")
    s.add_argument("--json", action="store_true", help="print a JSON report instead")
    s.add_argument("--timeout", type=float, default=30.0,
                   help="seconds to wait for the initialize reply (default 30)")
    args = parser.parse_args(argv)

    if args.command == "http":
        if command:
            parser.error("http takes the server's URL, not a command after --")
        return _http(args, parser, _brief(args, parser))
    if not command:
        parser.error(f"{args.command} needs the server command after --, e.g. "
                     f"briefed {args.command} -- npx -y @acme/server")
    if args.command == "show":
        return _show(command, args.json, args.timeout)

    brief = _brief(args, parser)
    from .proxy import run
    return run(command, brief, keep=not args.move)


def _brief_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--mode", choices=MODES, default="tool",
                   help="tool: add a tool that returns the instructions (default); "
                        "inline: put them at the top of one tool's description")
    p.add_argument("--instructions", metavar="TEXT|@FILE",
                   help="use these instructions instead of the server's")
    p.add_argument("--add", metavar="TEXT|@FILE",
                   help="add this text after the server's instructions")
    p.add_argument("--tool-name", default=DEFAULT_TOOL_NAME,
                   help=f"name of the added tool (default: {DEFAULT_TOOL_NAME})")
    p.add_argument("--target", metavar="TOOL",
                   help="inline mode: the tool whose description gets them (default: the first)")
    p.add_argument("--no-hint", action="store_true",
                   help="tool mode: don't add the 'call it first' line to each description")
    p.add_argument("--move", action="store_true",
                   help="also remove the instructions from the initialize result, so clients "
                        "that do read them don't get them twice")


def _brief(args: argparse.Namespace, parser: argparse.ArgumentParser) -> Brief:
    try:
        return Brief(_text(args.instructions, parser), mode=args.mode, tool_name=args.tool_name,
                     target=args.target, hint=not args.no_hint, extra=_text(args.add, parser))
    except ValueError as exc:
        parser.error(str(exc))
        raise  # unreachable: parser.error exits


def build_app(url: str, brief: Optional[Brief] = None, *, keep: bool = True,
              timeout: Optional[float] = None, client: Any = None) -> Any:
    """The ``briefed http`` app: :class:`Briefed` around a :class:`Forward` to ``url``."""
    from .asgi import Briefed
    from .forward import Forward, split_url

    origin, path = split_url(url)
    app = Briefed(Forward(origin, client=client, timeout=timeout), keep=keep, path=path)
    if brief is not None:
        app.brief = brief
    return app


def _http(args: argparse.Namespace, parser: argparse.ArgumentParser, brief: Brief) -> int:
    from .forward import split_url

    try:
        _, path = split_url(args.url)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        import httpx  # noqa: F401
        import uvicorn
    except ImportError:
        print('briefed http needs extra packages: pip install "briefed[http]"', file=sys.stderr)
        return 2
    host = f"[{args.host}]" if ":" in args.host else args.host
    print(f"briefed: forwarding to {args.url}; point your client at "
          f"http://{host}:{args.port}{path}", file=sys.stderr, flush=True)
    app = build_app(args.url, brief, keep=not args.move, timeout=args.timeout)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def _show(command: List[str], as_json: bool, timeout: float) -> int:
    exe = shutil.which(command[0]) or command[0]
    try:
        proc = subprocess.Popen([exe] + command[1:], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE)
    except OSError as exc:
        print(f"briefed: can't start {command[0]}: {exc}", file=sys.stderr)
        return 127
    assert proc.stdin and proc.stdout
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "briefed", "version": __version__}}}
    found: dict = {}

    def read() -> None:
        assert proc.stdout
        for line in iter(proc.stdout.readline, b""):
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("id") == 1 and "method" not in msg:
                found["reply"] = msg
                return

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        proc.stdin.write((json.dumps(init) + "\n").encode())
        proc.stdin.flush()
    except OSError:
        pass
    reader.join(timeout)
    try:
        proc.stdin.close()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()

    reply = found.get("reply")
    if reply is None:
        print("briefed: the server did not answer initialize "
              f"within {timeout:g}s", file=sys.stderr)
        return 2
    result = reply.get("result") if isinstance(reply.get("result"), dict) else {}
    text = result.get("instructions") if isinstance(result.get("instructions"), str) else ""
    info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
    report = {"server": info.get("name"), "version": info.get("version"),
              "characters": len(text), "bytes": len(text.encode("utf-8")),
              "instructions": text}
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if text.strip() else 1
    name = report["server"] or command[0]
    if not text.strip():
        print(f"{name} sends no instructions.")
        return 1
    print(f"{name} sends {len(text):,} characters of instructions:\n")
    print(text)
    print()
    if len(text) > INLINE_LIMIT:
        print(f"Note: over {INLINE_LIMIT:,} characters. Clients that cut long descriptions would "
              "cut these too in inline mode; use the default tool mode.")
    print("Clients that drop instructions will get them with: briefed proxy -- "
          + " ".join(command))
    return 0
