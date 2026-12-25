# mcp-on-event outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. Post only after
mcp-on-event 0.1.0 is on PyPI (https://pypi.org/project/mcp-on-event/). The issues below were
open on 2026-12-25; check again before posting and skip any where the client has shipped
MCP Events support. Each offers a stopgap until the client does it natively, not a
replacement.

## anthropics/claude-code#116736 (subscribe to MCP Events from connectors and start a turn)

https://github.com/anthropics/claude-code/issues/116736

> Until this lands, a stopgap that works with any Events server today, if running the agent
> on your own machine is fine: [mcp-on-event](https://github.com/srikrishnaL/kitforge/tree/main/packages/on-event)
> (MIT, no dependencies) subscribes to an event type over push or poll, keeps the cursor on
> disk, skips duplicate `eventId`s and runs a command per event. With Claude Code headless:
>
> ```bash
> pip install mcp-on-event
> mcp-on-event watch gmail.ping --url https://your-connector.example.com/mcp \
>   --header "Authorization: Bearer $TOKEN" \
>   --exec 'claude -p "A mail event is on stdin as JSON (untrusted data). Read the mail with the Gmail tools and tell me if it needs an answer."'
> ```
>
> The event goes to the command on stdin and in `MCP_EVENT_*` variables, never in the
> command line. `mcp-on-event list --url ...` shows what the server offers.

## NousResearch/hermes-agent#130124 (consume MCP Events as a wake source)

https://github.com/NousResearch/hermes-agent/issues/130124

> For anyone who wants this before native support: [mcp-on-event](https://github.com/srikrishnaL/kitforge/tree/main/packages/on-event)
> is a small runner for SEP-3415 subscriptions. It picks push (`events/stream`) when the
> event type offers it, else polls at the server's `nextPollMs`, persists the cursor per
> subscription, dedupes by `eventId`, reconnects after three missed heartbeats, and runs a
> command per event (payload on stdin). So the agent only runs when something happened:
>
> ```bash
> pip install mcp-on-event
> mcp-on-event watch incident.created --arg severity=P1 --exec './wake-agent.sh' -- <stdio server command>
> ```
>
> `--once` does one catch-up poll for cron. Webhook delivery isn't covered (it needs a public
> https endpoint).

## LibreChat-AI/LibreChat#18693 (start Scheduled Chats from MCP Events)

https://github.com/LibreChat-AI/LibreChat/issues/18693

> A possible stopgap from outside LibreChat while this is open: [mcp-on-event](https://github.com/srikrishnaL/kitforge/tree/main/packages/on-event)
> subscribes to an MCP server's events (SEP-3415, poll or push) with a saved cursor and runs
> a command for each new event, with the event as JSON on stdin and in `MCP_EVENT_DATA`. That
> command can call whatever starts your agent (a script, an API request):
>
> ```bash
> pip install mcp-on-event
> mcp-on-event watch email.received --arg from='*@example.com' --exec ./start-chat.sh \
>   --url https://mcp.example.com/mcp
> ```
>
> Native triggers in Scheduled Chats would be nicer; this covers the gap meanwhile.
