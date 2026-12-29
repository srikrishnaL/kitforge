# Changelog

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
