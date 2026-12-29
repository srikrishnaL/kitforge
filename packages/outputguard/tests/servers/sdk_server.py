"""A real MCP Python SDK server (1.x FastMCP or 2.x MCPServer) with typed, structured output."""

from typing import List, Optional

from pydantic import BaseModel

try:  # SDK 2.x
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:  # SDK 1.x
    from mcp.server.fastmcp import FastMCP as Server

srv = Server("orders")


class Order(BaseModel):
    order_id: str
    total: float
    tags: List[str] = []
    note: Optional[str] = None


@srv.tool()
def place_order(book: str) -> Order:
    """Place an order for a book."""
    return Order(order_id="o-1", total=12.5, tags=[book])


if __name__ == "__main__":
    srv.run()
