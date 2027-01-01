"""mcp-tool-overrides: hide, rename and redescribe an MCP server's tools, and pin arguments."""

from __future__ import annotations

import argparse
import json
import queue
import shutil
import subprocess
import sys
import threading
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .core import Overrides, RulesError, estimate_tokens

EXAMPLE = ("mcp-tool-overrides proxy --hide 'delete_*' --fix 'create_issue.repo=\"acme/web\"' "
           "-- npx -y @acme/github-mcp")


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="mcp-tool-overrides",
        description="Hide, rename and redescribe an MCP server's tools, change their "
                    "parameters and pin argument values, for any client, without changing "
                    "the server.")
    parser.add_argument("--version", action="version",
                        version=f"mcp-tool-overrides {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "proxy", help="run a stdio MCP server with the overrides applied",
        description="Start the MCP server given after -- and sit between it and the client: "
                    "tools/list shows the tools as the rules say, and tools/call is mapped "
                    f"back to the server's names and arguments. Example: {EXAMPLE}")
    _rule_options(p)
    p.add_argument("--quiet", action="store_true", help="don't report changes on stderr")
    p.add_argument("--log", metavar="FILE", help="append reports to FILE, not stderr")

    s = sub.add_parser(
        "list", help="show the tools a client will see, and the context they cost",
        description="Start the MCP server given after --, list its tools, and print what the "
                    "client sees with the rules applied: names, what changed, what is hidden, "
                    "and a rough token count of the tool definitions before and after.")
    _rule_options(s)
    s.add_argument("--json", action="store_true",
                   help="print the tool list the client gets, as JSON")
    s.add_argument("--timeout", type=float, default=30.0, metavar="SECONDS",
                   help="give up on the server after this long (default 30)")
    args = parser.parse_args(argv)

    try:
        overrides = _overrides(args)
    except (RulesError, OSError) as exc:
        print(f"mcp-tool-overrides: {exc}", file=sys.stderr)
        return 2
    if not command:
        parser.error(f"{args.command} needs the server command after --, e.g. {EXAMPLE}")
    if args.command == "list":
        return _list(command, overrides, as_json=args.json, timeout=args.timeout)

    from .proxy import run

    log = None
    if args.log:
        try:
            log = open(args.log, "a", encoding="utf-8")
        except OSError as exc:
            parser.error(f"can't open --log file: {exc}")
    try:
        return run(command, overrides, quiet=args.quiet, log=log)
    finally:
        if log is not None:
            log.close()


def _rule_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--rules", metavar="FILE",
                   help="a JSON rules file (see the README); flags below are added on top")
    p.add_argument("--only", action="append", default=[], metavar="GLOB",
                   help="show only tools whose server name matches (repeatable)")
    p.add_argument("--hide", action="append", default=[], metavar="GLOB",
                   help="hide tools whose server name matches, e.g. 'delete_*' (repeatable)")
    p.add_argument("--prefix", default="", metavar="TEXT",
                   help="put TEXT in front of every tool name, e.g. gh_ (renames win)")
    p.add_argument("--rename", action="append", default=[], metavar="OLD=NEW",
                   help="show tool OLD as NEW (repeatable)")
    p.add_argument("--describe", action="append", default=[], metavar="TOOL=TEXT",
                   help="replace TOOL's description (TOOL may be a glob; repeatable)")
    p.add_argument("--append", action="append", default=[], metavar="TOOL=TEXT",
                   help="add TEXT to the end of TOOL's description (TOOL may be a glob)")
    p.add_argument("--fix", action="append", default=[], metavar="TOOL.ARG=VALUE",
                   help="always call TOOL with ARG=VALUE (JSON, or plain text) and hide ARG "
                        "from the model (TOOL may be a glob; repeatable)")
    p.add_argument("--default", action="append", default=[], metavar="TOOL.ARG=VALUE",
                   help="use VALUE when the model leaves ARG out; ARG stays optional")
    p.add_argument("--read-only", action="store_true",
                   help="hide every tool not annotated readOnlyHint: true")
    p.add_argument("--max-description", type=int, metavar="CHARS",
                   help="shorten server descriptions longer than CHARS (at a sentence end)")


def _split(text: str, flag: str) -> Tuple[str, str]:
    key, sep, value = text.partition("=")
    if not sep or not key:
        raise RulesError(f"{flag} takes KEY=VALUE, got {text!r}")
    return key, value


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text  # plain text: a string


