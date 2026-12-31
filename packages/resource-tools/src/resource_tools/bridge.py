"""Give an MCP server's resources and prompts to clients that only call tools.

Many MCP clients (GitHub Copilot CLI, agent frameworks, chat platforms) only use the tools
primitive. A server's resources (documentation, schemas, files, the ``resource_link`` URIs its
own tools return) and its prompts never reach the model there.

:class:`ResourceTools` sits between client and server. It adds up to four tools to the
server's ``tools/list`` reply and answers calls to them by asking the server:

* ``list_resources`` -> ``resources/list`` (and ``resources/templates/list``)
* ``read_resource`` -> ``resources/read``
* ``list_prompts`` -> ``prompts/list``
* ``get_prompt`` -> ``prompts/get``

Only the tools for primitives the server announces in its capabilities are added. Everything
else passes through untouched.
"""

from __future__ import annotations

import copy
import itertools
import json
import sys
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, TextIO, Tuple

from .render import (page_text, render_prompt, render_prompt_list, render_read,
                     render_resource_list, text_result)

PROTOCOL_META = "io.modelcontextprotocol/protocolVersion"
STATELESS_SINCE = "2026-07-28"  # from here on: no initialize, resultType on every result

# Text longer than this comes back in pages (read_resource offset); 0 turns paging off.
DEFAULT_MAX_CHARS = 40000

# Which server capability each group of tools needs.
GROUPS: Dict[str, str] = {"resources": "resources", "prompts": "prompts"}

Send = Callable[[dict], None]


def tool_definitions(prefix: str = "") -> Dict[str, Tuple[str, dict]]:
    """Every tool that can be added, by name: ``{name: (group, definition)}``."""
    read_only = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                 "openWorldHint": False}
    cursor = {"type": "string",
              "description": "The cursor from a previous call's 'More ...' line, to get the "
                             "next page. Leave out for the first page."}
    tools = [
        ("resources", {
            "name": f"{prefix}list_resources",
            "title": "List resources",
            "description": (
                "List the resources this server offers (documents, files, schemas, records) "
                "with their URIs, and the URI templates it accepts. Read one with "
                f"{prefix}read_resource."),
            "inputSchema": {"type": "object", "properties": {"cursor": cursor},
                            "additionalProperties": False},
            "annotations": dict(read_only, title="List resources"),
        }),
        ("resources", {
            "name": f"{prefix}read_resource",
            "title": "Read a resource",
            "description": (
                "Read one resource of this server by its URI: a URI from "
                f"{prefix}list_resources, a filled-in URI template, or a resource link "
                "another tool returned. Returns its text (or image); long text comes in "
                "pages, and the last line says which offset to read next."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "uri": {"type": "string",
                            "description": "The resource URI, e.g. docs://guide/intro or "
                                           "file:///logs/a.txt"},
                    "offset": {"type": "integer", "minimum": 0,
                               "description": "For long text: the character to start from, "
                                              "as the previous call's last line says. Leave "
                                              "out to start at the beginning."},
                },
                "required": ["uri"],
                "additionalProperties": False,
            },
            "annotations": dict(read_only, title="Read a resource"),
        }),
        ("prompts", {
            "name": f"{prefix}list_prompts",
            "title": "List prompts",
            "description": (
                "List the prompt templates this server offers, with their arguments. Get one "
                f"with {prefix}get_prompt."),
            "inputSchema": {"type": "object", "properties": {"cursor": cursor},
                            "additionalProperties": False},
            "annotations": dict(read_only, title="List prompts"),
        }),
        ("prompts", {
            "name": f"{prefix}get_prompt",
            "title": "Get a prompt",
            "description": (
                "Get one of this server's prompt templates filled in with arguments. Returns "
                "the prompt's messages, which the server wrote as instructions for the "
                "task."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string",
                             "description": f"The prompt's name from {prefix}list_prompts."},
                    "arguments": {"type": "object", "additionalProperties": {"type": "string"},
                                  "description": "The prompt's arguments by name, as "
                                                 "strings."},
                },
                "required": ["name"],
                "additionalProperties": False,
            },
            "annotations": dict(read_only, title="Get a prompt"),
        }),
    ]
    return {tool["name"]: (group, tool) for group, tool in tools}


