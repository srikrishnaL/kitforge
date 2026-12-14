# Changelog

## 0.2.0 (2026-12-14)

- `askthru http URL [--host H] [--port P] [same options as proxy]`: a local reverse proxy for
  remote (Streamable HTTP) MCP servers, so servers that ask over HTTP work in clients that
  can't show their questions, or that advertise elicitation and cancel without asking
  (`--always`). Each `Mcp-Session-Id` gets its own bridge; 2026-07-28 requests share one.
  Questions on the server's SSE stream end the client's tool call early; the user's answer
  goes back as a POST with the client's own headers, and the tool's result comes back from
  `askthru_answer`. GET streams, DELETE and other paths are forwarded untouched.
- Messages the proxy sends upstream itself carry matching `Mcp-Method`/`Mcp-Name` headers
  (2026-07-28 servers reject a retry of `transfer` sent with `Mcp-Name: askthru_answer`).
- New `http` extra (httpx, uvicorn); `askthru.remote.AskThru` is the ASGI app.

## 0.1.0 (2026-12-11)

First release.

- `askthru proxy [--always] [--expire SECONDS|never] [--keep N] [--answer-tool NAME] [--quiet]
  [--log FILE] -- <server command>`: a stdio proxy for any MCP server. For clients that can't
  show elicitation, it tells the server they can, turns each question asked during a tool call
  into that call's result (message, fields, question id), and sends the user's answer from the
  added `askthru_answer` tool back to the server, checked against the requested schema.
- Session-based servers (`elicitation/create`, protocol 2025-06-18 and 2025-11-25) and
  2026-07-28 servers (`input_required` results, retried with `inputResponses` and
  `requestState`, several questions per round).
- Form questions (strings with formats and lengths, numbers, booleans, single and multi-select
  enums, defaults) and URL questions. Loose answers are fixed when the meaning is clear
  (`"3"`, `"yes"`, labels, one pick for a list).
- Clients that support elicitation are left alone; `--always` relays even then, for clients
  that advertise it and decline without asking.
- `askthru.Bridge`: the same logic as relay hooks; `askthru.check` and `askthru.describe` for
  requested schemas.
