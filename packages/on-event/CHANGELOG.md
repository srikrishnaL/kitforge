# Changelog

## 0.1.0 (2026-12-25)

First release.

- `mcp-on-event list [--json]`: the event types a server offers (`events/list`, all pages),
  with delivery modes and subscription arguments.
- `mcp-on-event watch EVENT [--arg KEY=VALUE] [--exec COMMAND]`: subscribes with push
  (`events/stream`) or poll (`events/poll`) and runs the command once per new event, with
  the event on stdin and in `MCP_EVENT_*` variables (never in the command line).
- The cursor and the last 500 handled event ids are saved per subscription, so restarts
  resume and duplicates are skipped. `--state`, `--reset`, `--max-age`, `--max-events`.
- `--once` for cron and CI; `--on-error stop` keeps the cursor before a failed event;
  `--on-gap` runs when the server reports skipped events; `--timeout` for commands.
- Push streams reconnect from the saved cursor when they drop, end or go silent for three
  heartbeat intervals; stdio servers that exit are started again.
- stdio and Streamable HTTP (2026-07-28 routing headers `Mcp-Method`, `Mcp-Name`,
  `Mcp-Param-*` from `x-mcp-header`), `--header` for auth.
