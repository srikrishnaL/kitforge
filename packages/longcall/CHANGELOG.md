# Changelog

## 0.2.0 (2026-12-06)

- `longcall http URL [--host HOST] [--port PORT] [options]`: a local reverse proxy for remote
  (Streamable HTTP) MCP servers with the same deadlines, job ids, `longcall_result` and
  `--mode error` as `longcall proxy`. Works with JSON and SSE replies, session-based and
  2026-07-28 clients; the server's own errors (401, 404 session gone) pass through. Needs the
  new `http` extra (httpx, uvicorn).
- `longcall.remote.Longcall`: the same as an ASGI app.

## 0.1.0 (2026-12-01)

First release.

- `longcall proxy [--timeout SECONDS] [--tool NAME=SECONDS|off] [--mode background|error]
  [--cancel-after SECONDS] [--wait SECONDS] [--keep N] [--result-tool NAME] [--quiet]
  [--log FILE] -- <server command>`: a stdio proxy for any MCP server. A tool call still
  running at its timeout is answered with a job id and keeps running; the model fetches the
  result with the added `longcall_result` tool. `--mode error` cancels the call instead and
  returns an error result that names the timeout.
- `longcall.run()` and `longcall.Keeper` for use from Python.
