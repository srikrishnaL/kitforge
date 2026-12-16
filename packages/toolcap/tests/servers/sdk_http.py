"""An MCP Python SDK server (1.x FastMCP or 2.x MCPServer) over Streamable HTTP with a tool
that returns too much. ``python sdk_http.py PORT [--json]``."""

import json
import sys

try:
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:
    from mcp.server.fastmcp import FastMCP as Server

srv = Server("big")
CALLS = {"n": 0}


@srv.tool(structured_output=False)
def list_components(count: int = 400):
    """List every UI component (like a big docs-list)."""
    CALLS["n"] += 1
    return json.dumps([{"id": f"button-{i}", "title": f"Button {i}", "summary": "s" * 60}
                       for i in range(count)])


@srv.tool(structured_output=False)
def calls():
    """How many times list_components ran."""
    return str(CALLS["n"])


if __name__ == "__main__":
    import uvicorn

    json_response = "--json" in sys.argv
    try:
        app = srv.streamable_http_app(json_response=json_response)
    except TypeError:  # SDK 1.x takes it in the settings
        srv.settings.json_response = json_response
        app = srv.streamable_http_app()
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
