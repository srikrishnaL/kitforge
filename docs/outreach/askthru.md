# askthru outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. Post only after askthru 0.1.0 is
on PyPI (https://pypi.org/project/askthru/). The issues below were open on 2026-12-11; check
again before posting, and skip any where the client already shipped elicitation. Each offers a
workaround until the client supports elicitation itself, not a replacement for it, and says
plainly that the model relays the question.

## openai/codex#13405 (Elicitation support, 9 upvotes)

https://github.com/openai/codex/issues/13405

> Until Codex shows elicitation itself, a workaround that needs no change to the server: I
> wrote [askthru](https://github.com/srikrishnaL/kitforge/tree/main/packages/askthru) (MIT, no
> dependencies), a stdio proxy that tells the server the client supports elicitation and passes
> each question to the user through the model. The question comes back as the tool's result,
> the model asks you, and sends your answer with an `askthru_answer` tool the proxy adds; the
> answer is checked against the server's form before it reaches the server.
>
> ```toml
> [mcp_servers.billing]
> command = "uvx"
> args = ["askthru", "proxy", "--", "npx", "-y", "@acme/billing-mcp"]
> ```
>
> It handles both `elicitation/create` (2025-11-25) and `input_required` (2026-07-28). One
> caveat: since the model relays the question, it could answer it itself; native support is
> still the real fix for confirmations that must come from a person.

## LibreChat-AI/LibreChat#11526 (Support for MCP Elicitation, 18 upvotes)

https://github.com/LibreChat-AI/LibreChat/issues/11526

> For anyone who needs elicitation-based servers working in LibreChat today: a stdio proxy
> I wrote, [askthru](https://github.com/srikrishnaL/kitforge/tree/main/packages/askthru) (MIT),
> answers the server's questions through the model. The server sees a client that supports
> elicitation; the question (with its fields) comes back to the chat as the tool result, the
> assistant asks the user, and sends the answer with an added `askthru_answer` tool.
>
> ```yaml
> mcpServers:
>   billing:
>     command: uvx
>     args: ["askthru", "proxy", "--", "npx", "-y", "@acme/billing-mcp"]
> ```
>
> It is a stopgap: a real form in the UI is better, because with the proxy the model could
> answer on the user's behalf.

## openclaw/openclaw#205466 (Google Workspace MCP strips Gmail content without form elicitation)

https://github.com/openclaw/openclaw/issues/205466

> Since you already bridge through `mcp-remote`, one workaround until the embedded client
> supports form elicitation: put [askthru](https://github.com/srikrishnaL/kitforge/tree/main/packages/askthru)
> (MIT) in front of it. It declares form and URL elicitation for the client, and relays each
> question Google's server asks (in 2026-07-28 `input_required` results) to the user through the
> model, then retries the call with the user's answer:
>
> ```json
> "gmail": {
>   "command": "uvx",
>   "args": ["askthru", "proxy", "--", "npx", "-y", "mcp-remote", "https://gmailmcp.googleapis.com/mcp/v1"]
> }
> ```
>
> I haven't tested it against Google's servers themselves (only SDK servers on both protocol
> versions), and the data-protection prompt then reaches the user through the model's reply
> rather than a dedicated dialog, so whether that satisfies your policy is your call.

## Added 2026-12-14 (askthru 0.2.0: `askthru http` for remote servers)

Post only after askthru 0.2.0 is on PyPI (https://pypi.org/project/askthru/0.2.0/). Status on
2026-12-14: claude-code#116464 open (0 comments), antigravity-cli#2191 open (2 comments).
anthropics/claude-code#98256 was closed as fixed on 2026-12-09, so nothing goes there.

### anthropics/claude-code#116464 (form elicitation from an HTTP server answered cancel)

https://github.com/anthropics/claude-code/issues/116464

> Until this is fixed, a workaround that needs no change to the server: I wrote
> [askthru](https://github.com/srikrishnaL/kitforge/tree/main/packages/askthru) (MIT), a proxy
> that relays the server's question through the model instead of a dialog. For an HTTP server:
>
> ```bash
> pip install "askthru[http]"
> askthru http http://127.0.0.1:<port>/mcp --port 8080 --always
> ```
>
> and point `.mcp.json` at `http://127.0.0.1:8080/mcp`. With `--always`, Claude Code's own
> elicitation handling is bypassed: the question (with its fields) comes back as the tool's
> result, Claude asks you in the chat, and sends your answer with an added `askthru_answer`
> tool. The answer is checked against the form before it reaches the server. Caveat for a
> typed hard-delete confirmation like yours: the model relays it, so in principle it could
> answer itself; a real dialog is still the right fix.

### google-antigravity/antigravity-cli#2191 (1.5.23 cancels form elicitation at once)

https://github.com/google-antigravity/antigravity-cli/issues/2191

> A stopgap while 1.5.23 cancels these: put
> [askthru](https://github.com/srikrishnaL/kitforge/tree/main/packages/askthru) (MIT) between
> `agy` and the Streamable HTTP server:
>
> ```bash
> pip install "askthru[http]"
> askthru http https://your-server.example/mcp --port 8080 --always
> ```
>
> and set `serverUrl` to `http://127.0.0.1:8080/mcp`. The proxy answers `elicitation/create`
> itself: the question comes back to the agent as the tool's result, the agent asks you, and
> your answer goes to the server through an added `askthru_answer` tool, so the form never
> depends on `agy`'s handler. It relays through the model rather than showing a modal, so
> treat it as a workaround for lab use, not a replacement for the fix.