def _overrides(args: argparse.Namespace) -> Overrides:
    tools: Dict[str, Dict[str, Any]] = {}

    def rule(name: str) -> Dict[str, Any]:
        return tools.setdefault(name, {})

    for item in args.rename:
        old, new = _split(item, "--rename")
        rule(old)["name"] = new
    for item in args.describe:
        name, text = _split(item, "--describe")
        rule(name)["description"] = text
    for item in args.append:
        name, text = _split(item, "--append")
        rule(name)["append"] = text
    for flag, key, items in (("--fix", "fixed", args.fix), ("--default", "defaults", args.default)):
        for item in items:
            target, value = _split(item, flag)
            name, dot, arg = target.rpartition(".")
            if not dot or not name or not arg:
                raise RulesError(f"{flag} takes TOOL.ARG=VALUE, got {item!r}")
            rule(name).setdefault(key, {})[arg] = _value(value)
    flags = Overrides(only=args.only, hide=args.hide, prefix=args.prefix,
                      max_description=args.max_description, read_only=args.read_only,
                      tools=tools)
    base = Overrides.from_file(args.rules) if args.rules else Overrides()
    return base.merged(flags)


# -- list -------------------------------------------------------------------------------

class _Client:
    """Just enough of an MCP client to list a stdio server's tools."""

    def __init__(self, command: List[str], timeout: float) -> None:
        exe = shutil.which(command[0])
        self.proc = subprocess.Popen([exe or command[0]] + command[1:], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, bufsize=0)
        self.timeout = timeout
        self.lines: "queue.Queue[Optional[bytes]]" = queue.Queue()
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout
        for line in iter(self.proc.stdout.readline, b""):
            self.lines.put(line)
        self.lines.put(None)

    def send(self, msg: dict) -> None:
        assert self.proc.stdin
        self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def request(self, method: str, params: dict) -> dict:
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        while True:
            try:
                line = self.lines.get(timeout=self.timeout)
            except queue.Empty:
                raise RuntimeError(f"no answer to {method} in {self.timeout:g}s") from None
            if line is None:
                raise RuntimeError(f"the server exited before answering {method}")
            try:
                msg = json.loads(line)
            except ValueError:
                continue  # a log line on stdout
            if not isinstance(msg, dict) or msg.get("id") != self.next_id or "method" in msg:
                continue
            if "error" in msg:
                raise RuntimeError(f"{method} failed: {msg['error'].get('message')}")
            return msg.get("result") or {}

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()


def fetch_tools(command: List[str], timeout: float = 30.0) -> List[dict]:
    """Every tool a stdio MCP server lists (all pages)."""
    client = _Client(command, timeout)
    try:
        client.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "mcp-tool-overrides",
                                                     "version": __version__}})
        client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools: List[dict] = []
        cursor = None
        for _ in range(1000):
            result = client.request("tools/list", {"cursor": cursor} if cursor else {})
            tools += [t for t in result.get("tools") or [] if isinstance(t, dict)]
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools
    finally:
        client.close()


def _list(command: List[str], overrides: Overrides, *, as_json: bool, timeout: float) -> int:
    try:
        tools = fetch_tools(command, timeout)
    except (OSError, RuntimeError) as exc:
        print(f"mcp-tool-overrides: {exc}", file=sys.stderr)
        return 1
    notes: List[str] = []
    shown = overrides.tools(tools, warn=notes.append)
    if as_json:
        print(json.dumps({"tools": shown}, ensure_ascii=False, indent=2))
        return 0
    by_server = {overrides.server_name(t["name"]): t for t in shown}
    width = max([len(t["name"]) for t in shown] + [4])
    for tool in tools:
        name = tool["name"]
        new = by_server.get(name)
        if new is None:
            print(f"  {'-':<{width}}  hidden ({name})")
            continue
        print(f"  {new['name']:<{width}}  {', '.join(_changes(tool, new)) or 'unchanged'}")
    for note in notes:
        print(f"  note: {note}")
    before, after = estimate_tokens(tools), estimate_tokens(shown)
    print(f"{len(shown)} of {len(tools)} tools shown; tool definitions about "
          f"{before:,} -> {after:,} tokens")
    return 0


def _changes(old: dict, new: dict) -> List[str]:
    out = []
    if new["name"] != old["name"]:
        out.append(f"was {old['name']}")
    if new.get("description") != old.get("description"):
        a, b = len(old.get("description") or ""), len(new.get("description") or "")
        out.append(f"description {a} -> {b} chars")
    if new.get("title") != old.get("title"):
        out.append("title")
    if new.get("annotations") != old.get("annotations"):
        out.append("annotations")
    old_props = (old.get("inputSchema") or {}).get("properties") or {}
    new_props = (new.get("inputSchema") or {}).get("properties") or {}
    gone = [k for k in old_props if k not in new_props]
    if gone:
        out.append("hides " + ", ".join(gone))
    changed = [k for k in new_props if k in old_props and new_props[k] != old_props[k]]
    if changed:
        out.append("changes " + ", ".join(changed))
    return out
