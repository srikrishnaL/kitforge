"""An MCP Python SDK server (1.x FastMCP or 2.x MCPServer) with a tool, resources and a
prompt."""

try:
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:
    from mcp.server.fastmcp import FastMCP as Server

srv = Server("docs")


@srv.tool()
def search(query: str):
    """Search the docs."""
    return f"found {query}"


@srv.resource("docs://guide/intro", mime_type="text/markdown")
def intro():
    """Getting started."""
    return "# Intro\nInstall with pip."


@srv.resource("docs://guide/{topic}")
def guide(topic: str):
    """A guide page by topic."""
    return f"Guide for {topic}."


@srv.prompt()
def review(path: str):
    """Review a file."""
    return f"Review {path}."


if __name__ == "__main__":
    srv.run()
