# askthru

MCP servers can ask the user a question in the middle of a tool call (elicitation): "Delete
these 40 files?", "Which account?", "Open this link to sign in". Many clients can't show those
questions, or say they can and then decline every one without asking (Claude Desktop's Code
tab, claude.ai, Codex, LibreChat and more), so the tool fails or acts on a refusal the user
never gave.

askthru is a proxy that sits in front of any MCP server, local (stdio) or remote (Streamable
HTTP), and passes those questions to the
user through the model: the question comes back as the tool's result, the model asks the user,
and sends the answer with an `askthru_answer` tool that the proxy adds. The answer is checked
against the server's form, handed to the server, and the tool's own result comes back. No
change to the server or the client, any language, both the session-based protocol
(`elicitation/create`) and 2026-07-28 (`input_required`).

```bash
pip install askthru
```

## Quick start

Put `askthru proxy --` in front of the server command in your client's config:

```json
{
  "mcpServers": {
    "billing": {
      "command": "askthru",
      "args": ["proxy", "--", "npx", "-y", "@acme/billing-mcp"]
    }
  }
}
```

Or with `uvx`, nothing to install first: `"command": "uvx", "args": ["askthru", "proxy", "--", ...]`.

## Remote servers

For a server you reach by URL, run `askthru http` with the server's URL and point the client at
the local address it prints:

```bash
pip install "askthru[http]"
askthru http https://mcp.example.com/mcp --port 8080 --always
# askthru: forwarding to https://mcp.example.com/mcp; point your client at http://127.0.0.1:8080/mcp
```

```json
{
  "mcpServers": {
    "billing": { "type": "http", "url": "http://127.0.0.1:8080/mcp" }
  }
}
```

