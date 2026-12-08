"""``allpages proxy``: run a stdio MCP server and join its paginated list replies."""

from __future__ import annotations

from typing import List, Optional, TextIO

from ._relay import Relay
from .pager import Pager


def run(command: List[str], *, max_pages: int = 100, methods: Optional[List[str]] = None,
        quiet: bool = False, log: Optional[TextIO] = None) -> int:
    relay: Relay
    pager = Pager(lambda msg: relay.send_server(msg), max_pages=max_pages, methods=methods,
                  quiet=quiet, log=log)
    relay = Relay(command, to_server=pager.to_server, to_client=pager.to_client)
    return relay.run()
