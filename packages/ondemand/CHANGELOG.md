# Changelog

## 0.1.0 (2026-12-18)

First release.

- `mcp-ondemand run [--idle SECONDS|off] [--watch PATH] [--name NAME] [--cache-dir DIR]
  [--start-timeout SECONDS] [--quiet] [--log FILE] -- <server command>`: answers
  `initialize`, `server/discover`, the tool/prompt/resource lists, `ping` and
  `logging/setLevel` from a per-server cache while the server is stopped; starts it on the
  first other request, replays `initialize` and `notifications/initialized`, and stops it
  after `--idle` seconds without traffic. Lists are fetched again on each start and the
  client gets `list_changed` notifications when they differ. `--watch` and SIGHUP restart the
  server in place.
- `mcp-ondemand status [--json]` and `mcp-ondemand forget [--name NAME | --all | -- CMD]`.
