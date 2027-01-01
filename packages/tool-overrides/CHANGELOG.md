# Changelog

## 0.1.0 (2027-01-01)

First release.

- `mcp-tool-overrides proxy [rules] -- CMD`: a stdio proxy for any MCP server that hides
  tools (`--hide`, `--only` globs, `--read-only`), renames or prefixes them (calls are mapped
  back), replaces, appends to or shortens descriptions (`--describe`, `--append`,
  `--max-description`), pins argument values the model can't see or change (`--fix`) and
  fills defaults (`--default`). Calls to hidden tools get `-32602 Unknown tool` from the
  proxy. `tools/list` pages are rewritten one by one.
- JSON rules file (`--rules`) with per-tool or glob rules for `name`, `title`, `description`,
  `append`, `annotations`, `params` (per-parameter schema changes), `fixed`, `defaults`,
  `hide`; clear errors for mistakes.
- `mcp-tool-overrides list [rules] -- CMD`: what the client will see, what changed, what is
  hidden, and the tool definitions' token count before and after; `--json` for the list.
- Python API: `Overrides`, `Overrides.tools()`, `Overrides.call()`.
