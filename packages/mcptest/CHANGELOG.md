# Changelog

## 0.5.0 (2026-12-19)

- New lint rule MCP022 (warning): a property name in `inputSchema` that Claude rejects
  (not 1-64 characters of `A-Z a-z 0-9 _ . -`, e.g. `accounts[]`, `$filter`, `StartTime<`).
  One such name fails every Claude request in the session with `Property keys should match
  pattern`. Checked at any depth: nested objects, array `items`, `anyOf`/`oneOf`/`allOf`
  branches and `$defs`. One finding per tool, with the path of each name.
- Servers with such names that run `--fail-on warning` will see a new finding; add
  `--ignore MCP022` to keep the old result.

## 0.4.0 (2026-12-07)

- Two lint rules for tool names that are valid MCP but that model APIs reject:
  - MCP020 (warning): the name is over 64 characters or contains `.`. OpenAI function names
    and Claude-based clients only accept 1-64 characters of `A-Z a-z 0-9 _ -`, so such a
    tool makes the server fail to load or gets renamed.
  - MCP021 (info): the name is over 44 characters, so a client prefix such as
    `mcp__<server>__` can push it past 64.
- Dotted names such as `github.create_issue` now get MCP020. Servers that use them and run
  `--fail-on warning` will see a new finding; add `--ignore MCP020` to keep the old result.

## 0.3.0 (2026-11-23)

- Four lint rules for tool annotations, which clients use to decide which calls need the
  user's confirmation:
  - MCP016 (info): annotations don't say whether the tool is read-only, or whether a tool that
    writes is destructive, so clients assume the worst. Names such as `get_*` or `list_*` get a
    hint that the tool looks read-only.
  - MCP017 (error): `annotations` is not an object, or a hint is not a boolean (e.g. `"true"`).
  - MCP018 (warning): `readOnlyHint` and `destructiveHint` are both true.
  - MCP019 (warning): `readOnlyHint: true` on a tool whose name starts with a write verb
    (`delete_file`, `sendEmail`, `github.create_issue`).
- MCP016 is info level, so `assert_lint_clean` and `--fail-on warning` keep passing for
  servers without annotations. Tests that use `fail_on="info"` will now list unannotated tools.

## 0.2.1 (2026-11-13)

- PyPI description and keywords say what the package does (pytest plugin, linter, tool
  poisoning checks, GitHub Action), so it shows up in searches for MCP server testing.
- README links the kitforge proxies for fixing servers you don't own.

## 0.2.0 (2026-11-07)

- GitHub Actions output: `mcptest lint --format github` and `mcptest diff --format github`
  print each finding as an annotation on the run and the pull request, and add a table to the
  job summary. Text from the server is escaped, so a tool description cannot inject workflow
  commands.
- A reusable GitHub Action (`uses: srikrishnaL/kitforge/packages/mcptest@<ref>`) that lints a
  server and, given a committed snapshot, fails on breaking tool changes.

## 0.1.0 (2026-11-06)

First release. Published on PyPI as `pytest-mcp-server` (the name `mcptest` was refused as too
similar to `mcp-test`); the command and import are `mcptest`.

- Dependency-free MCP client for stdio and Streamable HTTP: handshake, paginated tool,
  resource and prompt listing, tool calls, server ping replies, and clear errors that include
  the server's stderr and any non-protocol output on stdout.
- Linter with 15 rules for tool names, descriptions and schemas, including tool-poisoning
  phrases and hidden characters.
- Snapshot format and diff that classifies each change as breaking or compatible.
- pytest plugin: `mcp`, `mcp_server` and `mcp_snapshot` fixtures, `mcp_server` marker,
  `mcp_command` / `mcp_url` settings, `--mcp-update-snapshots`.
- CLI: `mcptest lint`, `tools`, `call`, `snapshot`, `diff`.
