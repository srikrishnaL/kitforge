# Changelog

## 0.2.0 (2026-12-30)

- `mcp-outputguard http URL [--port 8080] [--host 127.0.0.1]`: a local reverse proxy for
  remote (Streamable HTTP) MCP servers, for clients and agent platforms that connect by URL.
  Same `--schemas`, `--no-null`, `--quiet`, `--log` as `proxy`; `--upstream-timeout`. Needs
  the new `http` extra (httpx, uvicorn).
- `mcp_outputguard.remote.OutputGuard`: ASGI middleware doing the same for any Streamable HTTP
  app (JSON or SSE replies, events passed on as they arrive). The schemas each client got
  are kept per `Mcp-Session-Id` (last 1000 sessions); requests without a session use the
  latest listing.

## 0.1.0 (2026-12-29)

First release.

- `mcp-outputguard proxy -- CMD`: a stdio proxy for any MCP server that relaxes each tool's
  `outputSchema` in `tools/list` (extra and missing fields, `null` values and any string
  format are accepted; `oneOf` becomes `anyOf`; types, enums and ranges stay) and repairs every
  `tools/call` result to match the schema the client got: error results lose
  `structuredContent` (its JSON becomes a text block), a missing `structuredContent` is filled
  in from the JSON text block, and values that still don't fit are left out of
  `structuredContent` with the full JSON kept as text. `--schemas strip|keep`, `--no-null`,
  `--quiet`, `--log FILE`.
- `mcp-outputguard check SCHEMA [RESULT]`: list every mismatch a strict client would report and
  print the repaired result; exit code 2 on a mismatch, for CI.
- `mcp-outputguard relax SCHEMA`: print the relaxed schema.
- Python API: `relax()`, `problems()`, `repair()`, `guard()`. No dependencies.