Use `--always` when the client says it supports elicitation and then answers `cancel` without
showing anything (Claude Code with HTTP servers,
[anthropics/claude-code#116464](https://github.com/anthropics/claude-code/issues/116464);
Antigravity CLI 1.5.23,
[google-antigravity/antigravity-cli#2191](https://github.com/google-antigravity/antigravity-cli/issues/2191)).
Headers such as `Authorization` pass through, so tokens and OAuth sign-in work as before. All
the options of `proxy` work here too, plus `--host` (default `127.0.0.1`) and `--port`
(default 8080). From Python, `askthru.remote.AskThru(url, always=True)` is the same thing as an
ASGI app.

What the model sees when `signup` asks for an email and a plan:

```text
> signup {"name": "Ann"}
The tool signup is waiting for the user: the MCP server asked:
Which email and plan should Ann use?

Ask the user and wait for their reply; don't answer for them or guess. Then call askthru_answer
with question_id "q-3f9a1c", action "accept" and content with these fields:
- email (string, required): Where to send the receipt
- plan (one of "basic", "pro", optional, default "basic")
- seats (integer, at least 1, at most 50, optional, default 1)
If the user says no, use action "decline"; if they want to stop, "cancel". signup's own result
comes back from that call.

(the model asks; the user says "ann@example.com, Pro, 3 seats")

> askthru_answer {"question_id": "q-3f9a1c", "content": {"email": "ann@example.com", "plan": "Pro", "seats": "3"}}
signed up Ann <ann@example.com> on pro with 3 seats
```

An answer that doesn't fit the form (a missing required field, a value outside the choices, a
bad email) goes back to the model with what is wrong, and nothing reaches the server.
Values models tend to send loosely are fixed when the meaning is clear: `"3"` for 3, `"yes"`
for true, `"Pro"` for `"pro"` or the label the user saw, one pick for a one-item list.

A plain confirmation (a form with no fields) asks the model to get a yes or no; a URL question
(`mode: "url"`, used for sign-ins and payments) gives the user the link and waits for them to
say they are done.

Each step is reported on stderr (most clients show it in their MCP log):

```text
askthru: the client can't answer form or url elicitations; the model will relay them with askthru_answer
askthru: signup asked the user a question; passed it to the model as q-3f9a1c
askthru: signup: question q-3f9a1c answered (accept)
```

## How it works

* **Session-based servers (protocol 2025-06-18, 2025-11-25).** At `initialize` the proxy
  tells the server the client supports elicitation (form and URL), unless the client already
  said so. When the server sends `elicitation/create` during a tool call, that call is answered
  early, from the client's side, with the question; the server keeps waiting. The answer from
  `askthru_answer` is sent as the reply to the server's request, and the tool's result (or its
  next question) becomes the result of the `askthru_answer` call.
* **2026-07-28 servers.** Each request carries the client's capabilities; the proxy adds
  elicitation to `tools/call` and `tools/list`. When a tool returns `input_required` with
  elicitation requests, the model gets the questions (several at once, each with its own id).
  Once all are answered, the proxy calls the tool again with `inputResponses` and the
  server's `requestState`.
* **Clients that can show questions** are left alone, and get no extra tool. A client that
  supports form questions but not URL ones gets only the URL ones relayed.

## Options

`askthru proxy [options] -- <server command>` or `askthru http URL [--host H] [--port P] [options]`

| Option | Default | What it does |
| --- | --- | --- |
| `--always` | off | Relay every question through the model even when the client says it can show them. Use it for clients that advertise elicitation and then decline without asking (Claude Desktop's Code tab, `claude -p`). |
| `--expire SECONDS` | 600 | Answer `cancel` to a question nobody answered after this long, so the server stops waiting. `never` keeps it open. |
| `--keep N` | 100 | Answered questions to remember, so calling `askthru_answer` again with the same id returns the tool's result again (for clients that gave up waiting). |
| `--answer-tool NAME` | `askthru_answer` | Name of the added tool. If the server already has a tool with that name, the server's tool wins and the proxy says so. |
| `--quiet` | off | Don't report on stderr. |
| `--log FILE` | stderr | Append reports to FILE. |

From Python, `askthru.Bridge` holds the same logic as two message hooks (`to_server`,
`to_client`) for use in your own relay.

## Limits

* **The model relays the question, so the model could answer it.** The result tells it to ask
  the user and not to guess, and good models do, but nothing forces that. When a confirmation
  must come from a person (payments, deleting data, Google Workspace's data-protection
  prompts), prefer a client that shows elicitation natively, or keep the tool behind a
  client-side approval prompt as well.
* Only questions asked during a `tools/call` are relayed; the model has no way to answer
  others. A session-based question that arrives while no tool call is waiting gets `cancel`.
* If several tool calls run at the same time and a session-based server asks, the question is
  given to the oldest waiting call (the protocol doesn't say which call a question belongs to).
* The session-based server waits while the model asks the user. A server with its own short
  timeout for answers may give up first; `--expire` only bounds the proxy's side.
* After the answer, the `askthru_answer` call waits for the tool to finish. For slow tools,
  put [longcall](../longcall/) between askthru and the server.
* A 2026-07-28 `input_required` that also needs sampling or roots is passed to the client
  unchanged; only the client can answer those.
* Tools with an `outputSchema` get the question as an error result (with the same text), since
  a result without `structuredContent` would fail the client's check.
* `askthru http` speaks Streamable HTTP, not the older HTTP+SSE transport (put `askthru proxy`
  in front of `mcp-remote` for those). A question a server sends on its standalone GET stream
  instead of the tool call's own stream reaches the client unchanged; MCP SDKs send them on
  the call's stream.

## Why this exists

Elicitation is in the MCP spec, but many clients still can't show it, and servers that rely on
it break in them:

* [anthropics/claude-ai-mcp#153](https://github.com/anthropics/claude-ai-mcp/issues/153): elicitation support in claude.ai, Claude Desktop and Cowork (54 upvotes).
* [anthropics/claude-code#105334](https://github.com/anthropics/claude-code/issues/105334): the desktop app's Code tab declines elicitation requests without showing them, while advertising support.
* [anthropics/claude-code#116464](https://github.com/anthropics/claude-code/issues/116464): form questions from an HTTP server are never shown in the terminal and answered `cancel`.
* [google-antigravity/antigravity-cli#2191](https://github.com/google-antigravity/antigravity-cli/issues/2191): since 1.5.23, form questions from Streamable HTTP servers are cancelled about 100 ms after they are sent.
* [anthropics/claude-code#98256](https://github.com/anthropics/claude-code/issues/98256): capability declared but requests auto-declined in VS Code sessions (31 upvotes; closed as fixed on 2026-12-09).
* [LibreChat-AI/LibreChat#11526](https://github.com/LibreChat-AI/LibreChat/issues/11526) and [openai/codex#13405](https://github.com/openai/codex/issues/13405): requests for elicitation support.
* [openclaw/openclaw#205466](https://github.com/openclaw/openclaw/issues/205466): Google Workspace MCP servers strip Gmail content or refuse writes for clients without form elicitation.

## License

MIT
