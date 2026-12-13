# schemashim

Make MCP and agent tool schemas work on Gemini, OpenAI strict mode and Claude, then turn the
model's arguments back into what the tool expects. Use it as a library, a CI check, or a proxy that
fixes any MCP server without touching its code.

Gemini and OpenAI's `strict: true` function calling accept only a subset of JSON Schema, so one
ordinary tool (a pydantic `$ref`, `Optional[int]`, an array without `items`, an `enum` with `""`,
an untyped field) makes **every** request fail with `400 INVALID_ARGUMENT` or `Invalid schema`.
schemashim rewrites a schema into the subset each provider accepts, says what it changed, and
undoes the changes on the arguments the model sends back. Claude rejects property names like
`accounts[]` or `StartTime<`, and schemashim renames those too.

```bash
pip install schemashim
```

Python 3.9+, no dependencies.

## Fix an MCP server you didn't write

Gemini CLI, Cline, Kilo Code, opencode and other clients fail with `400 INVALID_ARGUMENT` or
`Invalid schema for function` when one server has a tool they can't send. Wrap that server in
`schemashim proxy` in your client's MCP config. Its tools then work as they are, whatever
language the server is written in:

```json
{
  "mcpServers": {
    "fetch": {
      "command": "uvx",
      "args": ["schemashim", "proxy", "--target", "gemini", "--",
               "uvx", "mcp-server-fetch"]
    }
  }
}
```

