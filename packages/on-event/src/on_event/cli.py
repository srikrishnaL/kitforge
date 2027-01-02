"""mcp-on-event: run a command when an MCP server emits an event (MCP Events, SEP-3415)."""

from __future__ import annotations

import argparse
import json
import re
import signal
import sys
import threading
import time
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

    r = sub.add_parser(
        "run", help="keep several subscriptions from a JSON file running in one process",
        description="Keep several subscriptions to one server running in one process. FILE is "
                    "a JSON list of subscriptions (or {\"subscriptions\": [...]}); each one has "
                    "\"event\" and, optionally, the watch options as keys: \"args\" (an "
                    "object), \"exec\", \"mode\", \"on-error\", \"on-gap\", \"timeout\", "
                    "\"max-age\", \"max-events\", \"min-interval\", \"heartbeat\", "
                    "\"state\". Cursors are the same files `watch` uses.")
    r.add_argument("file", metavar="FILE", help="JSON file with the subscriptions")
    r.add_argument("--once", action="store_true",
                   help="poll every subscription until caught up, one after another, then exit")
    r.add_argument("--reset", action="store_true",
                   help="forget every subscription's saved cursor and start from now")
    r.add_argument("--quiet", action="store_true", help="no log lines on stderr")
    _server_options(r)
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


class _Usage(Exception):
    """A subscription that cannot start: wrong event, arguments or delivery mode."""


class Spec:
    """One subscription to start: what `watch` takes as options, or one entry of a `run` file."""

    def __init__(self, event: str, arguments: Optional[Dict[str, Any]] = None, *,
                 exec_cmd: Optional[str] = None, mode: str = "auto", on_error: str = "continue",
                 on_gap: Optional[str] = None, timeout: Optional[float] = None,
                 max_age: Optional[float] = None, max_events: Optional[int] = None,
                 min_interval: float = 1.0, heartbeat: Optional[float] = None,
                 state: Optional[str] = None):
        self.event = event
        self.arguments = dict(arguments or {})
        self.exec_cmd = exec_cmd
        self.mode = mode
        self.on_error = on_error
        self.on_gap = on_gap
        self.timeout = timeout
        self.max_age = max_age
        self.max_events = max_events
        self.min_interval = min_interval
        self.heartbeat = heartbeat
        self.state = state


def _no_events(label: str) -> str:
    return (f"{label} does not offer MCP Events "
            "(no io.modelcontextprotocol/events in its capabilities)")


def _discover(make: Callable[[], Client], label: str) -> Tuple[Client, Dict[str, Dict[str, Any]]]:
    client = make()
    try:
        if not client.has_events:
            raise _Usage(_no_events(label))
        return client, {e["name"]: e for e in client.list_events()}
    except BaseException:
        client.close()
        raise


def _watcher(spec: Spec, types: Dict[str, Dict[str, Any]], label: str,
             connect_fn: Callable[[], Client], once: bool, reset: bool,
             log: Callable[[str], None], sleep: Optional[Callable[[float], None]] = None
             ) -> Tuple[Watcher, str]:
    """Check one subscription against the server's event types and build its watcher."""
    etype = types.get(spec.event)
    if etype is None:
        names = ", ".join(sorted(types)) or "none"
        raise _Usage(f"{label} has no event type {spec.event!r} (it has: {names})")
    problem = _check_arguments(etype, spec.arguments)
    if problem:
        raise _Usage(problem)
    offered = [str(m) for m in etype.get("delivery") or []]
    mode, why = _pick_mode(spec.mode, offered, once)
    if mode is None:
        raise _Usage(why)
    state = State.for_subscription(label, spec.event, spec.arguments, spec.state)
    if reset:
        state.reset()
    handler = Handler(spec.exec_cmd, label, spec.timeout, log)
    extra = {"sleep": sleep} if sleep is not None else {}
    watcher = Watcher(
        connect_fn, spec.event, spec.arguments, state, handler, mode=mode,
        on_error=spec.on_error, on_gap=spec.on_gap,
        max_age_ms=int(spec.max_age * 1000) if spec.max_age is not None else None,
        max_events=spec.max_events, min_interval=spec.min_interval,
        heartbeat_ms=int(spec.heartbeat * 1000) if spec.heartbeat is not None else None,
        log=log, **extra,
    )
    return watcher, mode


