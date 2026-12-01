# longcall outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. Post only after longcall 0.1.0
is on PyPI (https://pypi.org/project/longcall/). The issues below were open on 2026-12-01; check
again before posting, and skip any where the client already shipped a fix. Each offers a
workaround until the client's own timeout is configurable, not a replacement for fixing it.

## anthropics/claude-code#65643 (Claude Desktop ends MCP calls after 4 minutes, 12 comments)

https://github.com/anthropics/claude-code/issues/65643

> Until the 4-minute limit is configurable, a workaround that needs no change to the server: I
> wrote [longcall](https://github.com/srikrishnaL/kitforge/tree/main/packages/longcall) (MIT, no
> dependencies), a stdio proxy that answers a call still running after N seconds with a job id
> and keeps the call running. The model then fetches the real result with a `longcall_result`
> tool the proxy adds, so no single request gets near the limit:
>
> ```json
> {
>   "mcpServers": {
>     "ops": {
>       "command": "uvx",
>       "args": ["longcall", "proxy", "--timeout", "200", "--", "C:\\tools\\ops-mcp.exe"]
>     }
>   }
> }
> ```
>
> Since no request is left hanging until Desktop gives up, it may also avoid the wedge after
> repeated timeouts, though I have only tested the proxy, not Desktop's bridge.

## kirodotdev/Kiro#126 (`MCP error -32001: Request timed out`, 6 comments)

https://github.com/kirodotdev/Kiro/issues/126

> For long database queries and research calls, one way around the fixed request timeout until
> it's configurable: [longcall](https://github.com/srikrishnaL/kitforge/tree/main/packages/longcall)
> sits in front of any stdio MCP server, answers a call that is still running after
> `--timeout` seconds (50 by default) with a job id, and lets the agent fetch the result later
> with a `longcall_result` tool:
>
> ```json
> {
>   "mcpServers": {
>     "warehouse": {
>       "command": "uvx",
>       "args": ["longcall", "proxy", "--", "npx", "-y", "@acme/warehouse-mcp"]
>     }
>   }
> }
> ```

## livekit/agents#8523 (per-tool timeout in MCPToolOptions)

https://github.com/livekit/agents/issues/8523

> Until there's a per-tool option, for stdio servers this can be done outside the framework:
> [longcall](https://github.com/srikrishnaL/kitforge/tree/main/packages/longcall) in error mode
> gives each tool its own timeout, sends `notifications/cancelled` to the server when it runs
> out, and returns an `isError` result that says the tool timed out, so the model can tell the
> user instead of waiting:
>
> ```bash
> longcall proxy --mode error --timeout 10 --tool book_flight=120 -- python my_server.py
> ```
>
> It doesn't help for `MCPServerHTTP`, which this issue is mostly about; there the
> `read_timeout_seconds` change you describe is the right fix.
