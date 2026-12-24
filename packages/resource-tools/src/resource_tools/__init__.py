"""mcp-resource-tools: give an MCP server's resources and prompts to clients that only call
tools."""

from .bridge import ResourceTools, tool_definitions

__version__ = "0.2.0"

__all__ = ["ResourceTools", "tool_definitions", "__version__"]
