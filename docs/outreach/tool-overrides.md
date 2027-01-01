# mcp-tool-overrides outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. All three issues were open on
2027-01-01; check again before posting, and skip any where the client shipped the feature.
Post only after mcp-tool-overrides 0.1.0 is on PyPI. Each offers a workaround that works
today in any client, not a replacement for the built-in setting.

## openai/codex#52730 (local overrides of MCP tool descriptions and names)

https://github.com/openai/codex/issues/52730

> Until Codex has this built in, a workaround that works now: I wrote
> [mcp-tool-overrides](https://github.com/srikrishnaL/kitforge/tree/main/packages/tool-overrides)
> (MIT, no dependencies), a stdio proxy you put in front of the server's command. It renames
> tools, replaces or appends to descriptions, edits parameter descriptions, and can hide tools
> or pin argument values. In `~/.codex/config.toml`:
>
> ```toml
> [mcp_servers.github]
> command = "uvx"
> args = ["mcp-tool-overrides", "proxy", "--rules", "/path/to/github-rules.json",
>         "--", "npx", "-y", "@modelcontextprotocol/server-github"]
> ```
>
> with rules such as
> `{"tools": {"search_issues": {"name": "find_issues", "description": "..."}}}`.
> `mcp-tool-overrides list --rules ... -- <server command>` prints what the model will see
> before you switch.

## RooCodeInc/Roo-Code#11738 (override the tool descriptions MCP services provide)

https://github.com/RooCodeInc/Roo-Code/issues/11738

> In case it helps while this is open: [mcp-tool-overrides](https://github.com/srikrishnaL/kitforge/tree/main/packages/tool-overrides)
> is a small stdio proxy (Python, MIT, no dependencies) that rewrites an MCP server's tool
> descriptions before Roo sees them, so it works with the current release:
>
> ```json
> "github": {
>   "command": "uvx",
>   "args": ["mcp-tool-overrides", "proxy",
>            "--describe", "search_code=Search code in the acme org only. Prefer exact symbols.",
>            "--append", "create_pull_request=Always open as a draft.",
>            "--", "npx", "-y", "@modelcontextprotocol/server-github"]
> }
> ```
>
> `--max-description 800` also shortens overly long server descriptions, and
> `--fix TOOL.ARG=VALUE` pins an argument so the model never has to guess it.

## microsoft/vscode#341962 (enable or disable individual MCP tools in the Copilot harness)

https://github.com/microsoft/vscode/issues/341962

> A workaround until the Customizations view has per-tool switches:
> [mcp-tool-overrides](https://github.com/srikrishnaL/kitforge/tree/main/packages/tool-overrides)
> hides tools by name or glob in front of any stdio server, so they never reach the harness
> (and calls to them are refused). In `.vscode/mcp.json`:
>
> ```json
> "servers": {
>   "github": {
>     "command": "uvx",
>     "args": ["mcp-tool-overrides", "proxy", "--hide", "delete_*", "--hide", "*_workflow*",
>              "--", "npx", "-y", "@modelcontextprotocol/server-github"]
>   }
> }
> ```
>
> `--read-only` keeps only tools annotated `readOnlyHint: true`. For remote servers, put
> `npx -y mcp-remote <url>` after the `--`.

Check each client's current config format and the server's real tool names before posting.
