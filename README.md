# kitforge

Useful libraries and MCP servers.

Each package here exists because people asked for it: an open GitHub issue, a forum thread, a
gap where the only existing project is unmaintained. The demand evidence for each one is kept in
[`demand/`](demand/) and linked from its README.

## Packages

| Package | What it does | Install | Status |
| --- | --- | --- | --- |
| [mcptest](packages/mcptest/) | Automated tests, linting and breaking-change checks for MCP servers (pytest plugin + CLI) | `pip install pytest-mcp-server` | 0.5.0 |
| [cimdkit](packages/cimdkit/) | OAuth Client ID Metadata Documents (CIMD) for authorization servers: safe fetch, validation, caching, redirect URI matching for MCP clients | `pip install cimdkit` | 0.2.0 |
| [askfirst](packages/askfirst/) | Confirm destructive MCP tool calls with the user (elicitation, or a signed one-time token on clients without it) and a real read-only mode for Python MCP servers | `pip install askfirst` | 0.2.0 |
| [schemashim](packages/schemashim/) | Fix tool JSON Schemas that Gemini and OpenAI strict mode reject (`$ref`, `anyOf` null, arrays without `items`, empty enums...) and property names Claude rejects (`accounts[]`, `StartTime<`), and map the model's arguments back, for MCP clients and agent frameworks | `pip install schemashim` | 0.4.0 |
| [toolcap](packages/toolcap/) | Keep MCP tool results under the client's token limit (Claude Code's 25,000): cursor pagination of long lists and text, or safe truncation, as one call, a decorator, or a proxy for stdio and remote HTTP servers | `pip install toolcap` | 0.4.1 |
| [bomscout](packages/bomscout/) | MCP server for OWASP Dependency-Track: which projects a CVE affects and its remediation status, findings ranked by severity/EPSS, licenses, policy violations, where a package is used | `pip install bomscout` | 0.1.2 |
| [skillhop](packages/skillhop/) | Install the skills MCP servers serve (Skills over MCP, SEP-2640) into Claude Code, Codex, Cursor, Gemini CLI, Copilot, goose or OpenCode, or a zip for claude.ai, verified against the server's digests, with `check` for changes | `pip install skillhop` | 0.1.1 |
| [cleanpipe](packages/cleanpipe/) | Fix MCP stdio servers that print logs or banners to stdout: wraps any server so only JSON-RPC reaches the client (no more handshake timeouts or `Unexpected token` errors), plus `cleanpipe check` for CI | `pip install cleanpipe` | 0.2.0 |
| [briefed](packages/briefed/) | Deliver MCP server instructions to clients that drop or cut them (claude.ai connectors, Kiro, Google ADK, agno...): folds `initialize` instructions into the tool list, as a stdio proxy, a local HTTP proxy for hosted servers, ASGI middleware for your own remote server, or one function, plus `briefed show` | `pip install briefed` | 0.2.0 |
| [reattach](packages/reattach/) | Fix MCP `404 Session not found` after a Streamable HTTP server restarts, redeploys, scales out or times out a session: replays `initialize` for clients that never do, as ASGI middleware or a reverse proxy for servers in any language | `pip install reattach` | 0.2.0 |
| [unstring](packages/unstring/) | Fix MCP tool calls that fail with `expected array, received string`: repairs arguments clients and models send as JSON strings (arrays, objects, numbers, booleans, even the whole object), guided by the tool's `inputSchema`, as a stdio proxy for any server, an HTTP proxy for remote servers, ASGI middleware or one function | `pip install unstring` | 0.2.0 |
| [flatresult](packages/flatresult/) | Fix MCP tool results that clients show as empty or reject (`Unsupported response item type: resource_link`): turns `structuredContent`-only results, resource links, embedded resources and audio into text and image blocks, reading linked resources from the server, as a stdio proxy for any server, a local HTTP proxy for remote servers (`flatresult http URL`), ASGI middleware or one function; `--join` merges text blocks for clients that read only one | `pip install flatresult` | 0.4.0 |
| [longcall](packages/longcall/) | Fix MCP tool calls that time out (`MCP error -32001: Request timed out`, Claude Desktop's 4-minute limit): a proxy for any stdio or remote (Streamable HTTP) server that answers slow calls with a job id the model fetches later with `longcall_result`, or cancels them with an error the model can read, with per-tool timeouts | `pip install longcall` | 0.2.0 |
| [osmkit](packages/osmkit/) | Unofficial OpenStreetMap MCP server, no API key: geocoding and reverse geocoding (Nominatim), places near a point or inside a city's boundary (Overpass), car/bike/foot routing, travel-time matrices, "reachable within N minutes" areas, stop ordering and GPS map matching (OSRM), as GeoJSON, with the public servers' usage policies (1 request/s, cache, User-Agent, attribution) built in | `pip install osmkit-mcp` | 0.2.0 |
| [allpages](packages/allpages/) | Fix MCP clients that ignore `nextCursor` (Codex and others see only the first page of `tools/list`, so later tools are missing): a stdio or local HTTP proxy (`allpages http URL` for remote servers) that follows the pages and gives the client every tool, prompt and resource in one reply, plus `allpages check` to see what a client misses | `pip install mcp-allpages` | 0.2.0 |
| [askthru](packages/askthru/) | Fix MCP elicitation in clients that can't show it or decline it without asking (Claude Desktop, claude.ai, Codex, LibreChat): a proxy for stdio servers (`askthru proxy`) and remote Streamable HTTP servers (`askthru http`) that passes the server's questions (confirmations, missing values, sign-in links) to the user through the model and sends the answers back with `askthru_answer`, for session-based and 2026-07-28 servers | `pip install askthru` | 0.2.0 |
| [mcp-keyring](packages/mcp-keyring/) | Keep MCP server API keys out of plaintext client configs: a launcher that reads `keyring:NAME` values from the OS keyring (macOS Keychain, Windows Credential Manager, Linux Secret Service) or a `.env` file when the client starts the server, plus `scan` for plaintext keys in Claude Desktop, Claude Code, Cursor, VS Code, Windsurf, Gemini CLI, Kiro, opencode, Zed and Codex configs and a one-command `migrate` that edits JSON, JSONC (VS Code, Zed) and Codex `config.toml` in place | `pip install mcp-keyring` | 0.3.0 |
| [mcp-ondemand](packages/ondemand/) | Start stdio MCP servers on the first tool call instead of when the client opens a session, and stop them again when idle, so configured servers use no memory until they are needed: the tool list comes from a cache meanwhile, `list_changed` is sent when a restarted server's tools differ, and `--watch` restarts a server you are developing without a reconnect | `pip install mcp-ondemand` | 0.2.0 |
| [mcp-resource-tools](packages/resource-tools/) | Give an MCP server's resources and prompts to clients that only call tools (GitHub Copilot CLI, Amazon Q / Kiro CLI, agent frameworks, chat platforms): a stdio or local HTTP proxy that adds `list_resources`, `read_resource`, `list_prompts` and `get_prompt` tools, so docs, files, `resource_link` URIs and prompt templates reach the model | `pip install mcp-resource-tools` | 0.3.0 |
| [mcp-on-event](packages/on-event/) | Run a command when an MCP server emits an event (MCP Events, SEP-3415), for clients that can't subscribe yet: polls or streams subscriptions over stdio or Streamable HTTP (several from one JSON file with `run`), keeps the cursor on disk, skips duplicate events, and runs `claude -p`, `codex exec` or any script per event with the payload on stdin (never in the command line); `--once` for cron | `pip install mcp-on-event` | 0.2.0 |
| [mcp-outputguard](packages/outputguard/) | Fix `MCP error -32602: Structured content does not match the tool's output schema` and `has an output schema but did not return structured content`: a stdio or HTTP proxy for any MCP server that relaxes the output schemas clients cache (extra or dropped fields, `null`, date formats) and repairs each tool result to match, moving error objects out of `isError` results, so calls that worked on the server stop failing in the client; `http` mode for remote servers, `check` for CI | `pip install mcp-outputguard` | 0.2.0 |
| [mcp-tool-overrides](packages/tool-overrides/) | Override an MCP server's tools for any client, without changing the server: a stdio proxy that hides tools (globs, `--read-only`), renames or prefixes them, replaces, extends or shortens descriptions, edits parameter schemas, pins argument values the model can't see or change (`--fix create_issue.repo=web`) and fills defaults, plus `list` to see what the model gets and how many tokens the tool definitions cost | `pip install mcp-tool-overrides` | 0.1.0 |

## How packages are chosen

1. **Collect signals.** [`demand/collect.py`](demand/collect.py) searches GitHub for open
   requests and for the best existing project for every idea in
   [`demand/ideas.json`](demand/ideas.json).
2. **Score.** Each idea gets 0 to 100: 55% demand (open requests, most upvoted request), 45% gap
   (how strong and how maintained the best existing project is). Results land in
   [`demand/scores.json`](demand/scores.json).
3. **Check and build.** The top idea's evidence is read by hand before anything is built. Then
   it ships with tests, a README that opens with the problem, and a changelog.
4. **Measure.** Downloads, stars and issues on shipped packages decide what gets improved next.
   Packages people use come before new ones.

## Layout

```
packages/<name>/     one package per folder (Python: pyproject.toml, Node: package.json)
  src/  tests/  README.md  CHANGELOG.md  LICENSE
demand/              ideas.json, collect.py, scores.json
docs/                how releases and the daily run work
.github/workflows/   ci.yml (every package, Python 3.9 to 3.13), release.yml
```

## Releasing

Bump the version in the package's `pyproject.toml` or `package.json`, add a CHANGELOG entry, and
merge to `main`. The release workflow sees a version with no tag yet, runs the tests, publishes to
PyPI or npm, and creates the tag `<published name>-v<version>` (for example
`pytest-mcp-server-v0.2.0`) with a GitHub release. See [docs/RELEASING.md](docs/RELEASING.md).

## Contributing

Issues and pull requests are welcome. Requests for new packages are welcome too: open an issue
describing the problem and link where others have asked for the same thing.

## License

MIT
