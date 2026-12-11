"""``askthru proxy``: run a stdio MCP server behind a :class:`~askthru.bridge.Bridge`."""

from __future__ import annotations

from typing import Any, BinaryIO, List, Optional

from ._relay import Relay
from .bridge import Bridge


def run(command: List[str], *, stdin: Optional[BinaryIO] = None,
        stdout: Optional[BinaryIO] = None, **options: Any) -> int:
    """Start ``command`` and relay stdio between it and the client until either side ends.

    ``options`` are :class:`Bridge` arguments (``always``, ``expire``, ``keep``,
    ``answer_tool``, ``quiet``, ``log``). Returns the server's exit code.
    """
    bridge = Bridge(**options)
    relay = Relay(command, to_server=bridge.to_server, to_client=bridge.to_client,
                  stdin=stdin, stdout=stdout, name="askthru proxy")
    bridge.send_client = relay.send_client
    bridge.send_server = relay.send_server
    try:
        return relay.run()
    finally:
        bridge.close()
