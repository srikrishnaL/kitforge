# Changelog

## 0.4.1 (2026-12-28)

- Results are never returned over the budget any more. When cutting strings and lists is not
  enough, because an object has so many keys that its keys and numbers alone are over the
  budget (for example 80 named counters at 200 tokens), toolcap now keeps the first keys of
  the widest objects with their exact values and replaces the rest with one
  `"...": "[N more keys cut]"` entry. The keys that lead to the list being paged are never
  cut, and key order is kept. This also covers wide fields around a paged list and wide
  objects inside one oversized item. Before, `page()` and `trim()` returned such results
  over the budget without saying so (#58).
- If even that cannot fit the budget (a bare enormous number, say), `page()` and `trim()`
  raise `ValueError`; the proxies send it to the model as a tool error.

## 0.4.0 (2026-12-16)

- `toolcap http URL`: a local HTTP proxy in front of a remote (Streamable HTTP) MCP server,
  for servers you reach by URL, such as Storybook's `/mcp` or a hosted server. Same paging,
  `--max-tokens`, `--trim`, `--tool` and `--cursor-param` as `toolcap proxy`, plus `--port`,
  `--host`, `--timeout` and `--log`. JSON and SSE replies both work; SSE events are passed on
  as they arrive. Needs the new `http` extra (`pip install "toolcap[http]"`).
- `toolcap.remote.ToolCap`: the same as ASGI middleware around your own server's app, with
  no dependencies. Each MCP session keeps its own memory of results.
- Later pages served from memory, and cursor errors, now carry `resultType: "complete"` when
  the client speaks MCP 2026-07-28 or later, which those clients require on every result.

## 0.3.0 (2026-11-21)

- `toolcap proxy --tool NAME=TOKENS`: a budget for one tool that overrides `--max-tokens`, used
  for its first page and every later page. Repeat it for more tools.
- `toolcap proxy --tool NAME=off`: that tool is passed through exactly as the server sends it,
  with no added `cursor` parameter, its `outputSchema` kept and nothing cut.
- If serving a later page from memory fails, the model now gets a tool error it can act on,
  instead of the call reaching the server with the proxy's own `cursor` argument.

## 0.2.0 (2026-11-13)

- `toolcap proxy [--max-tokens N] [--trim] -- <server command>`: runs any stdio MCP server
  behind toolcap, so its oversized results are paged without changing the server. Adds an
  optional `cursor` parameter to each tool, pages text and JSON results that are over the
  budget, keeps the last 16 full results in memory so later pages don't re-run the tool, and
  trims the results of tools that already have their own `cursor` parameter.
- New `toolcap` command (also `python -m toolcap`).

## 0.1.0 (2026-11-11)

First release.

- `Cap(max_tokens).page(data, cursor)`: returns any tool result as text that fits a token
  budget. Lists (or the largest list inside a dict, or the one at `key=`) are split into pages
  of whole items with a `page` object (`items`, `total`, `next_cursor`, `note`); text is split
  at line breaks with a footer; one item bigger than the budget is cut and paging moves on;
  values without lists keep every key and get long strings and lists cut.
- Stateless cursors (offset + fingerprint of the full result). Results that changed between
  pages are flagged in the note; cursors toolcap did not issue raise `CursorError`, an MCP SDK
  `ToolError` whose text reaches the model.
- `Cap.trim(data)`: the same fitting without cursors, with a note on what was left out.
- `@cap.paginate` decorator for sync and async tools: adds a `cursor` parameter (resolving
  string annotations, keeping `Context` parameters), mentions it in the description, and
  declares no output schema so pages are not duplicated as `structuredContent`.
- `TOOLCAP_MAX_TOKENS` environment variable, custom token counters, JSON indent setting.
- Tested with the MCP Python SDK 1.10, 1.x and 2.x.
