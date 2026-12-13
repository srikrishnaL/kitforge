"""schemashim check / fix: find and fix tool schemas a provider would reject."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, List, Optional

from . import __version__
from .core import TARGETS, adapt
from .keys import fix_keys
from .tools import ToolKit


def _load(path: str) -> Any:
    try:
        if path == "-":
            return json.load(sys.stdin)
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except OSError as exc:
        raise SystemExit(f"schemashim: can't read {path}: {exc.strerror or exc}")
    except ValueError as exc:
        raise SystemExit(f"schemashim: {path} is not valid JSON: {exc}")


def _tools(data: Any) -> Optional[list]:
    """The list of tools in ``data``, or None when ``data`` is a bare schema."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        result = data.get("result") if isinstance(data.get("result"), dict) else data
        if isinstance(result.get("tools"), list):
            return result["tools"]
        if isinstance(result.get("tools"), dict):  # mcptest snapshot: {"tools": {name: tool}}
            return [{"name": k, **v} for k, v in result["tools"].items() if isinstance(v, dict)]
        if "name" in data and ("inputSchema" in data or "input_schema" in data):
            return [data]
    return None


ANTHROPIC = "anthropic"  # check/fix only: property names, the one thing Anthropic rejects


def _schema_of(tool: Any) -> Any:
    return tool.get("inputSchema", tool.get("input_schema")) if isinstance(tool, dict) else None


def _key_findings(data: Any, tools: Optional[list]) -> list:
    if tools is None:
        return [{"target": ANTHROPIC, "tool": None, "path": path,
                 "message": f"property name rejected (must match ^[a-zA-Z0-9_.-]{{1,64}}$); "
                            f"--fix-keys sends it as {new}"}
                for path, new in fix_keys(data).renamed]
    out = []
    for tool in tools:
        for path, new in fix_keys(_schema_of(tool)).renamed:
            out.append({"target": ANTHROPIC, "tool": tool.get("name"), "path": path,
                        "message": f"property name rejected (must match "
                                   f"^[a-zA-Z0-9_.-]{{1,64}}$); --fix-keys sends it as {new}"})
    return out


def _fix_anthropic(data: Any, tools: Optional[list]) -> Any:
    if tools is None:
        return fix_keys(data).schema
    out = []
    for tool in tools:
        schema = _schema_of(tool)
        if not isinstance(schema, dict):
            out.append(tool)
            continue
        field = "inputSchema" if "inputSchema" in tool else "input_schema"
        out.append(dict(tool, **{field: fix_keys(schema).schema}))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(
        prog="schemashim",
        description="Find and fix JSON Schemas that Gemini or OpenAI strict mode reject, and "
                    "property names Anthropic rejects. "
                    "FILE is a schema, a tool, a list of tools or a tools/list result "
                    "('-' reads stdin).")
    parser.add_argument("--version", action="version", version=f"schemashim {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="list what each target would reject; exit 1 if anything")
    c.add_argument("file")
    c.add_argument("--target", choices=TARGETS + (ANTHROPIC, "all"), default="all")
    c.add_argument("--json", action="store_true", help="print the findings as JSON")
    f = sub.add_parser("fix", help="print the adapted schema or tool declarations")
    f.add_argument("file")
    f.add_argument("--target", choices=TARGETS + (ANTHROPIC,), required=True)
    p = sub.add_parser(
        "proxy", help="run an MCP server with its tool schemas (and names) fixed",
        description="Start the MCP server given after -- and sit between it and the client: "
                    "tool schemas in tools/list are rewritten for the target, and tools/call "
                    "arguments are mapped back. --fix-keys renames property names Anthropic "
                    "rejects. --max-name-length shortens long tool names "
                    "and maps calls back to the real name. Example: schemashim proxy --target "
                    "gemini -- npx -y @modelcontextprotocol/server-everything")
    p.add_argument("--target", choices=TARGETS,
                   help="rewrite tool schemas (and names) for this provider")
    p.add_argument("--max-name-length", type=int, metavar="N",
                   help="shorten tool names longer than N characters (12-64) and replace "
                        "characters model APIs reject; leave room for the prefix your client "
                        "adds, e.g. 64 minus len('mcp__<server>__')")
    p.add_argument("--fix-keys", action="store_true",
                   help="rename input property names Anthropic (Claude) rejects, such as "
                        "accounts[], $filter or <from>, to match ^[a-zA-Z0-9_.-]{1,64}$, and "
                        "map the arguments back")
    p.add_argument("--quiet", action="store_true",
                   help="don't log the changes to stderr")
    args = parser.parse_args(argv)

    if args.command == "proxy":
        if args.target is None and args.max_name_length is None and not args.fix_keys:
            parser.error("proxy needs --target, --max-name-length, --fix-keys, or a mix")
        if args.max_name_length is not None and not 12 <= args.max_name_length <= 64:
            parser.error("--max-name-length must be from 12 to 64")
        if not command:
            parser.error("proxy needs the server command after --, e.g. "
                         "schemashim proxy --target gemini -- npx -y @acme/server")
        from .proxy import run
        return run(command, args.target, quiet=args.quiet,
                   max_name_length=args.max_name_length, fix_keys=args.fix_keys)
    if command:
        parser.error("unexpected arguments after --")

    data = _load(args.file)
    tools = _tools(data)
    try:
        if args.command == "fix":
            if args.target == ANTHROPIC:
                out: Any = _fix_anthropic(data, tools)
            elif tools is None:
                out = adapt(data, args.target).schema
            else:
                out = ToolKit(tools, args.target).declarations
            json.dump(out, sys.stdout, indent=2)
            sys.stdout.write("\n")
            return 0

        targets = TARGETS + (ANTHROPIC,) if args.target == "all" else (args.target,)
        findings = []
        for target in targets:
            if target == ANTHROPIC:
                findings += _key_findings(data, tools)
                continue
            if tools is None:
                findings += [{"target": target, "tool": None, "path": c.path,
                              "message": c.message} for c in adapt(data, target).changes]
            else:
                for tool in ToolKit(tools, target):
                    findings += [{"target": target, "tool": tool.original_name, "path": c.path,
                                  "message": c.message} for c in tool.changes]
    except (TypeError, ValueError) as exc:
        print(f"schemashim: {exc}", file=sys.stderr)
        return 2

    if args.json:
        json.dump(findings, sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        for item in findings:
            where = f"{item['tool']}: " if item["tool"] else ""
            print(f"[{item['target']}] {where}{item['path'] or '(root)'}: {item['message']}")
        if findings:
            n = len(findings)
            print(f"{n} problem{'s' if n != 1 else ''} found; `schemashim fix` rewrites them.")
        else:
            print("OK: accepted as is by " + ", ".join(targets))
    return 1 if findings else 0