Everything after `--` is the command you had before (`npx -y @acme/server`, `docker run -i
--rm acme/mcp`, `python server.py`...). Use `--target openai-strict` for clients that call
OpenAI with `strict: true`. The proxy rewrites each tool's `inputSchema` in `tools/list`, maps
the model's arguments back on every `tools/call`, and passes everything else through unchanged.
It logs what it changed to stderr (your client's MCP log); `--quiet` turns that off. No `uv`?
`pip install schemashim` and use `"command": "schemashim"`. For a remote (HTTP) server, wrap
a stdio bridge such as `npx -y mcp-remote https://example.com/mcp`.

### Tool names that are too long

Bedrock, OpenAI and most other model APIs reject a tool name longer than 64 characters (or
with characters outside `A-Z a-z 0-9 _ -`), and one such tool fails **every** request with
errors like `Member must have length less than or equal to 64` or
`function name must match [A-Za-z0-9_-]{1,64}`. Clients often make it worse by adding their
own prefix or suffix (`mcp__<server>__`, `_mcp_<server>`), so a 53-character tool can break
the session. `--max-name-length N` shortens every tool name longer than N and maps each call
back to the real name, so pick 64 minus the length of what your client adds:

```json
{
  "mcpServers": {
    "aws-iac": {
      "command": "uvx",
      "args": ["schemashim", "proxy", "--max-name-length", "40", "--",
               "uvx", "awslabs.aws-iac-mcp-server@latest"]
    }
  }
}
```

`get_cloudformation_pre_deploy_validation_instructions` then reaches the client as
`get_cloudformation_pre_deploy_v_63c496f4`: the start of the name, so the model still
knows what it does, plus a short hash of the full name, so two long names never collide and a
tool keeps the same short name every time the server starts. Names that already fit are left
alone. `--max-name-length` works with or without `--target`; with `--target`, names that
provider rejects are fixed too. In the library, pass `max_name_length=` to `adapt_tools()` or
`max_length=` to `tool_name()`.

### Property names Claude rejects

The Anthropic API (Claude Code, Claude Desktop, Claude on Bedrock and Vertex) rejects a tool
whose property names don't match `^[a-zA-Z0-9_.-]{1,64}$`, and one such tool fails **every**
request in the session:

```
API Error: 400 ... tools.53.custom.input_schema.properties: Property keys should match pattern '^[a-zA-Z0-9_.-]{1,64}$'
```

Servers generated from OpenAPI specs hit this all the time: `accounts[]`, `StartTime<`,
`$filter`, `@odata.type`, `<from>`. `--fix-keys` renames them and maps the model's arguments
back to the real names on every call:

```bash
claude mcp add twilio -- uvx schemashim proxy --fix-keys -- npx -y @twilio-alpha/mcp ACCOUNT_SID/API_KEY:API_SECRET
```

or in any client's JSON config:

```json
{
  "mcpServers": {
    "firefly": {
      "command": "uvx",
      "args": ["schemashim", "proxy", "--fix-keys", "--", "npx", "-y", "@firefly-iii-mcp/local"]
    }
  }
}
```

Keep the `env` block your server already had. The new names stay readable: `accounts[]` becomes `accounts`, `$filter` becomes `filter`,
`@odata.type` becomes `odata.type`, `StartTime<` and `StartTime>=` become `StartTime_lt` and
`StartTime_gte`. A name that would clash with a real property, or one over 64 characters, gets
a short hash, so two properties never merge. Nested objects, array items, `anyOf` branches and
`$defs` (recursive ones too) are covered, and `required` follows the new names. Combine it with
`--target` or `--max-name-length` when a client needs those as well.

To find the bad names in CI, or to fix a saved tool list, use the `anthropic` target:

```bash
schemashim check tools.json --target anthropic
schemashim fix tools.json --target anthropic > tools.fixed.json
```

In Python, `fix_keys(schema)` returns `.schema` with valid names, `.renamed` (original path,
new name) and `.restore(args)`.

## Fix one schema

```python
from schemashim import adapt

schema = {
    "type": "object",
    "$defs": {"Point": {"type": "object", "required": ["lat", "lon"],
                        "properties": {"lat": {"type": "number"}, "lon": {"type": "number"}}}},
    "properties": {
        "start": {"$ref": "#/$defs/Point"},
        "limit": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None},
        "tags": {"type": "array"},
    },
    "required": ["start"],
}

shim = adapt(schema, "gemini")          # or "openai-strict"
shim.schema      # send this as the function's parameters
for change in shim.changes:
    print(change)
# start: inlined $ref #/$defs/Point (references are not supported)
# limit: null branch of anyOf changed to nullable
# tags: array without an items type: passed as a JSON string

# When the model calls the tool, map its arguments back before calling the real tool:
shim.restore({"start": {"lat": 1, "lon": 2}, "tags": '["a", "b"]'})
# {'start': {'lat': 1, 'lon': 2}, 'tags': ['a', 'b']}
```

`shim.ok` is `True` when the original was already accepted as is; `check(schema, target)`
returns only the list of changes.

## Bridge MCP tools to Gemini or OpenAI

```python
from schemashim import adapt_tools

tools = (await session.list_tools()).tools        # mcp.types.Tool objects, or dicts
kit = adapt_tools(tools, "openai-strict")          # or "gemini"

response = client.chat.completions.create(model=..., messages=..., tools=kit.declarations)
for call in response.choices[0].message.tool_calls or []:
    name, args = kit.restore(call.function.name, json.loads(call.function.arguments))
    result = await session.call_tool(name, args)
```

For Gemini, `kit.declarations` are `functionDeclarations`:
`types.Tool(function_declarations=kit.declarations)` in `google-genai`, or
`{"functionDeclarations": kit.declarations}` over REST. For the OpenAI Responses API use
`[{"type": "function", **t.function} for t in kit]`.

Tool names are fixed too: `github/search_issues` becomes `github_search_issues`, names over 64
characters get a short hash, and two tools never end up with the same name. `kit.restore` maps
the name back.

## What it changes

| Problem in the schema | Gemini | OpenAI strict |
| --- | --- | --- |
| `$ref` / `$defs` / `definitions` | inlined | inlined |
| Recursive `$ref` (a tree) | the recursive field is a JSON string | same |
| `anyOf: [X, {type: null}]`, `type: [X, "null"]`, OpenAPI `nullable` | `nullable: true` | `type: [X, "null"]` |
| `type: [A, B]`, `oneOf` | `anyOf` | `anyOf` |
| `allOf` | merged | merged |
| Optional properties | kept optional | made required and nullable (strict mode needs every property in `required`); `restore` drops the nulls |
| `additionalProperties` | removed | set to `false` on every object |
| Array without `items`, object without `properties`, untyped "any" field, tuple arrays | sent as a JSON string; `restore` decodes it | same |
| `enum` with `""` or non-strings | `""` dropped; number enums move to the description | kept |
| `const` | one-value `enum` | kept |
| Missing `type` | inferred from `properties`, `items`, `enum`, bounds | same |
| `required` naming undefined properties, `"required": true` on a property | fixed | fixed |
| Root not an object, root `anyOf` of objects | made an object / merged | same |
| `format`, `exclusiveMinimum`, `multipleOf`, `minLength`, `default`, regex lookarounds... that the target rejects | written into the description so the model still sees them | same |
| `pattern` with `\uXXXX` escapes (error: `is not a "regex"`) | kept | written into the description; `^[^\uD800-\uDFFF]*$`, which only rejects lone surrogates, is dropped |
| Several `pattern`s or bounds under `allOf` | the first pattern is kept, the others go into the description; the tightest bounds win | same |
| `$schema`, `$id`, `not`, `if`/`then`, `patternProperties`... | removed | removed |

`restore` also turns `5.0` back into `5` for integer fields (Gemini sends numbers as floats).

## In CI

Check your server's tools before your users hit the error:

```bash
schemashim check tools.json                     # exit 1 if Gemini or OpenAI strict would reject a tool
schemashim check tools.json --target gemini --json
schemashim fix tools.json --target openai-strict > tools.openai.json
```

The file can be a schema, one tool, a list of tools, a `tools/list` response or an
[mcptest](../mcptest/) snapshot, and `-` reads stdin. To check a running MCP server:

```bash
mcptest tools -- python my_server.py | schemashim check -
```

## Limits

- A JSON-string field is a workaround: the model sees "JSON-encoded value" instead of the real
  shape, so describe what goes in it. It only happens where the provider cannot express the
  shape at all.
- Strict mode can't express "optional": the model sends `null`, and `restore` removes it. If a
  field was already nullable, a `null` is kept, because it may be meaningful.
- Merging a root `anyOf` makes fields that are not in every choice optional; the tool must still
  validate which combination is valid.
- Gemini's newer `parametersJsonSchema` field accepts more of JSON Schema. schemashim targets the
  classic `parameters` field that most clients and SDKs send, and its output is valid there too.
- `--fix-keys` renames only property names; it does not change anything else about the schema,
  since the Anthropic API accepts the rest of JSON Schema.
- Only local `#/$defs/...` and `#/definitions/...` references are followed; remote ones become
  JSON-string fields.
- Provider rules change. If a schema still gets rejected, open an issue with the error text.

## Why this exists

Every MCP client and agent framework that talks to Gemini or OpenAI strict mode hits this and
writes its own partial sanitizer. A few of the reports:

- [google-gemini/gemini-cli#13326](https://github.com/google-gemini/gemini-cli/issues/13326): Gemini API rejects MCP tool schemas with `$defs` references
- [modelcontextprotocol/servers#1624](https://github.com/modelcontextprotocol/servers/issues/1624): mcp-server-fetch's schema can't be used with Gemini 2.5 Pro
- [Portkey-AI/gateway#1203](https://github.com/Portkey-AI/gateway/issues/1203): not converting JSON Schema to Gemini compatible tool definitions
- [chatboxai/chatbox#2606](https://github.com/chatboxai/chatbox/issues/2606): Gemini tool integration fails with `INVALID_ARGUMENT`
- [langchain-ai/langchain-google#535](https://github.com/langchain-ai/langchain-google/issues/535): "should be non-empty for OBJECT type"
- [BerriAI/litellm#18442](https://github.com/BerriAI/litellm/issues/18442): "functionDeclaration parameters schema should be of type OBJECT"
- [Kilo-Org/kilocode#15512](https://github.com/Kilo-Org/kilocode/issues/15512), [cline/cline#11162](https://github.com/cline/cline/issues/11162), [CherryHQ/cherry-studio#18890](https://github.com/CherryHQ/cherry-studio/issues/18890), [anomalyco/opencode#48073](https://github.com/anomalyco/opencode/issues/48073): empty enums, undefined required properties, arrays without items, nullable arrays
- [twilio-labs/mcp#42](https://github.com/twilio-labs/mcp/issues/42), [twilio-labs/mcp#53](https://github.com/twilio-labs/mcp/issues/53), [etnperlong/firefly-iii-mcp#6](https://github.com/etnperlong/firefly-iii-mcp/issues/6), [Vizioz/Teamwork-MCP#8](https://github.com/Vizioz/Teamwork-MCP/issues/8), [JanGoebel/G-AI#4](https://github.com/JanGoebel/G-AI/issues/4), [NousResearch/hermes-agent#40232](https://github.com/NousResearch/hermes-agent/issues/40232): property names like `StartTime<` or `accounts[]` make Claude answer `Property keys should match pattern` on every request
- [morluto/rea#12387](https://github.com/morluto/rea/issues/12387), [CherryHQ/cherry-studio#24524](https://github.com/CherryHQ/cherry-studio/issues/24524), [yetone/magpie#6827](https://github.com/yetone/magpie/issues/6827): a `\u` escape in one tool's `pattern` makes OpenAI-compatible APIs (OpenAI, DeepSeek) answer `is not a "regex"` on every request
- [openclaw/openclaw#166877](https://github.com/openclaw/openclaw/issues/166877), [NousResearch/hermes-agent#104796](https://github.com/NousResearch/hermes-agent/issues/104796), [cloudflare/mcp-server-cloudflare#378](https://github.com/cloudflare/mcp-server-cloudflare/issues/378): one MCP tool breaks every strict-mode request

GitHub search finds over 300 issues titled "tool schema" + Gemini alone. The demand evidence
is in [`demand/`](../../demand/) (idea `tool-schema-compat`).

## License

MIT
