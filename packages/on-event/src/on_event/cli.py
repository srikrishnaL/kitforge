"""mcp-on-event: run a command when an MCP server emits an event (MCP Events, SEP-3415)."""

from __future__ import annotations

import argparse
import json
import re
import signal
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import __version__
from .rpc import Client, McpError, NotSupported, TransportError, connect
from .runner import Handler, HandlerFailed, Terminated, Watcher
from .state import State

EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_TERMINATED = 3

_UNITS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}


def duration(text: str) -> float:
    """Seconds from ``500ms``, ``30s``, ``5m``, ``2h``, ``1d`` or a plain number of seconds."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)?\s*", text)
    if not m:
        raise argparse.ArgumentTypeError(f"not a duration: {text!r} (use 30s, 5m, 2h, 500ms)")
    return float(m.group(1)) * _UNITS[m.group(2) or "s"]


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}")
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _header(text: str) -> Tuple[str, str]:
    name, sep, value = text.partition(":")
    if not sep or not name.strip():
        raise argparse.ArgumentTypeError(f"not a header: {text!r} (use 'Name: value')")
    return name.strip(), value.strip()


def _argument(text: str) -> Tuple[str, Any]:
    key, sep, raw = text.partition("=")
    if not sep or not key:
        raise argparse.ArgumentTypeError(f"not key=value: {text!r}")
    try:
        value = json.loads(raw)
    except ValueError:
        value = raw
    return key, value


def _logger(quiet: bool) -> Callable[[str], None]:
    def log(text: str) -> None:
        if not quiet:
            print(f"mcp-on-event: {text}", file=sys.stderr, flush=True)
    return log


def _split(argv: Sequence[str]) -> Tuple[List[str], List[str]]:
    argv = list(argv)
    if "--" in argv:
        i = argv.index("--")
        return argv[:i], argv[i + 1:]
    return argv, []


def _server_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--url", help="Streamable HTTP endpoint of a remote server "
                                 "(otherwise give the stdio server command after --)")
    p.add_argument("--header", action="append", type=_header, default=[], metavar="'NAME: VALUE'",
                   help="HTTP header to send, e.g. 'Authorization: Bearer ...' (repeatable)")
    p.add_argument("--connect-timeout", type=duration, default=30.0, metavar="DURATION",
                   help="how long to wait for the server's answers (default 30s)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp-on-event",
        description="Run a command when an MCP server emits an event (MCP Events, SEP-3415). "
                    "Give the server as --url URL or after -- as a stdio command.",
    )
    parser.add_argument("--version", action="version", version=f"mcp-on-event {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    lst = sub.add_parser("list", help="show the event types a server offers",
                         description="Show the event types a server offers, with their "
                                     "delivery modes and subscription arguments.")
    _server_options(lst)
    lst.add_argument("--json", action="store_true", help="print the event types as JSON")

    w = sub.add_parser(
        "watch", help="subscribe to one event type and run a command for each event",
        description="Subscribe to one event type and run a command for each new event. The "
                    "event is passed as JSON on the command's stdin and in MCP_EVENT_* "
                    "environment variables, never in its command line. Without --exec, each "
                    "event is printed as one JSON line.")
    w.add_argument("event", help="event type name, as `list` shows it")
    w.add_argument("--arg", action="append", type=_argument, default=[], metavar="KEY=VALUE",
                   help="subscription argument; the value is JSON if it parses, else text "
                        "(repeatable)")
    w.add_argument("--args-json", metavar="JSON", help="all subscription arguments as one JSON object")
    w.add_argument("--exec", dest="exec_cmd", metavar="COMMAND",
                   help="shell command to run per event (default: print each event as JSON)")
    w.add_argument("--mode", choices=("auto", "poll", "push"), default="auto",
                   help="delivery: push (events/stream) when offered, else poll (default auto)")
    w.add_argument("--once", action="store_true",
                   help="poll until caught up, run the command for new events, then exit "
                        "(for cron and CI)")
    w.add_argument("--state", metavar="FILE",
                   help="where the cursor and handled event ids are kept (default: one file "
                        "per subscription under ~/.local/state/mcp-on-event)")
    w.add_argument("--reset", action="store_true",
                   help="forget the saved cursor and start from now")
    w.add_argument("--max-age", type=duration, metavar="DURATION",
                   help="after a long break, replay at most this much history (e.g. 1h)")
    w.add_argument("--max-events", type=_positive_int, metavar="N",
                   help="ask for at most N events per poll")
    w.add_argument("--min-interval", type=duration, default=1.0, metavar="DURATION",
                   help="never poll more often than this, whatever the server suggests "
                        "(default 1s)")
    w.add_argument("--heartbeat", type=duration, metavar="DURATION",
                   help="push: heartbeat interval to ask for (the server decides; default 30s)")
    w.add_argument("--timeout", type=duration, metavar="DURATION",
                   help="stop the command if it runs longer than this")
    w.add_argument("--on-error", choices=("continue", "stop"), default="continue",
                   help="when the command fails: log it and go on (default), or exit 1 without "
                        "moving the cursor past the event, so the next run tries it again")
    w.add_argument("--on-gap", metavar="COMMAND",
                   help="shell command to run when the server says events were skipped "
                        "(truncated: true), e.g. to re-read state with tools")
    w.add_argument("--quiet", action="store_true", help="no log lines on stderr")
    _server_options(w)
    return parser


def _connector(args: argparse.Namespace, server_argv: List[str]) -> Tuple[Callable[[], Client], str]:
    headers = dict(args.header)
    if args.url and server_argv:
        raise SystemExit("mcp-on-event: give --url or a server command after --, not both")
    if not args.url and not server_argv:
        raise SystemExit("mcp-on-event: no server: give --url URL or -- <server command>")
    label = args.url or " ".join(server_argv)

    def make() -> Client:
        return connect(server_argv or None, args.url, headers, args.connect_timeout)
    return make, label


def _describe_args(schema: Any) -> str:
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict) or not props:
        return ""
    required = set(schema.get("required") or [])
    parts = []
    for key, prop in props.items():
        prop = prop if isinstance(prop, dict) else {}
        kind = prop.get("type") or ("enum" if "enum" in prop else "any")
        if "enum" in prop:
            kind = "|".join(map(str, prop["enum"]))
        bits = [str(kind)]
        if key in required:
            bits.append("required")
        if "default" in prop:
            bits.append(f"default {json.dumps(prop['default'])}")
        parts.append(f"{key} ({', '.join(bits)})")
    return ", ".join(parts)


def cmd_list(args: argparse.Namespace, server_argv: List[str]) -> int:
    make, _ = _connector(args, server_argv)
    with make() as client:
        if not client.has_events:
            print(f"mcp-on-event: {client.label} does not offer MCP Events "
                  "(no io.modelcontextprotocol/events in its capabilities)", file=sys.stderr)
            return EXIT_USAGE
        events = client.list_events()
    if args.json:
        print(json.dumps(events, indent=2))
        return 0
    if not events:
        print("the server offers no event types")
        return 0
    for e in events:
        modes = ", ".join(map(str, e.get("delivery") or []))
        print(f"{e['name']}  [{modes}]")
        if e.get("description"):
            print(f"    {e['description']}")
        described = _describe_args(e.get("inputSchema"))
        if described:
            print(f"    arguments: {described}")
    return 0


def _check_arguments(etype: Dict[str, Any], arguments: Dict[str, Any]) -> Optional[str]:
    schema = etype.get("inputSchema")
    if not isinstance(schema, dict):
        return None
    missing = [k for k in schema.get("required") or [] if k not in arguments]
    if missing:
        return f"{etype['name']} needs --arg for: {', '.join(missing)}"
    props = schema.get("properties") or {}
    for key, value in arguments.items():
        prop = props.get(key) if isinstance(props, dict) else None
        if isinstance(prop, dict) and isinstance(prop.get("enum"), list) and value not in prop["enum"]:
            return f"--arg {key}: {json.dumps(value)} is not one of {json.dumps(prop['enum'])}"
        if not isinstance(prop, dict) and schema.get("additionalProperties") is False:
            return f"--arg {key}: {etype['name']} has no argument {key!r}"
    return None


def _pick_mode(requested: str, offered: List[str], once: bool) -> Tuple[Optional[str], str]:
    if requested == "push" and once:
        return None, "--once polls; it cannot be used with --mode push"
    if requested in ("poll", "push"):
        if requested not in offered:
            return None, f"the event type does not offer {requested} delivery (it offers: " \
                         f"{', '.join(offered) or 'nothing'})"
        return requested, ""
    if once:
        if "poll" in offered:
            return "poll", ""
        return None, f"--once needs poll delivery; the event type offers only {', '.join(offered)}"
    for mode in ("push", "poll"):
        if mode in offered:
            return mode, ""
    return None, (f"the event type offers only {', '.join(offered) or 'nothing'}; mcp-on-event "
                  "supports poll and push (webhook needs a public https endpoint)")


def cmd_watch(args: argparse.Namespace, server_argv: List[str]) -> int:
    log = _logger(args.quiet)
    arguments: Dict[str, Any] = {}
    if args.args_json:
        try:
            parsed = json.loads(args.args_json)
        except ValueError as exc:
            print(f"mcp-on-event: --args-json is not JSON: {exc}", file=sys.stderr)
            return EXIT_USAGE
        if not isinstance(parsed, dict):
            print("mcp-on-event: --args-json must be a JSON object", file=sys.stderr)
            return EXIT_USAGE
        arguments.update(parsed)
    arguments.update(dict(args.arg))
    make, label = _connector(args, server_argv)

    client = make()
    try:
        if not client.has_events:
            print(f"mcp-on-event: {label} does not offer MCP Events "
                  "(no io.modelcontextprotocol/events in its capabilities)", file=sys.stderr)
            return EXIT_USAGE
        types = {e["name"]: e for e in client.list_events()}
    except BaseException:
        client.close()
        raise
    etype = types.get(args.event)
    if etype is None:
        client.close()
        names = ", ".join(sorted(types)) or "none"
        print(f"mcp-on-event: {label} has no event type {args.event!r} (it has: {names})",
              file=sys.stderr)
        return EXIT_USAGE
    problem = _check_arguments(etype, arguments)
    offered = [str(m) for m in etype.get("delivery") or []]
    mode, why = _pick_mode(args.mode, offered, args.once)
    if problem or mode is None:
        client.close()
        print(f"mcp-on-event: {problem or why}", file=sys.stderr)
        return EXIT_USAGE

    try:
        state = State.for_subscription(label, args.event, arguments, args.state)
    except ValueError as exc:
        client.close()
        print(f"mcp-on-event: {exc}", file=sys.stderr)
        return EXIT_FAILED
    if args.reset:
        state.reset()

    first = [client]

    def connect_again() -> Client:
        if first:
            return first.pop()
        c = make()
        c.list_events()
        return c

    handler = Handler(args.exec_cmd, label, args.timeout, log)
    watcher = Watcher(
        connect_again, args.event, arguments, state, handler, mode=mode,
        on_error=args.on_error, on_gap=args.on_gap,
        max_age_ms=int(args.max_age * 1000) if args.max_age is not None else None,
        max_events=args.max_events, min_interval=args.min_interval,
        heartbeat_ms=int(args.heartbeat * 1000) if args.heartbeat is not None else None,
        log=log,
    )
    if not state.exists:
        log(f"no saved cursor in {state.path}: starting from now (earlier events are not replayed)")
    try:
        if mode == "poll":
            code = watcher.run_poll(once=args.once)
            if args.once:
                log(f"handled {watcher.handled} new event(s); cursor saved in {state.path}")
            return code
        return watcher.run_push()
    except HandlerFailed as exc:
        log(f"{exc}; stopping (the cursor was not moved past it)")
        return EXIT_FAILED
    except Terminated as exc:
        log(str(exc))
        return EXIT_TERMINATED
    except KeyboardInterrupt:
        log("stopped")
        return 0
    finally:
        watcher.close()


def _stop(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt


def main(argv: Optional[Sequence[str]] = None) -> int:
    own, server_argv = _split(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(own)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _stop)
    try:
        if args.command == "list":
            return cmd_list(args, server_argv)
        return cmd_watch(args, server_argv)
    except NotSupported as exc:
        print(f"mcp-on-event: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (TransportError, McpError) as exc:
        print(f"mcp-on-event: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        return 0
