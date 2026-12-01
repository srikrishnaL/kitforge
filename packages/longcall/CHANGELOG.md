# Changelog

## 0.1.0 (2026-12-01)

First release.

- `longcall proxy [--timeout SECONDS] [--tool NAME=SECONDS|off] [--mode background|error]
  [--cancel-after SECONDS] [--wait SECONDS] [--keep N] [--result-tool NAME] [--quiet]
  [--log FILE] -- <server command>`: a stdio proxy for any MCP server. A tool call still
  running at its timeout is answered with a job id and keeps running; the model fetches the
  result with the added `longcall_result` tool. `--mode error` cancels the call instead and
  returns an error result that names the timeout.
- `longcall.run()` and `longcall.Keeper` for use from Python.
