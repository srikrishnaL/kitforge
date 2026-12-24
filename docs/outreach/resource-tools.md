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

## LibreChat-AI/LibreChat#8210 (Support MCP Resources)

https://github.com/LibreChat-AI/LibreChat/issues/8210

Post only after mcp-resource-tools 0.2.0 is on PyPI (it adds the `http` mode used here).
Open on 2026-12-24 (5 upvotes).

> Until LibreChat reads resources itself, a workaround that also works for servers you add by
> URL: [mcp-resource-tools](https://github.com/srikrishnaL/kitforge/tree/main/packages/resource-tools)
> (MIT) runs a small local proxy in front of the server and adds `list_resources`,
> `read_resource`, `list_prompts` and `get_prompt` tools, answered with the server's own
> `resources/*` and `prompts/*` methods (sent with LibreChat's headers, so the same session
> and auth).
>
> ```bash
> pip install "mcp-resource-tools[http]"
> mcp-resource-tools http https://mcp.example.com/mcp --port 8080 --host 0.0.0.0
> ```
>
> ```yaml
> mcpServers:
>   docs:
>     type: streamable-http
>     url: http://host.docker.internal:8080/mcp
> ```
>
> For stdio servers, put `mcp-resource-tools proxy --` in front of the command instead.

## crewAIInc/crewAI#10638 (MCP Resources and URI templates for MCPClient)

https://github.com/crewAIInc/crewAI/issues/10638

Post only after 0.2.0 is on PyPI. Open on 2026-12-24 (new, no replies). Keep it short: the
issue proposes a native design, so offer this only as a stopgap.

> A stopgap until this lands: [mcp-resource-tools](https://github.com/srikrishnaL/kitforge/tree/main/packages/resource-tools)
> exposes a server's resources and URI templates as plain tools (`list_resources`,
> `read_resource`), so `Agent(mcps=[...])` can use them with today's tool support. For a URL
> server, run `mcp-resource-tools http https://mcp.example.com/mcp --port 8080` and give the
> agent `http://127.0.0.1:8080/mcp`; for stdio, `mcp-resource-tools proxy -- <command>`.