class _Job:
    """One call of an added tool, waiting for the server."""

    def __init__(self, client_id: Any, kind: str, args: dict, meta: Optional[dict],
                 stateless: bool) -> None:
        self.client_id = client_id
        self.kind = kind  # list_resources, read_resource, list_prompts, get_prompt
        self.args = args
        self.meta = meta
        self.stateless = stateless
        self.current: Any = None  # the id the server is answering now
        self.results: Dict[str, Any] = {}


class ResourceTools:
    """Rewrites one client/server connection so resources and prompts are tools too.

    ``to_server`` and ``to_client`` are relay hooks: each takes a message and returns
    ``(message to pass on or None, messages to send back the other way)``.
    ``send_server`` sends a request of its own to the server.

    ``groups`` picks which tools to add (``"resources"``, ``"prompts"``; default both).
    ``prefix`` goes in front of every added tool name.
    ``max_chars`` is the most text one ``read_resource`` call returns; longer text is paged
    with its ``offset`` argument (``0`` or ``None``: no limit).
    """

    def __init__(self, send_server: Send, *, groups: Optional[List[str]] = None,
                 prefix: str = "", quiet: bool = False, log: Optional[TextIO] = None,
                 name: str = "mcp-resource-tools",
                 max_chars: Optional[int] = DEFAULT_MAX_CHARS) -> None:
        unknown = [g for g in (groups or []) if g not in GROUPS]
        if unknown:
            raise ValueError(f"unknown group: {', '.join(unknown)} (use resources, prompts)")
        self.send_server = send_server
        self.groups = set(groups or GROUPS)
        self.prefix = prefix
        if max_chars is not None and max_chars < 0:
            raise ValueError("max_chars must be 0 or more")
        self.max_chars = max_chars or None
        self.quiet = quiet
        self.log = log
        self.name = name
        self.tools = {n: t for n, t in tool_definitions(prefix).items() if t[0] in self.groups}
        self.caps: Optional[dict] = None  # the server's capabilities, once seen
        self.clash: set = set()  # added tool names the server has a tool of its own for
        self._lock = threading.Lock()
        self._prefix = f"restools-{uuid.uuid4().hex[:8]}-"
        self._ids = itertools.count(1)
        self._handshakes: Dict[Any, str] = {}  # client id of initialize/server/discover
        self._lists: Dict[Any, Tuple[bool, bool]] = {}  # tools/list id -> (first page, stateless)
        self._jobs: Dict[Any, _Job] = {}  # id the server will answer -> job
        self._by_client: Dict[Any, _Job] = {}  # client's tools/call id -> job
        self._cancelled: set = set()

    # -- what to add ----------------------------------------------------------------------

    def active(self) -> List[dict]:
        """The tool definitions to add, given what the server announced."""
        out = []
        for tool_name, (group, tool) in self.tools.items():
            if tool_name in self.clash:
                continue
            if self.caps is not None and GROUPS[group] not in self.caps:
                continue
            out.append(tool)
        return out

    def _say(self, text: str) -> None:
        if self.quiet:
            return
        try:
            print(f"{self.name}: {text}", file=self.log or sys.stderr, flush=True)
        except (OSError, ValueError):
            pass

    @staticmethod
    def _key(value: Any) -> Any:
        # JSON-RPC ids are strings or numbers; 1 and 1.0 are the same id once parsed.
        return ("n", value) if isinstance(value, (int, float)) and not isinstance(value, bool) \
            else ("s", value) if isinstance(value, str) else ("o", repr(value))

    # -- client -> server -----------------------------------------------------------------

    def to_server(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        method = msg.get("method")
        params = msg.get("params")
        params = params if isinstance(params, dict) else {}
        if method == "notifications/cancelled":
            return self._client_cancelled(msg, params), []
        if "id" not in msg:
            return msg, []
        if method in ("initialize", "server/discover"):
            with self._lock:
                self._handshakes[self._key(msg["id"])] = method
            return msg, []
        stateless = _stateless(params)
        if method == "tools/list":
            first = not params.get("cursor")
            if self.caps is not None and "tools" not in self.caps:
                # The server has no tools at all: the list is ours alone.
                return None, [self._own_list(msg["id"], stateless)]
            with self._lock:
                self._lists[self._key(msg["id"])] = (first, stateless)
            return msg, []
        if method == "tools/call":
            tool = params.get("name")
            if isinstance(tool, str) and tool in self.tools and tool not in self.clash:
                return None, self._start(msg["id"], tool, params, stateless)
        return msg, []

    def _client_cancelled(self, msg: dict, params: dict) -> Optional[dict]:
        with self._lock:
            job = self._by_client.pop(self._key(params.get("requestId")), None)
            if job is None:
                return msg
            self._jobs.pop(self._key(job.current), None)
            self._cancelled.add(self._key(job.current))
        new = copy.deepcopy(msg)
        new["params"]["requestId"] = job.current
        return new

    def forget(self, client_id: Any) -> None:
        """Drop what is kept for the client request ``client_id`` (its reply will not come,
        e.g. the HTTP client went away)."""
        key = self._key(client_id)
        with self._lock:
            self._handshakes.pop(key, None)
            self._lists.pop(key, None)
            job = self._by_client.pop(key, None)
            if job is not None:
                self._jobs.pop(self._key(job.current), None)

    # -- server -> client -----------------------------------------------------------------

    def to_client(self, msg: dict) -> Tuple[Optional[dict], List[dict]]:
        if "method" in msg or "id" not in msg:
            return msg, []  # a request or notification from the server
        key = self._key(msg["id"])
        with self._lock:
            job = self._jobs.pop(key, None)
            handshake = self._handshakes.pop(key, None)
            listing = self._lists.pop(key, None)
            if job is None and key in self._cancelled:
                self._cancelled.discard(key)
                return None, []  # the late reply to a call the client cancelled
        if job is not None:
            return self._step(job, msg), []
        if handshake is not None:
            return self._handshake(msg), []
        if listing is not None:
            return self._listed(msg, *listing), []
        return msg, []

    def _handshake(self, msg: dict) -> dict:
        result = msg.get("result")
        if not isinstance(result, dict):
            return msg
        caps = result.get("capabilities")
        if not isinstance(caps, dict):
            return msg
        self.caps = caps
        groups = sorted(g for g in self.groups if GROUPS[g] in caps)
        if not groups:
            self._say("the server announces no resources or prompts; nothing to add")
            return msg
        names = ", ".join(t["name"] for t in self.active())
        self._say(f"adding {names} for the server's {' and '.join(groups)}")
        if "tools" in caps:
            return msg
        # Without a tools capability the client may never ask for tools/list.
        new = copy.deepcopy(msg)
        new["result"]["capabilities"]["tools"] = {}
        return new

    def _listed(self, msg: dict, first: bool, stateless: bool) -> dict:
        result = msg.get("result")
        error = msg.get("error")
        if not isinstance(result, dict):
            if isinstance(error, dict) and error.get("code") == -32601 and first:
                # The server has no tools/list (no tools capability seen): ours alone.
                return self._own_list(msg["id"], stateless)
            return msg
        theirs = result.get("tools")
        if not isinstance(theirs, list):
            return msg
        names = {t.get("name") for t in theirs if isinstance(t, dict)}
        for tool_name in sorted(names & set(self.tools) - self.clash):
            self.clash.add(tool_name)
            self._say(f"the server has its own {tool_name} tool, so calls go to it; use "
                      "--prefix to add ours under another name")
        if not first:
            return msg
        added = self.active()
        if not added:
            return msg
        new = dict(msg)
        new["result"] = dict(result, tools=list(theirs) + added)
        return new

    # -- running an added tool -------------------------------------------------------------

    def _start(self, client_id: Any, tool: str, params: dict, stateless: bool) -> List[dict]:
        kind = tool[len(self.prefix):]
        args = params.get("arguments")
        if isinstance(args, str):  # some clients send the arguments as a JSON string
            try:
                args = json.loads(args)
            except ValueError:
                pass
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return [self._reply(client_id, stateless,
                                text_result(f"{tool}: arguments must be an object", error=True))]
        meta = params.get("_meta")
        meta = {k: v for k, v in meta.items() if k != "progressToken"} \
            if isinstance(meta, dict) else None
        job = _Job(client_id, kind, args, meta or None, stateless)

        if kind in ("list_resources", "list_prompts"):
            cursor = args.get("cursor")
            if cursor is not None and not isinstance(cursor, str):
                return [self._bad(job, "cursor must be a string")]
            method = "resources/list" if kind == "list_resources" else "prompts/list"
            req: dict = {"cursor": cursor} if cursor else {}
        elif kind == "read_resource":
            uri = args.get("uri")
            if not isinstance(uri, str) or not uri.strip():
                return [self._bad(job, "uri is required (a resource URI such as "
                                       "docs://guide/intro)")]
            offset = args.get("offset", 0)
            if isinstance(offset, str) and offset.strip().isdigit():
                offset = int(offset)
            if offset is None:
                offset = 0
            if isinstance(offset, float) and offset.is_integer():
                offset = int(offset)
            if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
                return [self._bad(job, "offset must be a whole number, 0 or more")]
            job.args["offset"] = offset
            method, req = "resources/read", {"uri": uri.strip()}
        else:  # get_prompt
            name = args.get("name")
            if not isinstance(name, str) or not name.strip():
                return [self._bad(job, "name is required (a prompt name from "
                                       f"{self.prefix}list_prompts)")]
            prompt_args = args.get("arguments")
            if isinstance(prompt_args, str):
                try:
                    prompt_args = json.loads(prompt_args)
                except ValueError:
                    pass
            if prompt_args is None:
                prompt_args = {}
            if not isinstance(prompt_args, dict):
                return [self._bad(job, "arguments must be an object of strings")]
            # Prompt arguments are strings in MCP; models often send numbers or booleans.
            prompt_args = {str(k): v if isinstance(v, str) else json.dumps(v)
                           for k, v in prompt_args.items() if v is not None}
            req = {"name": name.strip()}
            if prompt_args:
                req["arguments"] = prompt_args
            method = "prompts/get"
        with self._lock:
            self._by_client[self._key(client_id)] = job
        self._send(job, method, req)
        return []

    def _send(self, job: _Job, method: str, params: dict) -> None:
        if job.meta:
            params = dict(params, _meta=copy.deepcopy(job.meta))
        new_id = f"{self._prefix}{next(self._ids)}"
        with self._lock:
            job.current = new_id
            job.results["_method"] = method
            self._jobs[self._key(new_id)] = job
        self.send_server({"jsonrpc": "2.0", "id": new_id, "method": method, "params": params})

    def _step(self, job: _Job, msg: dict) -> Optional[dict]:
        method = job.results.pop("_method", "")
        result = msg.get("result")
        if not isinstance(result, dict):
            error = msg.get("error") if isinstance(msg.get("error"), dict) else {}
            if method == "resources/templates/list":
                # Templates are optional: list the resources without them.
                return self._finish(job, render_resource_list(job.results["resources"], None))
            text = f"{method} failed: {error.get('message', 'no result')}"
            if "code" in error:
                text += f" (code {error['code']})"
            return self._finish(job, text_result(text, error=True))
        kind = result.get("resultType")
        if kind not in (None, "complete"):
            return self._finish(job, text_result(
                f"{method}: the server asked for more input ({kind}), which "
                f"{self.name} can't pass on", error=True))
        result = {k: v for k, v in result.items() if k != "resultType"}

        if method == "resources/list":
            job.results["resources"] = result
            if job.args.get("cursor"):
                return self._finish(job, render_resource_list(result, None))
            self._send(job, "resources/templates/list", {})
            return None
        if method == "resources/templates/list":
            return self._finish(job, render_resource_list(job.results["resources"], result))
        if method == "resources/read":
            uri = job.args["uri"].strip()
            return self._finish(job, page_text(render_read(uri, result), uri,
                                               job.args.get("offset", 0), self.max_chars,
                                               f"{self.prefix}read_resource"))
        if method == "prompts/list":
            return self._finish(job, render_prompt_list(result, self.prefix))
        return self._finish(job, render_prompt(str(job.args.get("name", "")).strip(), result))

    def _finish(self, job: _Job, result: dict) -> Optional[dict]:
        with self._lock:
            if self._by_client.pop(self._key(job.client_id), None) is not job:
                return None  # cancelled meanwhile
        return self._reply(job.client_id, job.stateless, result)

    def _bad(self, job: _Job, text: str) -> dict:
        return self._reply(job.client_id, job.stateless,
                           text_result(f"{self.prefix}{job.kind}: {text}", error=True))

    def _own_list(self, client_id: Any, stateless: bool) -> dict:
        result: Dict[str, Any] = {"tools": self.active()}
        if stateless:  # 2026-07-28 list results must say how long they may be cached
            result.update(ttlMs=0, cacheScope="private")
        return self._reply(client_id, stateless, result)

    @staticmethod
    def _reply(client_id: Any, stateless: bool, result: dict) -> dict:
        if stateless:
            result = dict(result, resultType="complete")
        return {"jsonrpc": "2.0", "id": client_id, "result": result}


def _stateless(params: dict) -> bool:
    meta = params.get("_meta")
    version = meta.get(PROTOCOL_META) if isinstance(meta, dict) else None
    return isinstance(version, str) and version >= STATELESS_SINCE
