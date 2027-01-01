"""A real MCP Python SDK server (1.x FastMCP or 2.x MCPServer)."""

try:  # SDK 2.x
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:  # SDK 1.x
    from mcp.server.fastmcp import FastMCP as Server

srv = Server("issues")


@srv.tool()
def create_issue(owner: str, repo: str, title: str, labels: str = ""):
    """Create an issue in a GitHub repository."""
    return f"created in {owner}/{repo}: {title} [{labels}]"


@srv.tool()
def delete_repo(owner: str, repo: str):
    """Delete a repository."""
    return f"deleted {owner}/{repo}"


if __name__ == "__main__":
    srv.run()
