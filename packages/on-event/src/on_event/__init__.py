"""mcp-on-event: run a command when an MCP server emits an event (MCP Events, SEP-3415)."""

__version__ = "0.1.0"

from .rpc import Client, McpError, NotSupported, TransportError, connect  # noqa: E402
from .runner import Handler, Watcher  # noqa: E402
from .state import State  # noqa: E402

__all__ = ["Client", "Handler", "McpError", "NotSupported", "State", "TransportError",
           "Watcher", "connect", "__version__"]
