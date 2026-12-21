"""mcp-ondemand: start stdio MCP servers on the first tool call and stop them when idle."""

from .cache import Cache
from .supervisor import Supervisor, serve

__version__ = "0.2.0"

__all__ = ["Cache", "Supervisor", "serve", "__version__"]
