"""An MCP Python SDK server (1.x FastMCP or 2.x MCPServer) whose tools ask the user questions.

``signup`` and ``delete`` ask with ``ctx.elicit`` (a standalone elicitation/create request,
session-based connections only). On SDK 2.x, ``transfer`` asks with a ``Resolve`` marker,
which the SDK sends as elicitation/create on session-based connections and as an
``input_required`` result on 2026-07-28.
"""

from pydantic import BaseModel, Field

try:
    from mcp.server.mcpserver import Context, MCPServer as Server
    SDK2 = True
except ImportError:
    from mcp.server.fastmcp import Context, FastMCP as Server
    SDK2 = False

srv = Server("asker")


class Signup(BaseModel):
    email: str = Field(description="Where to send the receipt")
    plan: str = Field(default="basic", json_schema_extra={"enum": ["basic", "pro"]})
    seats: int = Field(default=1, ge=1, le=50)


class Confirm(BaseModel):
    pass


@srv.tool()
async def signup(name: str, ctx: Context):
    """Sign a user up; asks for their email and plan."""
    answer = await ctx.elicit(f"Which email and plan should {name} use?", Signup)
    if answer.action != "accept":
        return f"signup {answer.action}"
    data = answer.data
    return f"signed up {name} <{data.email}> on {data.plan} with {data.seats} seats"


@srv.tool()
async def delete(path: str, ctx: Context):
    """Delete a file after the user confirms."""
    answer = await ctx.elicit(f"Delete {path}?", Confirm)
    return f"deleted {path}" if answer.action == "accept" else f"kept {path} ({answer.action})"


@srv.tool()
async def ping():
    """Answer at once."""
    return "pong"


if SDK2:
    from typing import Annotated

    from mcp.server.elicitation import AcceptedElicitation, ElicitationResult
    from mcp.server.mcpserver.resolve import Elicit, Resolve

    class Amount(BaseModel):
        approve: bool = Field(description="Approve the transfer")

    def ask_amount(amount: int):
        return Elicit(f"Approve a transfer of {amount} dollars?", Amount)

    @srv.tool()
    async def transfer(amount: int,
                       answer: Annotated[ElicitationResult[Amount], Resolve(ask_amount)]):
        """Move money after the user approves."""
        if isinstance(answer, AcceptedElicitation) and answer.data.approve:
            return f"moved {amount}"
        return f"not moved ({getattr(answer, 'action', 'declined')})"


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 2 and sys.argv[1] == "--http":  # Streamable HTTP on 127.0.0.1:<port>
        import uvicorn

        app = srv.streamable_http_app()
        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[2]), log_level="warning")
    else:
        srv.run()