def _reconnector(make: Callable[[], Client]) -> Callable[[], Client]:
    def again() -> Client:
        c = make()
        try:
            c.list_events()
        except BaseException:
            c.close()
            raise
        return c
    return again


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
    spec = Spec(args.event, arguments, exec_cmd=args.exec_cmd, mode=args.mode,
                on_error=args.on_error, on_gap=args.on_gap, timeout=args.timeout,
                max_age=args.max_age, max_events=args.max_events,
                min_interval=args.min_interval, heartbeat=args.heartbeat, state=args.state)
    make, label = _connector(args, server_argv)
    try:
        client, types = _discover(make, label)
    except _Usage as exc:
        print(f"mcp-on-event: {exc}", file=sys.stderr)
        return EXIT_USAGE

    first = [client]
    again = _reconnector(make)

    def connect_again() -> Client:
        return first.pop() if first else again()

    try:
        watcher, mode = _watcher(spec, types, label, connect_again, args.once, args.reset, log)
    except _Usage as exc:
        client.close()
        print(f"mcp-on-event: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except ValueError as exc:
        client.close()
        print(f"mcp-on-event: {exc}", file=sys.stderr)
        return EXIT_FAILED
    state = watcher.state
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


# --- run: several subscriptions from one file -------------------------------------------

#: Keys of one entry in a `run` file, with the `watch` option each one stands for.
SPEC_KEYS = ("event", "args", "exec", "mode", "on-error", "on-gap", "timeout", "max-age",
             "max-events", "min-interval", "heartbeat", "state")


def _file_duration(value: Any, where: str) -> float:
    if isinstance(value, bool):
        raise _Usage(f"{where}: not a duration: {json.dumps(value)}")
    if isinstance(value, (int, float)) and value >= 0:
        return float(value)
    if isinstance(value, str):
        try:
            return duration(value)
        except argparse.ArgumentTypeError as exc:
            raise _Usage(f"{where}: {exc}")
    raise _Usage(f"{where}: not a duration: {json.dumps(value)} (use \"30s\", \"5m\" or seconds)")


def _file_text(value: Any, where: str) -> Optional[str]:
    if value is None or isinstance(value, str):
        return value
    raise _Usage(f"{where}: must be a string")


def _file_choice(value: Any, where: str, choices: Tuple[str, ...], default: str) -> str:
    if value is None:
        return default
    if value not in choices:
        raise _Usage(f"{where}: must be one of {', '.join(choices)}")
    return value


def parse_run_file(data: Any) -> List[Spec]:
    """Subscriptions from a `run` file: a list of entries, or {"subscriptions": [...]}."""
    if isinstance(data, dict):
        unknown = sorted(set(data) - {"subscriptions"})
        if unknown:
            raise _Usage(f"unknown top-level key {unknown[0]!r} (expected \"subscriptions\")")
        data = data.get("subscriptions")
    if not isinstance(data, list) or not data:
        raise _Usage("the file needs a non-empty list of subscriptions")
    specs: List[Spec] = []
    for i, entry in enumerate(data, 1):
        where = f"subscription {i}"
        if not isinstance(entry, dict):
            raise _Usage(f"{where}: must be a JSON object")
        unknown = sorted(set(entry) - set(SPEC_KEYS))
        if unknown:
            raise _Usage(f"{where}: unknown key {unknown[0]!r} (keys: {', '.join(SPEC_KEYS)})")
        event = entry.get("event")
        if not isinstance(event, str) or not event:
            raise _Usage(f"{where}: needs \"event\", the event type name")
        where = f"subscription {i} ({event})"
        arguments = entry.get("args", {})
        if not isinstance(arguments, dict):
            raise _Usage(f"{where}: \"args\" must be a JSON object")
        max_events = entry.get("max-events")
        if max_events is not None and (isinstance(max_events, bool) or not isinstance(max_events, int)
                                       or max_events < 1):
            raise _Usage(f"{where}: \"max-events\" must be a whole number, 1 or more")

        def dur(key: str) -> Optional[float]:
            return None if entry.get(key) is None else _file_duration(entry[key], f"{where}: \"{key}\"")
        min_interval = dur("min-interval")
        specs.append(Spec(
            event, arguments,
            exec_cmd=_file_text(entry.get("exec"), f"{where}: \"exec\""),
            mode=_file_choice(entry.get("mode"), f"{where}: \"mode\"", ("auto", "poll", "push"), "auto"),
            on_error=_file_choice(entry.get("on-error"), f"{where}: \"on-error\"",
                                  ("continue", "stop"), "continue"),
            on_gap=_file_text(entry.get("on-gap"), f"{where}: \"on-gap\""),
            timeout=dur("timeout"), max_age=dur("max-age"), max_events=max_events,
            min_interval=1.0 if min_interval is None else min_interval,
            heartbeat=dur("heartbeat"),
            state=_file_text(entry.get("state"), f"{where}: \"state\""),
        ))
    return specs


def _tagged(log: Callable[[str], None], tag: str, stop: Optional[threading.Event] = None
            ) -> Callable[[str], None]:
    def out(text: str) -> None:
        if stop is None or not stop.is_set():
            log(f"[{tag}] {text}")
    return out


class _Stopped(Exception):
    """run is shutting down."""


def _outcome(watcher: Watcher, mode: str, once: bool, log: Callable[[str], None]) -> int:
    try:
        if mode == "poll":
            code = watcher.run_poll(once=once)
            if once:
                log(f"handled {watcher.handled} new event(s); cursor saved in {watcher.state.path}")
            return code
        return watcher.run_push()
    except _Stopped:
        return 0
    except HandlerFailed as exc:
        log(f"{exc}; this subscription stops (the cursor was not moved past it)")
        return EXIT_FAILED
    except Terminated as exc:
        log(f"{exc}; this subscription stops")
        return EXIT_TERMINATED
    except (TransportError, McpError) as exc:
        log(f"{exc}")
        return EXIT_FAILED


def cmd_run(args: argparse.Namespace, server_argv: List[str]) -> int:
    log = _logger(args.quiet)
    try:
        with open(args.file, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as exc:
        print(f"mcp-on-event: cannot read {args.file}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except ValueError as exc:
        print(f"mcp-on-event: {args.file} is not JSON: {exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        specs = parse_run_file(data)
    except _Usage as exc:
        print(f"mcp-on-event: {args.file}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    make, label = _connector(args, server_argv)
    try:
        client, types = _discover(make, label)
    except _Usage as exc:
        print(f"mcp-on-event: {exc}", file=sys.stderr)
        return EXIT_USAGE

    stop = threading.Event()

    def sleep(seconds: float) -> None:
        if stop.wait(seconds):
            raise _Stopped

    # --once runs the subscriptions one after another on one connection; otherwise each
    # subscription gets its own connection (and, over stdio, its own server process).
    shared: List[Optional[Client]] = [client]
    again = _reconnector(make)
    spare = [client]

    def connect_shared() -> Client:
        if shared[0] is None:
            shared[0] = again()
        return shared[0]

    def connect_own() -> Callable[[], Client]:
        def connect_fn() -> Client:
            return spare.pop() if spare else again()
        return connect_fn

    built: List[Tuple[Watcher, str, Callable[[str], None]]] = []
    paths: Dict[str, str] = {}
    try:
        for spec in specs:
            tag = spec.event if not spec.arguments else \
                f"{spec.event} {json.dumps(spec.arguments, sort_keys=True, ensure_ascii=False)}"
            sub_log = _tagged(log, tag, stop)
            watcher, mode = _watcher(spec, types, label,
                                     connect_shared if args.once else connect_own(),
                                     args.once, args.reset, sub_log, sleep)
            key = str(watcher.state.path.resolve())
            if key in paths:
                raise _Usage(f"{tag} and {paths[key]} would share the state file "
                             f"{watcher.state.path}; give one of them its own \"state\"")
            paths[key] = tag
            built.append((watcher, mode, sub_log))
    except (_Usage, ValueError) as exc:
        client.close()
        print(f"mcp-on-event: {exc}", file=sys.stderr)
        return EXIT_USAGE if isinstance(exc, _Usage) else EXIT_FAILED

    for watcher, _, sub_log in built:
        if not watcher.state.exists:
            sub_log(f"no saved cursor in {watcher.state.path}: starting from now")

    if args.once:
        codes = []
        try:
            for watcher, mode, sub_log in built:
                code = _outcome(watcher, mode, True, sub_log)
                if code != 0 and shared[0] is not None:
                    shared[0].close()  # may be broken; the next subscription reconnects
                    shared[0] = None
                watcher.client = None  # the connection is shared: closed once, below
                codes.append(code)
        except KeyboardInterrupt:
            log("stopped")
            return 0
        finally:
            if shared[0] is not None:
                shared[0].close()
        return max(codes)

    codes: Dict[int, int] = {}
    threads: List[threading.Thread] = []
    for n, (watcher, mode, sub_log) in enumerate(built):
        def target(n: int = n, watcher: Watcher = watcher, mode: str = mode,
                   sub_log: Callable[[str], None] = sub_log) -> None:
            codes[n] = _outcome(watcher, mode, False, sub_log)
        t = threading.Thread(target=target, name=f"mcp-on-event-{n}", daemon=True)
        threads.append(t)
        t.start()
    log(f"watching {len(built)} subscription(s) on {label}")
    try:
        while any(t.is_alive() for t in threads):
            for t in threads:
                t.join(0.2)
    except KeyboardInterrupt:
        stop.set()
        for watcher, _, _ in built:
            try:
                watcher.close()
            except Exception:  # noqa: BLE001 - shutting down
                pass
        deadline = time.monotonic() + 5
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))
        log("stopped")
        return 0
    for watcher, _, _ in built:
        watcher.close()
    return max(codes.values()) if codes else 0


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
        if args.command == "run":
            return cmd_run(args, server_argv)
        return cmd_watch(args, server_argv)
    except NotSupported as exc:
        print(f"mcp-on-event: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (TransportError, McpError) as exc:
        print(f"mcp-on-event: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        return 0
