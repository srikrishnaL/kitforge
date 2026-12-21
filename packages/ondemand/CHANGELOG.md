# Changelog

## 0.2.0 (2026-12-21)

- `run --key-env VAR` (repeatable): the cache is also picked by the values of these
  environment variables, so one command run with different settings (a token per account,
  a toolset list) keeps one cached tool list per setting instead of showing the other
  config's list until the server starts. Values are hashed into the file name and never
  stored; the file keeps the names, which `status` shows ("keyed by ...").
  `forget --key-env VAR -- CMD` finds such a cache. Without `--key-env`, cache names are the
  same as in 0.1.0. `--key-env` with `--name` is an error.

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
