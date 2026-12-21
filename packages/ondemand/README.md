# mcp-ondemand

MCP clients start every stdio server in your config when a session opens and keep it running
until the session ends, so ten servers across three open chats are thirty idle processes
holding memory. `mcp-ondemand` starts a server only when the model first calls one of its
tools, lists its tools from a cache until then, and stops it again after it has been idle.

```bash
pip install mcp-ondemand
```

Works with any stdio MCP server (Node, Python, Go, .NET, Docker) and any client that runs
stdio servers: Claude Code, Claude Desktop, Codex, Cursor, VS Code, Windsurf, opencode, Kiro.

## Example

Put `mcp-ondemand run --` in front of the server's command. Before:

```json
{
  "mcpServers": {
    "github": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"]
    }
  }
}
```

After:

```json
{
  "mcpServers": {
    "github": {
      "command": "mcp-ondemand",
      "args": ["run", "--idle", "300", "--", "npx", "-y", "@modelcontextprotocol/server-github"]
    }
  }
}
```

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.github]
command = "mcp-ondemand"
args = ["run", "--", "npx", "-y", "@modelcontextprotocol/server-github"]
```

The first session runs the server as usual and saves its answers to `initialize`,
`tools/list`, `prompts/list`, `resources/list` and `resources/templates/list`. From then on:

1. The client starts and lists tools: answered from the cache. No server process.
2. The model calls a tool: the server starts, gets the client's `initialize` and
   `notifications/initialized`, and then the call. The first call waits for the start-up.
3. Nothing happens for `--idle` seconds (default 600): the server is stopped.
4. The next call starts it again.

Each time the server starts, `mcp-ondemand` fetches the lists again. If they changed (you
updated the server, or it was given new tools), the cache is updated and the client gets
`notifications/tools/list_changed` (or the prompts/resources one), so it reloads them.

What gets logged to stderr (your client's MCP log):

```text
mcp-ondemand: started the server (pid 48211) for tools/call
mcp-ondemand: stopped the server (idle for 300s)
```

## Developing a server: `--watch`

```bash
mcp-ondemand run --idle off --watch ./src -- node build/index.js
```

When a file under `./src` changes, the server is restarted in place (once no request is
waiting on it) and the client is told if the tools changed. The session and conversation
stay; no reconnect. `kill -HUP <mcp-ondemand pid>` does the same on macOS and Linux, for
example after a token rotation.

## Options

`mcp-ondemand run [options] -- <server command>`

- `--idle SECONDS`: stop the server after this long without traffic (default 600). `off`
  keeps it running once it has started.
- `--watch PATH`: restart the server when a file under PATH changes (repeatable; `.git`,
  `node_modules`, `__pycache__` and hidden folders are skipped).
- `--name NAME`: the cache file name. By default it is made from the command line and the
  working folder, so two configs of the same server get separate caches.
- `--key-env VAR`: also pick the cache by the value of environment variable VAR
  (repeatable). Use it when one command runs with different settings that change its tools,
  for example a token per account or a toolset list (see below). Values are hashed into the
  file name and never stored.
- `--cache-dir DIR`: where cache files go. Default: `~/.cache/mcp-ondemand` (Linux),
  `~/Library/Caches/mcp-ondemand` (macOS), `%LOCALAPPDATA%\mcp-ondemand\cache` (Windows), or
  `$MCP_ONDEMAND_CACHE`.
- `--start-timeout SECONDS`: give up on a server that has not answered `initialize` by then
  (default 60). Waiting requests get an error.
- `--quiet`: no log lines on stderr. `--log FILE`: also append them to FILE.

`mcp-ondemand status` lists the cached servers (`--json` for a script). `mcp-ondemand forget --name NAME`
(or `--all`, or `forget [--key-env VAR] -- <server command>`) deletes a cache, so the next
session starts the server at `initialize` again.

## One server, several settings: `--key-env`

The cache is picked by the command line and the working folder. Two configs that run the
same command with different environment variables share it, so if those variables change
the tools, the second config is first shown the other one's list. Name the variables that
matter:

```json
{
  "mcpServers": {
    "github-work": {
      "command": "mcp-ondemand",
      "args": ["run", "--key-env", "GITHUB_TOOLSETS", "--", "npx", "-y", "@acme/github-mcp"],
      "env": {"GITHUB_TOOLSETS": "repos,issues,pull_requests"}
    },
    "github-readonly": {
      "command": "mcp-ondemand",
      "args": ["run", "--key-env", "GITHUB_TOOLSETS", "--", "npx", "-y", "@acme/github-mcp"],
      "env": {"GITHUB_TOOLSETS": "repos"}
    }
  }
}
```

Each value gets its own cache file. Only a SHA-256 of each value goes into the file name;
the file itself holds the variable names (shown by `mcp-ondemand status`), not the values,
so it is safe to key by a token. A variable that is not set counts as its own value.

## What it does with each message

- `initialize`: answered from the cache when the client asks for the same protocol version
  as last time; otherwise the server starts and answers it. The reply declares
  `listChanged` for tools, prompts and resources, since `mcp-ondemand` may send those.
- `tools/list`, `prompts/list`, `resources/list`, `resources/templates/list`,
  `server/discover`: from the cache while the server is stopped (page by page, by cursor),
  from the server while it runs.
- `ping`, `logging/setLevel`: answered while stopped; the log level is replayed on start.
- Everything else (`tools/call`, `resources/read`, `prompts/get`, `completion/complete`, ...)
  starts the server if needed and is forwarded in order.
- Requests from the server (sampling, elicitation, `roots/list`) and its notifications go to
  the client unchanged. A server waiting on the client is not idle.
- If the server exits on its own, requests it had not answered get a JSON-RPC error, and the
  next request starts it again.
- 2026-07-28 clients that skip `initialize` work the same way; the protocol version in
  `_meta` is part of the cache key.

## Limits

- The first tool call after a stop waits for the server to start (often 1 to 3 seconds for
  `npx` servers). Use a longer `--idle` for servers you call often.
- A server is not stopped while a resource subscription is open, a request is running, or
  the server is waiting on the client.
- State kept inside the server process (an open browser, a login made through a tool, an
  in-memory database) is lost when it is stopped. Use `--idle off` for such servers; you keep
  the cached tool list and `--watch`.
- The cache key is the command line and folder, plus only the variables named with
  `--key-env`. If you give the same command other environment variables that change its
  tools, add them with `--key-env` (or set `--name` per config). A stale list is corrected
  (with `list_changed`) the next time the server starts.
- The cache holds the server's own answers (tool names, descriptions, schemas, instructions)
  in a file readable only by you. Nothing the client sends is saved.
- stdio servers only. For remote servers there is no process to save.

## Why this exists

Clients start every configured server for every session. People measured it and asked for
lazy starts and idle stops:

- [anthropics/claude-code#112705](https://github.com/anthropics/claude-code/issues/112705):
  three stdio servers took 346 MB per chat before any tool was called; with a start-on-first-use
  gateway it was 38 MB.
- [jmfederico/pi-web#577](https://github.com/jmfederico/pi-web/issues/577): "Lazy MCP
  lifecycle: start stdio servers at first tool call, close after idle".
- [openclaw/openclaw#207360](https://github.com/openclaw/openclaw/issues/207360): stdio MCP
  footprint is unbounded by default.
- [smart-mcp-proxy/mcpproxy-go#2098](https://github.com/smart-mcp-proxy/mcpproxy-go/issues/2098):
  let enabled MCP servers sleep when idle.
- [anthropics/claude-code#108202](https://github.com/anthropics/claude-code/issues/108202) and
  [#115984](https://github.com/anthropics/claude-code/issues/115984): reload a rebuilt server
  (or one with a new token) without losing the session.

The existing answers are one-off wrappers for a single server or plugins for a single
client. This is one small launcher, with no dependencies, for every server and client.

## License

MIT
