# Changelog

## 0.3.0 (2026-12-27)

- `migrate` now works on JSONC configs, such as VS Code `mcp.json` and Zed `settings.json`
  with `//` and `/* */` comments or trailing commas, instead of refusing them. Every JSON
  config is edited in place: only the `command`, `args` and secret `env` values of the moved
  servers change (a missing `args` key is added after the server's last key), so comments,
  key order, indentation and other settings stay. The result must parse back to the planned
  config; a JSONC file that would not is left untouched.

## 0.2.0 (2026-12-20)

- `mcp-keyring migrate ~/.codex/config.toml` now moves Codex keys too. The file is edited in
  place: only the `command`, `args` and secret `env` values of the migrated servers change, so
  comments, profiles and other settings stay. Works with `env = { ... }`, `[mcp_servers.NAME.env]`
  tables and dotted `env.KEY` keys. The result is parsed again and must equal the planned config
  before anything is written. `scan` now points Codex users to `migrate` instead of printing
  manual steps.
- `scan` reports keys in Codex remote servers' `http_headers`.

## 0.1.0 (2026-12-15)

First release.

- `mcp-keyring run [--env-file FILE] [--override] [--no-expand] [--no-exec] [--quiet] -- CMD ARGS`:
  starts an MCP server (or any command) with `keyring:NAME` env values, `${keyring:NAME}`
  inside values and arguments, and `${VAR}` / `${VAR:-default}` resolved; secrets come from the
  OS keyring through `keyring`. Missing entries stop the launch with the `set` command to run.
- `mcp-keyring set | get | delete NAME`, `--service` / `$MCP_KEYRING_SERVICE`.
- `mcp-keyring scan [PATH...] [--json]`: plaintext keys (by name and by token shape) in env
  blocks, arguments, remote headers and URLs of Claude Desktop, Claude Code, Cursor, VS Code,
  Windsurf, Gemini CLI, Kiro, opencode, Zed and Codex configs.
- `mcp-keyring migrate PATH [--server NAME] [--dry-run] [--launcher CMD]`: moves them into the
  keyring, checks the read-back, rewrites the JSON config to start servers through
  `mcp-keyring run` and keeps a `.bak` copy.
