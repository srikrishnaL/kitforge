# allpages

MCP servers with many tools (gateways and aggregators most of all) split `tools/list` into pages
with `nextCursor`, but Codex, the claude.ai web client and many other MCP clients read only the
first page. Every tool after it is silently missing and can't be called.

allpages is a proxy that sits in front of any MCP server, local (stdio) or remote (Streamable
HTTP), follows `nextCursor` itself and hands the client one reply with every tool, prompt,
resource and resource template. No change to the server or the client, and no dependencies for
stdio.

```bash
pip install mcp-allpages
```

## Quick start

Find out whether your server pages its lists, and what your client is missing:

```console
$ allpages check -- npx -y @acme/gateway
server: acme-gateway 2.4.0
tools/list: 3 pages (50 + 50 + 37 = 137 tools). Clients that ignore nextCursor see only 50.
prompts/list: 1 page, 4 prompts
allpages proxy will join the pages for your client.
```

Then put `allpages proxy --` in front of the server command in your client's config:

```json
{
  "mcpServers": {
    "gateway": {
      "command": "allpages",
      "args": ["proxy", "--", "npx", "-y", "@acme/gateway"]
    }
  }
}
```

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.gateway]
command = "allpages"
args = ["proxy", "--", "npx", "-y", "@acme/gateway"]
```

Or with `uvx`, nothing to install first: `"command": "uvx", "args": ["--from", "mcp-allpages",
"allpages", "proxy", "--", ...]`.

The client now gets all 137 tools in one `tools/list` reply, and each join is reported on stderr
(most clients show it in their MCP log):

```text
allpages: tools/list: joined 3 pages, 137 tools
```

A server that doesn't paginate is passed through byte for byte.

## Remote servers and agent platforms

For a server you reach by URL, run `allpages http` and give your client (or an agent platform
such as Onyx, AutoGPT, RAGFlow or Langflow that connects by URL) the local URL instead:

```console
$ pip install "mcp-allpages[http]"
$ allpages http https://mcp.example.com/mcp --port 8080
allpages: forwarding to https://mcp.example.com/mcp; point your client at http://127.0.0.1:8080/mcp
```

Every request, header and response is forwarded as is (sessions, `Authorization` and OAuth
included). List requests with a `nextCursor` reply are followed with the client's own headers,
and the joined reply comes back as JSON or as an SSE stream, whichever the server used. Use
`--host 0.0.0.0` when the platform runs in another container.

## What it does

- Follows `nextCursor` for `tools/list`, `prompts/list`, `resources/list` and
  `resources/templates/list`, and returns one reply with every item and no `nextCursor`. Other
  fields of the first page's result (`_meta`, `resultType`, ...) are kept.
- Drops an item the server repeats on two pages (same tool or prompt name, resource URI or URI
  template).
- Stops at a cursor the server already sent (a loop) or at `--max-pages`, and then still answers
  with the pages it has. At `--max-pages` the reply keeps the `nextCursor`, so a client that does
  paginate can go on.
- If a later page fails, the client gets the pages so far, with the failed cursor as
  `nextCursor`, and the error is reported on stderr. An error on the first page is passed on as is.
- Follow-up requests carry the client's own params (including `_meta`, so 2026-07-28 protocol
  versions keep working) but not its `progressToken`.
- A `notifications/cancelled` from the client cancels the page the server is working on, and the
  late reply never reaches the client.
- Everything else (tool calls, notifications, `list_changed`, server requests) passes through
  untouched, and other requests keep flowing while pages are being fetched.

## Options

`allpages proxy [options] -- <server command>`

- `--max-pages N`: most pages to follow for one request (default 100).
- `--only METHOD`: follow pages only for this list method; repeat it for more (default: all four).
- `--quiet`: don't report on stderr.
- `--log FILE`: append reports to FILE instead of stderr.

`allpages http URL [--port N] [--host ADDR] [--timeout SECONDS] [proxy options]` takes the same
`--max-pages`, `--only`, `--quiet` and `--log` options. `--port` defaults to 8080, `--host` to
127.0.0.1, and `--timeout` (seconds to wait for an upstream response) to no limit.

`allpages check [--timeout SECONDS] [--json] -- <server command>` prints the items on each page
of every list the server announces. Exit code 0: nothing is paginated; 1: something is (use the
proxy); 2: the check failed (the server didn't start or answer).

## Python

The rewriting is a small class you can put in your own relay or gateway:

```python
from allpages import Pager

pager = Pager(send_to_server, max_pages=100)
# For each message from the client:  msg, replies = pager.to_server(msg)
# For each message from the server:  msg, replies = pager.to_client(msg)
# A message of None means "don't pass this one on".
```

For a Streamable HTTP server in Python, wrap its ASGI app instead (no extra dependencies):

```python
from allpages.remote import AllPages

app = AllPages(mcp.streamable_http_app(), max_pages=100)
```

## Limits

- Clients that only connect to public URLs from the cloud, such as the claude.ai web client,
  can't reach a proxy on your machine.
- `allpages http` waits for the whole first-page response before answering, so progress
  notifications sent during a list request arrive together with the reply. `allpages check`
  takes a stdio command; for a remote server use
  `allpages check -- npx -y mcp-remote https://mcp.example.com/mcp`.
- The client gets every tool. If it has a cap of its own (Cowork stops at 256 tools, VS Code
  BYOK models at 128), tools past the cap are still dropped by the client.
- A server whose tool list is very large makes one big reply; that is what the client asked for.
- JSON-RPC batches (2025-03-26 only) are passed through without joining pages.

## Why this exists

Clients keep shipping without `nextCursor` support, and each report is closed by fixing one client:

- [openai/codex#28858](https://github.com/openai/codex/issues/28858): Codex does not follow
  `tools/list` pagination (open, 11 upvotes).
- [anthropics/claude-ai-mcp#87](https://github.com/anthropics/claude-ai-mcp/issues/87): the
  claude.ai web client does not follow `nextCursor`.
- [Palm1r/llmqore#51](https://github.com/Palm1r/llmqore/issues/51): MCP client ignores
  pagination in list calls (opened 2026-12-06).
- Agent platforms that import tools from MCP servers by URL, all opened in December 2026:
  [onyx#19316](https://github.com/onyx-dot-app/onyx/issues/19316),
  [AutoGPT#18047](https://github.com/Significant-Gravitas/AutoGPT/issues/18047),
  [ragflow#23520](https://github.com/infiniflow/ragflow/issues/23520),
  [langflow#17015](https://github.com/langflow-ai/langflow/issues/17015).
- Fixed after reports: [Kiro#5972](https://github.com/kirodotdev/Kiro/issues/5972),
  [Claude Code#24785](https://github.com/anthropics/claude-code/issues/24785),
  [Claude Desktop#66537](https://github.com/anthropics/claude-code/issues/66537),
  [dify#43841](https://github.com/langgenius/dify/issues/43841),
  [agenta#6892](https://github.com/Agenta-AI/agenta/issues/6892).

The official MCP Python SDK's `ClientSession.list_tools()` also returns only the page it asked
for, so every app built on it has to loop itself.

## License

MIT
