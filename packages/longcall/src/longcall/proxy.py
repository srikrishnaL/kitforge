"""``longcall proxy``: run a stdio MCP server behind a :class:`~longcall.keeper.Keeper`."""

from __future__ import annotations

from typing import Any, BinaryIO, List, Optional

from ._relay import Relay
from .keeper import Keeper


def run(command: List[str], *, stdin: Optional[BinaryIO] = None,
        stdout: Optional[BinaryIO] = None, **options: Any) -> int:
    """Start ``command`` and relay stdio between it and the client until either side ends.

    ``options`` are :class:`Keeper` arguments (``timeout``, ``tools``, ``mode``,
    ``cancel_after``, ``wait``, ``keep``, ``result_tool``, ``quiet``, ``log``).
    Returns the server's exit code.
    """
    keeper = Keeper(**options)
    relay = Relay(command, to_server=keeper.to_server, to_client=keeper.to_client,
                  stdin=stdin, stdout=stdout, name="longcall proxy")
    keeper.send_client = relay.send_client
    keeper.send_server = relay.send_server
    try:
        return relay.run()
    finally:
        keeper.close()
