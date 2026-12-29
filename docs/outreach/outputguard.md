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
