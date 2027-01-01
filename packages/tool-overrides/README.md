# mcp-tool-overrides

MCP servers decide the tool names, descriptions and parameters your model sees, and most
clients give you no way to change them: you can't hide the tools you never want called,
fix a vague description, shorten a 300,000-character one, or stop the model guessing the
repository every time. `mcp-tool-overrides` sits between any client and any stdio MCP server
and applies your own overrides, without forking or changing the server.

## Install

```bash
pip install mcp-tool-overrides
```

No dependencies. Python 3.9+.

## Use it

Put `mcp-tool-overrides proxy ... --` in front of the server's command in your client's config:

```json
{
  "mcpServers": {
    "github": {
      "command": "uvx",
      "args": ["mcp-tool-overrides", "proxy",
               "--hide", "delete_*",
               "--fix", "create_issue.owner=acme", "--fix", "create_issue.repo=web",
               "--append", "create_issue=Only for the acme/web repository.",
               "--", "npx", "-y", "@acme/github-mcp"]
    }
  }
}
```

The model now sees no `delete_*` tools, and `create_issue` asks only for the title and body:
`owner` and `repo` are gone from its schema and the proxy always sends `acme` and `web`.

Check what the model will get before you change your config:

```console
$ mcp-tool-overrides list --hide 'delete_*' --max-description 300 -- npx -y @acme/github-mcp
  search_issues  description 2399 -> 240 chars
  create_issue   unchanged
  -              hidden (delete_repo)
  -              hidden (delete_branch)
  get_me         unchanged
3 of 5 tools shown; tool definitions about 881 -> 248 tokens
```

`list --json` prints the exact tool list the client will receive.

## Flags

| Flag | What it does |
| --- | --- |
| `--hide GLOB` | Hide tools whose server name matches (`delete_*`). Calls to them are refused with `-32602 Unknown tool` and never reach the server. |
| `--only GLOB` | Show only matching tools. `--hide` wins over `--only`. |
| `--read-only` | Show only tools annotated `readOnlyHint: true`; refuse calls to anything else. |
| `--rename OLD=NEW` | Show a tool under another name. Calls are mapped back. |
| `--prefix TEXT` | Put `TEXT` in front of every name (`gh_`), so two servers' tools don't clash. `--rename` wins. |
| `--describe TOOL=TEXT` | Replace a description. |
| `--append TOOL=TEXT` | Add a sentence to a description ("Use at most 20 results."). |
| `--max-description CHARS` | Shorten server descriptions longer than CHARS, at a sentence end. |
| `--fix TOOL.ARG=VALUE` | Always send `ARG=VALUE` and remove `ARG` from the schema, so the model can't set or change it. |
| `--default TOOL.ARG=VALUE` | Send `VALUE` when the model leaves `ARG` out (or sends `null`); `ARG` stays, optional, with `default` in the schema. |
| `--rules FILE` | Read rules from a JSON file; flags are added on top. |
| `--quiet`, `--log FILE` | Don't report changes on stderr, or write them to a file. |

`TOOL` in `--describe`, `--append`, `--fix` and `--default` may be a glob (`'*'`, `'search_*'`).
`VALUE` is JSON when it parses (`20`, `true`, `["bug"]`, `"007"`), otherwise plain text.

## Rules file

For more than a few flags, or to change parameter descriptions and annotations, use a file:

```json
{
  "hide": ["delete_*", "admin_*"],
  "max_description": 1200,
  "tools": {
    "search_issues": {
      "name": "find_issues",
      "description": "Search issues in acme/web. Returns at most 20.",
      "params": {"query": {"description": "GitHub search syntax, e.g. is:open label:bug"}},
      "fixed": {"owner": "acme", "repo": "web"},
      "defaults": {"per_page": 20}
    },
    "create_*": {"annotations": {"destructiveHint": false}},
    "*": {"append": "Ask the user before changing anything."}
  }
}
```

```bash
mcp-tool-overrides proxy --rules github-rules.json -- npx -y @acme/github-mcp
```

Top-level keys: `hide`, `only`, `prefix`, `max_description`, `read_only`, `tools`. Each
`tools` entry is keyed by the server's tool name or a glob and can set:

- `name` (exact names only), `title`, `description`, `append`, `hide: true`
- `annotations`: merged into the tool's annotations; `null` removes one
- `params`: merged into each parameter's schema; `null` removes a key, or the whole
  parameter (`"owner": null`)
- `fixed` and `defaults`: as the flags

Glob rules apply first, in file order, then the rule for the exact name. Mistakes (an
unknown key, a glob with `name`, two tools renamed to the same name) stop the proxy with a
message saying which key is wrong, instead of starting with rules you didn't mean.

## In Python

```python
from mcp_tool_overrides import Overrides

rules = Overrides(hide=["delete_*"], tools={"create_issue": {"fixed": {"repo": "web"}}})
tools = rules.tools(server_tools)                 # what the model should see
params, notes = rules.call({"name": "create_issue", "arguments": {"title": "Bug"}})
# params == {"name": "create_issue", "arguments": {"title": "Bug", "repo": "web"}}
```

## Limits

- stdio servers only. For a remote server, put `mcp-remote` after the `--`:
  `mcp-tool-overrides proxy --hide 'delete_*' -- npx -y mcp-remote https://mcp.example.com/mcp`.
- Hiding a tool is not a security boundary against the server itself, only against the model
  calling it through this client.
- `--read-only` trusts the server's `readOnlyHint` annotations (you can set them per tool
  with `annotations` in a rules file). A tool the client calls before it has listed the
  tools is refused in this mode.
- Fixed arguments are removed from `inputSchema` only where the server declares them under
  `properties`; schemas built with `$ref` or `allOf` keep them.
- Names must be 1-128 letters, digits, `_ - . /`. Some clients allow fewer (OpenAI: 64,
  no `.` or `/`); `schemashim proxy --max-name-length` handles that.
- Prompts and resources are passed through unchanged.

## Why this exists

People keep asking their clients for this, one client at a time:

- [openai/codex#52730](https://github.com/openai/codex/issues/52730): allow local overrides
  of MCP tool descriptions and names.
- [RooCodeInc/Roo-Code#11738](https://github.com/RooCodeInc/Roo-Code/issues/11738): option to
  override the tool descriptions MCP servers provide.
- [microsoft/vscode#341962](https://github.com/microsoft/vscode/issues/341962): enable or
  disable individual MCP server tools in the Copilot harness.
- [Zoo-Code-Org/Zoo-Code#573](https://github.com/Zoo-Code-Org/Zoo-Code/issues/573):
  override-able MCP tool descriptions per server.

Servers keep shipping tool descriptions long enough to break clients (a search tool over
300,000 characters in
[googleads/google-ads-mcp#15](https://github.com/googleads/google-ads-mcp/issues/15)), and
agents fail with "Prompt is too long" when many MCP tools are connected
([anthropics/claude-code#38928](https://github.com/anthropics/claude-code/issues/38928)).
This proxy gives every client the same overrides today.

## License

MIT
