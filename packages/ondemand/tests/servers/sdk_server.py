"""An MCP Python SDK server (1.x FastMCP or 2.x MCPServer) that notes each start in $SDK_LOG."""

import os

try:
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:
    from mcp.server.fastmcp import FastMCP as Server

if os.environ.get("SDK_LOG"):
    with open(os.environ["SDK_LOG"], "a") as f:
        f.write(f"start {os.getpid()}\n")

srv = Server("weather", instructions="Ask for a city.")


@srv.tool()
def forecast(city: str):
    """Tomorrow's forecast for a city."""
    return f"{city}: sunny"


@srv.prompt()
def trip(city: str):
    """Plan a trip."""
    return f"Plan a trip to {city}."


if __name__ == "__main__":
    srv.run()
