# Changelog

## 0.3.0 (2026-12-31)

- `read_resource` pages long text: at most `--max-chars N` characters per call (default
  40000; `0` turns it off), with a last line naming the `offset` to read next. The tool has a
  new optional `offset` argument; it is handled by the proxy and not sent to the server.
  Images come with the first page. `max_chars=` on `ResourceTools` and
  `RemoteResourceTools`.
- README opens with what sets it apart (any existing server, any language, stdio or URL, no
  code changes) and points FastMCP 3 server authors to its built-in `ResourcesAsTools` /
  `PromptsAsTools` transforms.

## 0.2.0 (2026-12-24)

- `mcp-resource-tools http URL [--port] [--host] [--timeout]`: a local reverse proxy for
  remote (Streamable HTTP) MCP servers that adds the same four tools. The added tools ask the
  server with the calling client's headers (session, Authorization); everything else is
  forwarded as is, SSE streams included. Needs the new `http` extra (httpx, uvicorn).
- `resource_tools.remote.RemoteResourceTools`: the same as ASGI middleware around a server's
  own app, with no dependencies. Ids of different clients can't clash; 2026-07-28 requests get
  the client's `_meta` envelope and matching `Mcp-Method` / `Mcp-Name` headers.

## 0.1.0 (2026-12-22)

First release.

- `mcp-resource-tools proxy [--only resources|prompts] [--prefix TEXT] [--quiet] [--log FILE]
  -- <server command>`: adds `list_resources`, `read_resource`, `list_prompts` and
  `get_prompt` tools to a stdio MCP server's tool list, for the primitives the server
  announces, and answers them with `resources/list` + `resources/templates/list`,
  `resources/read`, `prompts/list` and `prompts/get`. Text, images (PNG, JPEG, GIF, WebP)
  and embedded resources become tool content; other binaries are described.
- Servers without tools of their own get a `tools` capability, so clients ask for the list.
- The server's own tools win on a name clash (use `--prefix`).
- Cancellation, paging cursors, JSON-string arguments and the 2026-07-28 protocol revision
  (`server/discover`, `resultType`) are handled.
