# mcp-outputguard outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. All three issues were open on
2026-12-29; check again before posting, and skip any where the server already shipped a fix.
Post only after mcp-outputguard 0.1.0 is on PyPI. Each offers a client-side workaround until
the server is fixed, not a replacement for fixing it.

## matin/garth-mcp-server#15 (`daily_hrv` / `daily_body_battery` fail with -32602)

https://github.com/matin/garth-mcp-server/issues/15

> Until the schemas are fixed, a client-side workaround: I wrote
> [mcp-outputguard](https://github.com/srikrishnaL/kitforge/tree/main/packages/outputguard)
> (MIT, no dependencies), a stdio proxy that relaxes the output schemas the client caches (no
> `format` checks, `null` allowed) and repairs results that still don't fit: the values that
> don't match are left out of `structuredContent` and the full JSON is kept as a text block, so
> the model still gets every reading. In the client's config, put it in front of the server's
> command:
>
> ```json
> "garth": {
>   "command": "uvx",
>   "args": ["mcp-outputguard", "proxy", "--", "uvx", "garth-mcp-server"],
>   "env": {"GARTH_TOKEN": "..."}
> }
> ```
>
> It logs each rewrite on stderr, which also shows which fields break the schema.

Check the server command and env names against the garth-mcp-server README before posting.

## github/spec-kit#5839 (error results fail outputSchema validation in TypeScript SDK 1.x clients)

https://github.com/github/spec-kit/issues/5839

> For anyone hitting this before a fix ships: [mcp-outputguard](https://github.com/srikrishnaL/kitforge/tree/main/packages/outputguard)
> (MIT, no dependencies) is a stdio proxy that, among other things, removes `structuredContent`
> from `isError: true` results and puts its JSON in a text block, so TypeScript SDK 1.x clients
> stop throwing and the agent sees `error.code` and `error.message`:
>
> ```json
> "spec-kit": {
>   "command": "uvx",
>   "args": ["mcp-outputguard", "proxy", "--", "specify", "mcp"]
> }
> ```
>
> `mcp-outputguard check schema.json result.json` also reports the mismatch in CI (exit code 2).

Check the server command (`specify mcp`) against the spec-kit docs before posting.

## openwatersio/aiscast#524 (an added output field breaks clients connected before the deploy)

https://github.com/openwatersio/aiscast/issues/524

> One option for users while the schema is closed: [mcp-outputguard](https://github.com/srikrishnaL/kitforge/tree/main/packages/outputguard)
> (MIT) sits between the client and the server and relaxes each `outputSchema` before the client
> caches it (no `additionalProperties: false`, no `required`), so fields added later don't break
> sessions that were already connected. For a remote server, in front of `mcp-remote`:
>
> ```json
> "aiscast": {
>   "command": "uvx",
>   "args": ["mcp-outputguard", "proxy", "--", "npx", "-y", "mcp-remote", "https://<your aiscast host>/mcp"]
> }
> ```
>
> The server-side fix (open schemas, as the issue proposes) is still the right one.

## n8n-io/n8n#40870 (instance-level MCP `search_workflow_executions` fails output-schema validation from a claude.ai connector)

https://github.com/n8n-io/n8n/issues/40870

Added 2026-12-30 for mcp-outputguard 0.2.0 (`http` mode). Post only after 0.2.0 is on PyPI,
and only if the issue is still open with no fix released. The connector here is claude.ai,
which needs a public HTTPS URL, so the proxy has to run next to the n8n instance behind the
same reverse proxy; say so plainly.

> Until the schema is fixed, a workaround on the server side of the connection:
> [mcp-outputguard](https://github.com/srikrishnaL/kitforge/tree/main/packages/outputguard)
> (MIT) has an HTTP mode that sits in front of an MCP endpoint, relaxes each `outputSchema` in
> `tools/list` (no `additionalProperties: false`, no `required`) and repairs results that still
> don't fit, so the client stops rejecting `search_workflow_executions`:
>
> ```bash
> pip install "mcp-outputguard[http]"
> mcp-outputguard http https://n8n.example.com/mcp-server/http --host 127.0.0.1 --port 8080
> ```
>
> Then route a public path on your reverse proxy to `127.0.0.1:8080` and use that URL for the
> connector (the `Authorization` header is passed through). Reconnect the connector once so
> it caches the relaxed schema. Its stderr log also shows which field is the extra one.

Check the instance MCP endpoint path in the n8n docs before posting.
