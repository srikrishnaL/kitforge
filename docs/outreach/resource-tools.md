# mcp-resource-tools outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. Post only after
mcp-resource-tools 0.1.0 is on PyPI (https://pypi.org/project/mcp-resource-tools/). The issues
below were open on 2026-12-22; check again before posting and skip any where the client has
shipped resources or prompts support. Each offers a workaround until the client does it
natively.

## github/copilot-cli#1803 (Support MCP resources/read primitive)

https://github.com/github/copilot-cli/issues/1803

> Until Copilot CLI reads resources itself, a workaround for stdio servers:
> [mcp-resource-tools](https://github.com/srikrishnaL/kitforge/tree/main/packages/resource-tools)
> (MIT, no dependencies) sits in front of the server and adds `read_resource` and
> `list_resources` tools that call `resources/read` / `resources/list` on it. So when a tool
> returns `knowledge://domain/version/topic`, the agent can call `read_resource` with that URI
> instead of trying `web_fetch`.
>
> ```json
> "my-server": {
>   "type": "local",
>   "command": "mcp-resource-tools",
>   "args": ["proxy", "--", "node", "dist/index.js"],
>   "tools": ["*"]
> }
> ```
>
> (`pip install mcp-resource-tools` first.) Text comes back as text, PNG/JPEG/GIF/WebP as
> images.

## github/copilot-cli#1518 (Support MCP resources and prompts)

https://github.com/github/copilot-cli/issues/1518

> In the meantime, one way to get a server's resources and prompts in front of the model
> today: [mcp-resource-tools](https://github.com/srikrishnaL/kitforge/tree/main/packages/resource-tools)
> wraps a stdio server and adds four tools, `list_resources`, `read_resource`, `list_prompts`
> and `get_prompt`, answered by the server's own `resources/*` and `prompts/*` methods. Put
> `mcp-resource-tools proxy --` in front of the server command in `mcp-config.json`. It is not
> the native UX (no `@` attachments or slash prompts; the model fetches them as tool calls),
> but the content does reach the agent.

## openai/codex#5059 (MCP prompts support)

https://github.com/openai/codex/issues/5059

> This doesn't give you `/` prompt selection, but if the goal is letting Codex use a server's
> prompts at all: [mcp-resource-tools](https://github.com/srikrishnaL/kitforge/tree/main/packages/resource-tools)
> (MIT) wraps a stdio server and adds `list_prompts` and `get_prompt` tools, so you can say
> "use the server's review prompt for a.py" and Codex fetches the filled-in messages.
>
> ```toml
> [mcp_servers.docs]
> command = "mcp-resource-tools"
> args = ["proxy", "--only", "prompts", "--", "npx", "-y", "@acme/docs-server"]
> ```
