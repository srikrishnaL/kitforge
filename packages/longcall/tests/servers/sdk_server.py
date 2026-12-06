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


@srv.tool()
async def ping():
    """Answer at once."""
    return "pong"


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 2 and sys.argv[1] == "--http":  # Streamable HTTP on 127.0.0.1:<port>
        import uvicorn

        json_response = "--json" in sys.argv
        try:
            app = srv.streamable_http_app(json_response=json_response)
        except TypeError:  # SDK 1.x takes it in the constructor
            srv.settings.json_response = json_response
            app = srv.streamable_http_app()
        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[2]), log_level="warning")
    else:
        srv.run()
