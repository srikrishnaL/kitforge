"""An MCP Python SDK server (1.x FastMCP or 2.x MCPServer) with slow tools."""

import anyio
from pydantic import BaseModel

try:
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:
    from mcp.server.fastmcp import FastMCP as Server

srv = Server("slow")


class Rows(BaseModel):
    rows: int


@srv.tool()
async def sleep(seconds: float, text: str):
    """Wait, then return the text."""
    await anyio.sleep(seconds)
    return text


@srv.tool()
async def report(seconds: float) -> Rows:
    """Wait, then return structured data."""
    await anyio.sleep(seconds)
    return Rows(rows=3)


if __name__ == "__main__":
    srv.run()
