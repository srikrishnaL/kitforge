# briefed outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. All issues below were open on
2026-12-02 (claude-code#43474, linked from the README, was closed as completed on 2026-10-07,
so there is no draft for it). The two `briefed http` drafts at the end need briefed 0.2.0 on
PyPI first. Check again before posting, and don't post where the client already shipped
support for `instructions`. Each offers a workaround until the client reads the field, not a
replacement for fixing it.

## anthropics/claude-ai-mcp#93 (claude.ai drops server instructions, 31 upvotes)

https://github.com/anthropics/claude-ai-mcp/issues/93

> A workaround for server authors until this lands: I wrote
> [briefed](https://github.com/srikrishnaL/kitforge/tree/main/packages/briefed) (MIT, no
> dependencies), ASGI middleware that moves your `instructions` into the tool list, the one
> thing every client shows the model. It adds a read-only `server_instructions` tool that
> returns the full text (tool results aren't cut the way descriptions are) and a one-line
> "call it first" hint on each tool:
>
> ```python
> from briefed.asgi import Briefed
> app = Briefed(mcp.streamable_http_app(), INSTRUCTIONS)
> ```
>
> `pip install briefed`. It rewrites both JSON and SSE responses and leaves everything else
> alone. Clients that already read `instructions` still get them.

## kirodotdev/Kiro#11096 (support the instructions field)

https://github.com/kirodotdev/Kiro/issues/11096

> Until Kiro reads `instructions`, users can wrap a stdio server so its instructions reach the
> agent through the tool list:
> `"command": "uvx", "args": ["briefed", "proxy", "--", "<server command>"]`
> ([briefed](https://github.com/srikrishnaL/kitforge/tree/main/packages/briefed), MIT). The
> proxy adds a `server_instructions` tool that returns them, and answers it itself.
> `briefed show -- <server command>` prints what a server sends, to check there is anything to
> miss. For a remote server, `briefed http https://mcp.example.com/mcp --port 8080` (after
> `pip install "briefed[http]"`) does the same as a local proxy; point Kiro at
> `http://127.0.0.1:8080/mcp`. (I wrote it after seeing this gap in several clients.)

## google/adk-python#7696 (McpToolset: opt-in support for server instructions)

https://github.com/google/adk-python/issues/7696

> For anyone who needs this before an opt-in ships: running the server behind
> `briefed proxy -- <server command>`
> ([briefed](https://github.com/srikrishnaL/kitforge/tree/main/packages/briefed),
> `pip install briefed`) makes the instructions show up as a `server_instructions` tool, so
> `McpToolset` passes them to the model with no ADK changes. `--mode inline` puts them at the
> top of the first tool's description instead, if you'd rather avoid the extra call.

## google-gemini/gemini-cli#30522 (instructions never reach the model in interactive sessions)

https://github.com/google-gemini/gemini-cli/issues/30522 (opened 2026-11-29, post after
briefed 0.2.0 is on PyPI)

> Thanks for the trace. Until the startup ordering is fixed, a workaround that doesn't depend
> on when the client reads `instructions`: deliver them through the tool list, which (as you note) is
> registered even when the instructions are lost.
> [briefed](https://github.com/srikrishnaL/kitforge/tree/main/packages/briefed) (MIT) adds a
> read-only `server_instructions` tool that returns them, plus a one-line "call it first" hint
> on each tool. For a stdio server: `"command": "uvx", "args": ["briefed", "proxy", "--",
> "<server command>"]`. For an `httpUrl` server: run
> `briefed http https://mcp.example.com/mcp --port 8080` and set `"httpUrl":
> "http://127.0.0.1:8080/mcp"`.

## google-antigravity/antigravity-cli#2005 (instructions.md is never read)

https://github.com/google-antigravity/antigravity-cli/issues/2005 (opened 2026-11-29, post
after briefed 0.2.0 is on PyPI)

> Nice measurement. A workaround while this is open: put the instructions where the agent
> already looks, in the tool list.
> [briefed](https://github.com/srikrishnaL/kitforge/tree/main/packages/briefed) (MIT) wraps a
> server and adds a `server_instructions` tool that returns its `initialize.instructions`, with
> a "call this first" line on each tool description (`--mode inline` puts the text at the top of
> the first tool's description instead). stdio: `briefed proxy -- <server command>`; remote:
> `briefed http <url> --port 8080` and point `mcp_config.json` at
> `http://127.0.0.1:8080/mcp`. Servers without instructions are left unchanged, so nothing
> points at a missing file.
