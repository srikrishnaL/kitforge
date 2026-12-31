# mcp-resource-tools

Many MCP clients only call tools (GitHub Copilot CLI, Codex, agent frameworks, chat
platforms), so an MCP server's resources and prompts never reach the model: its docs, schemas
and files stay unread, and a `resource_link` URI that one of its tools returns is a dead end.
`mcp-resource-tools` sits in front of any existing server, in any language, local (stdio) or
remote (URL), and adds `list_resources`, `read_resource`, `list_prompts` and `get_prompt`
tools that fetch them from it. No change to the server or the client is needed.

```bash
pip install mcp-resource-tools
```

Python 3.9+, no dependencies. Works with stdio servers written in any language, and with
remote (Streamable HTTP) servers through `mcp-resource-tools http` (see below).

Writing your own server in FastMCP 3? Its built-in
[`ResourcesAsTools` and `PromptsAsTools`](https://gofastmcp.com/servers/transforms/resources-as-tools)
transforms do this inside the server. Use `mcp-resource-tools` for servers you don't
control or can't change.

## Example

Put `mcp-resource-tools proxy --` in front of the server's command in your client's config.
For GitHub Copilot CLI (`~/.copilot/mcp-config.json`):

```json
{
  "mcpServers": {
    "docs": {
      "type": "local",
      "command": "mcp-resource-tools",
      "args": ["proxy", "--", "npx", "-y", "@acme/docs-server"],
      "tools": ["*"]
    }
  }
}
```

Any other client takes the same `command` and `args` (Claude Desktop, Cursor, Kiro, LibreChat,
Codex's `config.toml`, agent frameworks that start stdio servers).

The model now sees the server's own tools plus:

| Tool | Asks the server | Added when the server announces |
| --- | --- | --- |
| `list_resources` | `resources/list` and `resources/templates/list` | `resources` |
| `read_resource` | `resources/read` | `resources` |
| `list_prompts` | `prompts/list` | `prompts` |
| `get_prompt` | `prompts/get` | `prompts` |

A call to `list_resources` returns:

```
3 resources:
- docs://guide/intro  "Introduction" (text/markdown, 42 bytes): Getting started.
- docs://logo.png  "logo" (image/png)
- docs://data.bin  "data" (application/octet-stream)

URI templates (fill in the {placeholders} and read the URI):
- docs://guide/{topic}  "guide": A guide page by topic.
```

`read_resource` returns the resource's text, or an image block for PNG, JPEG, GIF and WebP
(other binary content is described, not dumped). Long text comes in pages of 40,000
characters (`--max-chars`), so one big file can't flood the model's context; the last line
of each page says how to get the next one:

```
[characters 0-40,000 of 182,113. For the rest call read_resource with uri "docs://api/reference" and offset 40000.]
```

 `get_prompt` returns the prompt's messages as
text, each under its role (`[user]`, `[assistant]`), with embedded resources inlined.

On stderr (or the `--log` file) the proxy says what it added:

```
mcp-resource-tools: adding list_resources, read_resource, list_prompts, get_prompt for the server's prompts and resources
```

## Remote servers (Streamable HTTP)

For a server you reach by URL (a hosted MCP server, a gateway, LibreChat or an agent framework
that connects by URL), run a local proxy and point the client at it:

```bash
pip install "mcp-resource-tools[http]"
mcp-resource-tools http https://mcp.example.com/mcp --port 8080
```

```
mcp-resource-tools: forwarding to https://mcp.example.com/mcp; point your client at http://127.0.0.1:8080/mcp
```

The client connects to `http://127.0.0.1:8080/mcp` instead and gets the same four tools.
Every request and response is forwarded as is (SSE streams too), except that `tools/list`
replies get the added tools, and calls to them are answered by sending `resources/*` and
`prompts/*` requests to the server with the client's own headers (`Mcp-Session-Id`,
`Authorization`), so the server sees the same session and login. Use `--host 0.0.0.0` when
the client runs in a container. `--timeout SECONDS` (default 30) limits each request the added
tools send.

For your own Python server, wrap its ASGI app instead (no extra packages needed):

```python
from resource_tools.remote import RemoteResourceTools

app = RemoteResourceTools(mcp.streamable_http_app())
```

`RemoteResourceTools` takes the same settings as keywords: `groups`, `prefix`, `max_chars`,
`timeout`, `path`, `quiet`, `log`.

## Options

```
mcp-resource-tools proxy [--only resources|prompts] [--prefix TEXT] [--max-chars N] [--quiet] [--log FILE] -- <server command>
mcp-resource-tools http URL [--port 8080] [--host 127.0.0.1] [--timeout 30] [--only ...] [--prefix ...] [--max-chars N] [--quiet] [--log FILE]
```

- `--only resources` or `--only prompts`: add only that pair of tools (repeatable; default both).
- `--prefix TEXT`: put TEXT in front of each added name, e.g. `--prefix docs_` gives
  `docs_read_resource`. Use it when the server already has a tool called `read_resource` (the
  server's own tool always wins, and the proxy says so), or to tell several proxied servers
  apart in a client that doesn't namespace tools.
- `--max-chars N`: the most text one `read_resource` call returns (default 40000, about
  10,000 tokens). Longer text is paged: the model calls `read_resource` again with the
  `offset` the last line names. `--max-chars 0` turns paging off. Images come with the first
  page.
- `--quiet`: nothing on stderr. `--log FILE`: append the reports to a file instead.

## Details

- Only primitives the server announces get tools. A server with resources but no tools of its
  own gets a `tools` capability added to its `initialize` reply, so the client asks for the tool
  list and finds the four tools.
- Everything else passes through unchanged, byte for byte: the server's tools, notifications,
  and resources/prompts requests from clients that do support them.
- `list_resources` and `list_prompts` take an optional `cursor`; when the server pages its list,
  the result ends with the cursor for the next page.
- Prompt arguments are strings in MCP; numbers or booleans the model sends are converted. Tool
  arguments sent as a JSON string are parsed.
- Cancelling a call cancels the request the proxy made to the server.
- Works with session-based protocol versions and with the 2026-07-28 revision (`server/discover`,
  `_meta` protocol version, `resultType`).

## Limits

- `http` mode handles single JSON-RPC messages; batches pass through unchanged. A client that
  goes away mid-call doesn't cancel the requests the added tool already sent.
- Resource subscriptions (`resources/subscribe`) are not offered as tools.
- Paging counts characters, not tokens, and the server sends the whole resource for every
  page (MCP has no partial reads). Results of the server's own tools are not trimmed; for
  those, put [toolcap](https://github.com/srikrishnaL/kitforge/tree/main/packages/toolcap)
  in front as well.
- Prompts reach the model as tool output, not as a slash command the user picks; the model
  decides when to fetch one, so ask for it by name ("use the review prompt").

## Why this exists

Clients keep adding tools first and resources and prompts later, or never:

- [github/copilot-cli#1518](https://github.com/github/copilot-cli/issues/1518): Support MCP
  resources and prompts.
- [github/copilot-cli#1803](https://github.com/github/copilot-cli/issues/1803): tools return
  resource URIs the agent can't read, so it falls back to `web_fetch`, which fails.
- [openai/codex#5059](https://github.com/openai/codex/issues/5059): MCP prompts support (57
  upvotes).
- [aws/amazon-q-developer-cli#1462](https://github.com/aws/amazon-q-developer-cli/issues/1462):
  Add support for MCP resources.
- [LibreChat-AI/LibreChat#8210](https://github.com/LibreChat-AI/LibreChat/issues/8210):
  Support MCP Resources (LibreChat connects to most servers by URL).
- [crewAIInc/crewAI#10638](https://github.com/crewAIInc/crewAI/issues/10638): MCP resources
  and URI templates for `Agent(mcps=[...])`.
- [strands-agents/harness-sdk#151](https://github.com/strands-agents/harness-sdk/issues/151):
  prompts/resources for the Strands MCP client (closed as not planned).

## License

MIT
