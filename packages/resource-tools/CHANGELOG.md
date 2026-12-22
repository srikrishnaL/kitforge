# Changelog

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
