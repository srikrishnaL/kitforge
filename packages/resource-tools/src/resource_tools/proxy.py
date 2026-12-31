"""``mcp-resource-tools proxy``: run a stdio MCP server and add tools for its resources and
prompts."""

from __future__ import annotations

from typing import List, Optional, TextIO

from ._relay import Relay
from .bridge import DEFAULT_MAX_CHARS, ResourceTools


def run(command: List[str], *, groups: Optional[List[str]] = None, prefix: str = "",
        quiet: bool = False, log: Optional[TextIO] = None,
        max_chars: Optional[int] = DEFAULT_MAX_CHARS) -> int:
    relay: Relay
    bridge = ResourceTools(lambda msg: relay.send_server(msg), groups=groups, prefix=prefix,
                           quiet=quiet, log=log, max_chars=max_chars)
    relay = Relay(command, to_server=bridge.to_server, to_client=bridge.to_client)
    return relay.run()
