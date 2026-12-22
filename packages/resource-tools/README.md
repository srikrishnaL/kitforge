# mcp-resource-tools

Many MCP clients only call tools (GitHub Copilot CLI, agent frameworks, chat platforms), so an
MCP server's resources and prompts never reach the model: its docs, schemas and files stay
unread, and a `resource_link` URI that one of its tools returns is a dead end.
`mcp-resource-tools` runs in front of the server and adds `list_resources`, `read_resource`,
`list_prompts` and `get_prompt` tools that fetch them from the server, so any tool-calling
client can use them.

```bash
pip install mcp-resource-tools
```

Python 3.9+, no dependencies. Works with stdio servers written in any language.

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
(other binary content is described, not dumped). `get_prompt` returns the prompt's messages as
text, each under its role (`[user]`, `[assistant]`), with embedded resources inlined.

On stderr (or the `--log` file) the proxy says what it added:

```
mcp-resource-tools: adding list_resources, read_resource, list_prompts, get_prompt for the server's prompts and resources
```

## Options

```
mcp-resource-tools proxy [--only resources|prompts] [--prefix TEXT] [--quiet] [--log FILE] -- <server command>
```

- `--only resources` or `--only prompts`: add only that pair of tools (repeatable; default both).
- `--prefix TEXT`: put TEXT in front of each added name, e.g. `--prefix docs_` gives
  `docs_read_resource`. Use it when the server already has a tool called `read_resource` (the
  server's own tool always wins, and the proxy says so), or to tell several proxied servers
  apart in a client that doesn't namespace tools.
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

- stdio servers only for now. For a remote (Streamable HTTP) server, start it through a local
  stdio bridge such as `mcp-remote`.
- Resource subscriptions (`resources/subscribe`) are not offered as tools.
- Results are not trimmed. For very large resources, put
  [toolcap](https://github.com/srikrishnaL/kitforge/tree/main/packages/toolcap) in front as well.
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
- [strands-agents/harness-sdk#151](https://github.com/strands-agents/harness-sdk/issues/151):
  prompts/resources for the Strands MCP client (closed as not planned).

## License

MIT
