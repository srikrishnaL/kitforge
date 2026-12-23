# flatresult outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. Both issues were open on
2026-11-27; check again before posting, and skip any where the client or server already shipped
a fix. Post only after flatresult 0.1.0 is on PyPI. Each offers a workaround until the client
or server is fixed, not a replacement for fixing it.

## microsoft/work-iq#240 (`fetch` results only in `structuredContent`, blank in Cursor)

https://github.com/microsoft/work-iq/issues/240

> Until the server also sends the JSON as a text block, a client-side workaround: I wrote
> [flatresult](https://github.com/srikrishnaL/kitforge/tree/main/packages/flatresult) (MIT, no
> dependencies), a stdio proxy that adds a text block with the `structuredContent` JSON when a
> tool result has none, and leaves everything else alone. For a remote server, put it in front
> of `mcp-remote` in Cursor's `mcp.json`:
>
> ```json
> {
>   "mcpServers": {
>     "workiq": {
>       "command": "uvx",
>       "args": ["flatresult", "proxy", "--", "npx", "-y", "mcp-remote", "https://workiq.svc.cloud.microsoft/mcp"]
>     }
>   }
> }
> ```
>
> Each rewrite is logged on stderr (`flatresult: structuredContent: structuredContent -> text
> block (...)`), so it also shows which tools are affected.

## charmbracelet/crush#3846 (embedded resources render as `&{0x... map[] <nil>}`)

https://github.com/charmbracelet/crush/issues/3846

Also relevant to tobi/qmd#959 (the server side of the same report); one comment here is enough.

> A workaround until the content switch handles `*mcp.EmbeddedResource`: wrap the server in
> [flatresult](https://github.com/srikrishnaL/kitforge/tree/main/packages/flatresult), a stdio
> proxy that turns embedded text resources into plain text blocks (`<uri> (<mime type>):` and
> the text), image blobs into image blocks, and `resource_link`s into text with the linked
> resource's contents read from the server. For qmd in `crush.json`:
>
> ```json
> {
>   "mcp": {
>     "qmd": {
>       "type": "stdio",
>       "command": "uvx",
>       "args": ["flatresult", "proxy", "--", "qmd", "mcp"]
>     }
>   }
> }
> ```
>
> MIT, no dependencies; only `tools/call` results are rewritten.

Before posting: check qmd's real MCP command (`qmd mcp` is a guess from the issue) and Crush's
current config keys.

## Added 2026-12-10 (flatresult 0.2.0): summary text, data in `structuredContent`

All three were open on 2026-12-10. Post only after flatresult 0.2.0 is on PyPI, and skip any
that has a merged fix by then.

### google-gemini/gemini-cli#30545 (`structuredContent` dropped, parse error without `content`)

https://github.com/google-gemini/gemini-cli/issues/30545

> Until `transformMcpContentToParts` reads `structuredContent`, a workaround that needs no
> server change: [flatresult](https://github.com/srikrishnaL/kitforge/tree/main/packages/flatresult)
> (MIT, no dependencies) is a stdio proxy that adds the `structuredContent` JSON as a text block.
> By default it does that when there is no text block (which also fixes the missing-`content`
> case); with `--structured always` it also adds it after a summary text, unless a text block
> already holds the same JSON. In `settings.json`:
>
> ```json
> {
>   "mcpServers": {
>     "my-server": {
>       "command": "uvx",
>       "args": ["flatresult", "proxy", "--structured", "always", "--", "node", "server.js"]
>     }
>   }
> }
> ```

### agentscope-ai/agentscope#3436 (MCPTool drops `structuredContent` next to a text summary)

https://github.com/agentscope-ai/agentscope/issues/3436

> A stopgap for stdio servers until MCPTool handles this: wrapping the server command in
> `uvx flatresult proxy --structured always -- <server command>` makes every result whose text
> is only a summary also carry the `structuredContent` JSON as text, so the model sees it.
> [flatresult](https://github.com/srikrishnaL/kitforge/tree/main/packages/flatresult) skips
> results that already mirror the JSON (FastMCP's do), so nothing is sent twice.

### n8n-io/n8n#46488 (error details in `structuredContent` with empty `content`)

https://github.com/n8n-io/n8n/issues/46488

Still open on 2026-12-17. Updated for flatresult 0.3.0: the MCP Client Tool connects by URL, so
the reply now uses `flatresult http` instead of a stdio command. Post only after 0.3.0 is on
PyPI.

> A workaround until the MCP Client Tool reads `structuredContent`:
> [flatresult](https://github.com/srikrishnaL/kitforge/tree/main/packages/flatresult) (MIT) has
> a small local HTTP proxy that adds the `structuredContent` JSON as a text block when
> `content` is empty, `isError` included, so `INVALID_QUERY` / `Use one word` reach the agent:
>
> ```bash
> pip install "flatresult[http]"
> flatresult http https://your-mcp-server.example.com/mcp --host 0.0.0.0 --port 8080
> ```
>
> Then set the MCP Client Tool's endpoint to `http://<that machine>:8080/mcp`. Headers
> (credentials included) pass through unchanged; add `--structured always` if some tools also
> return only a summary in text.

Check first: that the n8n instance can reach the machine running the proxy (self-hosted n8n on
the same network or host); skip the post if the reporter uses n8n Cloud.

## Added 2026-12-23 (flatresult 0.4.0): clients that read only one text block

Post only after flatresult 0.4.0 is on PyPI, and only if the issue is still open. Not for
PostHog/posthog-js#6243 (fixed in that server on 2026-12-17) or dhyansraj/mcp-mesh#1630 (the
maintainers are changing their own Java API; a proxy is no help there).

### aberemia24/code-executor-MCP#74 (`callTool()` keeps only `content[0]` text)

https://github.com/aberemia24/code-executor-MCP/issues/74

> Until `callTool()` reads every block, a workaround for the servers you call: I wrote
> [flatresult](https://github.com/srikrishnaL/kitforge/tree/main/packages/flatresult) (MIT, no
> dependencies), a stdio proxy you put in front of a server command. `--join` sends every text
> block as one, and embedded resources and `resource_link` blocks are turned into text first,
> so the first block holds the whole result:
>
> ```json
> { "command": "uvx", "args": ["flatresult", "proxy", "--join", "--", "npx", "-y", "@acme/mcp-server"] }
> ```
>
> Each rewrite is logged on stderr (`flatresult: content: text -> 3 text blocks joined into
> one`), so it also shows which tools return more than one block.
