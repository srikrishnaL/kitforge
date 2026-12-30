# mcp-outputguard

MCP clients check every tool result against the `outputSchema` they cached from `tools/list`,
and throw `MCP error -32602: Structured content does not match the tool's output schema` when
a server adds a field to a closed schema, drops a required one, sends a date that isn't quite
`date-time` or puts an error object in an `isError` result, often after the call already
worked on the server. `mcp-outputguard` sits between the client and any MCP server, relaxes the
schemas the client caches and repairs each result to match, so these calls stop failing.

## Install

```bash
pip install mcp-outputguard
```

No dependencies (the `http` extra adds httpx and uvicorn). Python 3.9+.

## Use it

Put `mcp-outputguard proxy --` in front of the server's command in your client's config:

```json
{
  "mcpServers": {
    "orders": {
      "command": "uvx",
      "args": ["mcp-outputguard", "proxy", "--", "npx", "-y", "@acme/orders-mcp"]
    }
  }
}
```

### Remote (Streamable HTTP) servers

For a server you reach by URL (a hosted MCP server, a gateway, an n8n or WooCommerce
instance), run the local HTTP proxy and point the client or agent platform at it instead:

```bash
pip install "mcp-outputguard[http]"
mcp-outputguard http https://mcp.example.com/mcp --port 8080
# mcp-outputguard: forwarding to https://mcp.example.com/mcp; point your client at http://127.0.0.1:8080/mcp
```

Headers such as `Authorization` and `Mcp-Session-Id` are passed through, so sign-in works as
before. JSON and SSE replies both work, and progress events are not held back. The schemas
each session got are kept apart per `Mcp-Session-Id`. Use `--host 0.0.0.0` to serve other
machines (put it behind your own TLS and auth).

To guard your own Python server, wrap its ASGI app:

```python
from mcp_outputguard.remote import OutputGuard

app = OutputGuard(mcp.streamable_http_app())  # FastMCP / MCPServer
```

For clients that only start stdio servers, `proxy` also works in front of `mcp-remote`:
`mcp-outputguard proxy -- npx -y mcp-remote https://mcp.example.com/mcp`.

Each rewrite is reported on stderr (`--log FILE` to write it to a file, `--quiet` for none):

```
mcp-outputguard: relaxed the output schema of 12 tools
mcp-outputguard: specify_run_command: isError result: removed structuredContent, its JSON is now a text block
mcp-outputguard: stats: structuredContent: left out /count (/count must be integer or null, got string); full JSON kept as a text block
```

## What it changes

In `tools/list`, each `outputSchema` is relaxed (`--schemas relax`, the default):

| Strict schema says | Relaxed schema says | Fixes |
| --- | --- | --- |
| `additionalProperties: false` | extra fields are fine | `must NOT have additional properties` after the server added a field |
| `required: [...]` | missing fields are fine | `must have required property 'explanation'` after the server dropped one |
| `"type": "integer"` | `"type": ["integer", "null"]` (skip with `--no-null`) | `must be integer` for `null` values |
| `format: "date-time"` (`uri`, `email`...) | no format | `must match format "date-time"` |
| `oneOf` | `anyOf` | values that match two branches |

Types, enums and ranges stay, so the schema still tells the model what the data is. Because the
client caches the relaxed schema, a server that changes its output later doesn't break clients
that never list tools again.

In `tools/call` results, against the schema the client got:

- **Error results** (`isError: true`) lose `structuredContent`, and its JSON becomes a text block.
  TypeScript SDK 1.x clients check error results against the success schema, so the model never
  sees the error code or message, only `-32602`.
- **Missing `structuredContent`** (`has an output schema but did not return structured content`)
  is filled in from the result's JSON text block, or `{}` when there is none.
- **Values that still don't fit** (a number sent as a string, say) are left out of
  `structuredContent`, and the complete JSON is added as a text block, so the model still sees
  everything. A whole array is left out when one of its items doesn't fit.

`--schemas strip` removes output schemas instead, so clients check nothing (`structuredContent`
is still passed on). `--schemas keep` lists them unchanged and only repairs results.

## Check a result in CI

```bash
mcp-outputguard check schema.json result.json
```

`schema.json` is the output schema, the tool from `tools/list`, or the whole `tools/list`
result (with `--tool NAME`); `result.json` is the `tools/call` result or just its
`structuredContent` (default: stdin). Every mismatch a strict client would report goes to
stderr, the repaired result to stdout, and the exit code is 2 when there was a mismatch:

```console
$ echo '{"changes": {"status": "resolved", "priority": "high"}}' | mcp-outputguard check schema.json
/changes must NOT have additional properties ('priority')
```

`mcp-outputguard relax schema.json` prints the relaxed schema.

## In Python

```python
from mcp_outputguard import guard, problems, relax

schema = {"type": "object", "additionalProperties": False,
          "properties": {"orderId": {"type": "string"}}}
problems({"orderId": "o-1", "total": 12.5}, schema)
# ["(root) must NOT have additional properties ('total')"]

loose = relax(schema)
guard({"content": [], "structuredContent": {"orderId": 7}}, loose).result
# {'content': [{'type': 'text', 'text': '{"orderId": 7}'}], 'structuredContent': {}}
```

## Limits

- The schema checks are a JSON Schema subset (types, enums, `const`, ranges, lengths,
  `pattern`, common formats, `properties`, `patternProperties`, `additionalProperties`, `items`,
  `prefixItems`, `allOf`/`anyOf`/`oneOf`, local `$ref`). `not`, `if`/`then`/`else` and
  `propertyNames` are dropped by `relax` and not checked.
- It can't help a client that cached a strict schema before you added the proxy: restart or
  reconnect the server once.
- Leaving values out of `structuredContent` hides them from clients that only read
  `structuredContent`; they are still in the text block.
- It is a workaround: the real fix is the server keeping its schema and output in step.

## Why this exists

The same error keeps reaching users of servers that work fine:

- [getsentry/toolkit#2293](https://github.com/getsentry/toolkit/issues/2293) and
  [#2918](https://github.com/getsentry/toolkit/issues/2918): adding or dropping an output field
  makes clients with a cached schema reject every result, including writes that succeeded.
- [woocommerce/woocommerce#64195](https://github.com/woocommerce/woocommerce/issues/64195):
  `must match format "date-time"`, `must be integer` on every product list in Cursor and Claude
  Desktop.
- [github/spec-kit#5839](https://github.com/github/spec-kit/issues/5839): error results fail the
  success schema in TypeScript SDK 1.x clients, so agents never see the error.
- [n8n-io/n8n#40870](https://github.com/n8n-io/n8n/issues/40870): after an upgrade, an
  n8n instance's own MCP tool fails every call from a claude.ai connector with
  `data must NOT have additional properties`, even after the tool list is refreshed.
- [tensorpass/aiconnect#1870](https://github.com/tensorpass/aiconnect/issues/1870): an order is
  placed, the client rejects the result, and the model orders again.

GitHub has hundreds of open issues with this message. Until each server is fixed, this proxy
keeps the calls working.
