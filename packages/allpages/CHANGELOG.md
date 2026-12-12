# Changelog

## 0.2.0 (2026-12-12)

- `allpages http URL [--port N] [--host ADDR] [--timeout SECONDS]`: a local reverse proxy for
  remote (Streamable HTTP) MCP servers, for clients and agent platforms that connect by URL
  (Onyx, AutoGPT, RAGFlow, Langflow, ...). Follow-up page requests carry the client's own
  headers (session id, credentials); the joined reply keeps the server's format, JSON or SSE.
  Needs the new `http` extra (httpx, uvicorn).
- `allpages.remote.AllPages`: the same as ASGI middleware for any Streamable HTTP server app,
  with no dependencies.

## 0.1.0 (2026-12-08)

First release.

- `allpages proxy [--max-pages N] [--only METHOD] [--quiet] [--log FILE] -- <server command>`:
  a stdio proxy for any MCP server. When the server answers `tools/list`, `prompts/list`,
  `resources/list` or `resources/templates/list` with a `nextCursor`, the proxy fetches the
  next pages itself and sends the client one reply with every item. Drops repeated items, stops
  at cursor loops and `--max-pages`, returns the pages so far if a later page fails, forwards
  cancellation to the page in flight.
- `allpages check [--timeout SECONDS] [--json] -- <server command>`: shows the items on each
  page of every list, and what clients that ignore `nextCursor` miss.
- `allpages.Pager`: the rewriting as a class for your own relay or gateway.
