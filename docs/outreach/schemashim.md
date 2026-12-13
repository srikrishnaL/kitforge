# schemashim outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. Status on 2026-11-20 (GitHub
search): kilocode#15512 open, last activity 11-16; chatbox#2606 open but quiet since 2025-11;
cloudflare#378 open, no comments. Two newer reports (rea#12387, cherry-studio#24524) are added
at the end; they need schemashim 0.2.1. Check again before posting. Most affected clients are TypeScript, so these replies
offer the rule table and the `check` CLI rather than claiming a drop-in fix.

## Kilo-Org/kilocode#15512 (Gemini 400: invalid MCP parameter schemas, empty enum string)

https://github.com/Kilo-Org/kilocode/issues/15512

> This class of error (empty `enum` values, `$ref`, `anyOf` with null, arrays without `items`,
> integer enums) keeps coming back one schema at a time, so I wrote a small sanitizer for it:
> [schemashim](https://github.com/srikrishnaL/kitforge/tree/main/packages/schemashim)
> (`pip install schemashim`, no dependencies). It's Python, so it won't drop into kilocode,
> but the README's rule table lists every rewrite Gemini needs, and
> `mcptest tools -- <server command> | schemashim check - --target gemini` shows exactly which
> tool and field breaks the request.

## chatboxai/chatbox#2606 (Gemini tool integration fails with INVALID_ARGUMENT)

https://github.com/chatboxai/chatbox/issues/2606

> If it helps narrow down which MCP tool triggers the 400: save the server's `tools/list`
> result and run `schemashim check tools.json --target gemini`
> ([schemashim](https://github.com/srikrishnaL/kitforge/tree/main/packages/schemashim),
> `pip install schemashim`). It lists each field Gemini rejects (`$ref`, `additionalProperties`,
> `anyOf` null branches, arrays without `items`, unsupported `format`s...) and
> `schemashim fix` prints the rewritten declarations, which is a quick way to confirm the fix
> before changing the client's own converter.

## cloudflare/mcp-server-cloudflare#378 (`{"not":{}}` in tool schemas breaks strict function calling)

https://github.com/cloudflare/mcp-server-cloudflare/issues/378

> A quick way to catch this class of problem in CI on the server side:
> `schemashim check tools.json` ([schemashim](https://github.com/srikrishnaL/kitforge/tree/main/packages/schemashim),
> `pip install schemashim`) exits 1 if Gemini or OpenAI strict mode would reject any tool
> schema, and names the field (here, the `not` keyword). It works on a saved `tools/list`
> response, so it doesn't care what language the server is written in.

## morluto/rea#12387 (`"^[^\uD800-\uDFFF]*$" is not a "regex"` on every DeepSeek request)

https://github.com/morluto/rea/issues/12387 (post only after schemashim 0.2.1 is on PyPI)

> Until a release with the fix ships, a client-side workaround that doesn't touch the catalog
> (so the sha256 check still passes): run the server behind
> [schemashim](https://github.com/srikrishnaL/kitforge/tree/main/packages/schemashim)'s proxy,
> e.g. `uvx schemashim proxy --target openai-strict -- node scripts/rea.mjs`. It rewrites
> `tools/list` on the way to the client: the surrogate-only pattern is dropped (valid JSON
> text can't carry lone surrogates, so it never rejects anything), other `\u`-escaped patterns
> move into the field description, and `tools/call` passes through unchanged.

## CherryHQ/cherry-studio#24524 (a `\u` escape in a third-party MCP tool's `pattern` kills the turn)

https://github.com/CherryHQ/cherry-studio/issues/24524 (post only after schemashim 0.2.1 is on PyPI)

> For the "detect it before the turn starts" part: `schemashim check tools.json --target
> openai-strict` ([schemashim](https://github.com/srikrishnaL/kitforge/tree/main/packages/schemashim),
> `pip install schemashim`, Python, no dependencies) names each tool and field an
> OpenAI-compatible validator would reject, including `\u`-escaped patterns, and exits 1. The
> README's rule table lists the rewrites, in case they help for a fix inside Cherry Studio.

## awslabs/mcp#2395 (aws-iac-mcp-server tool name + LibreChat suffix goes over Bedrock's 64)

https://github.com/awslabs/mcp/issues/2395 (open, last activity 2026-03-01; post only after
schemashim 0.3.0 is on PyPI)

> Until the tool is renamed, a client-side workaround that needs no change to the server:
> run it behind [schemashim](https://github.com/srikrishnaL/kitforge/tree/main/packages/schemashim)'s
> proxy with a name limit that leaves room for LibreChat's `_mcp_<server>` suffix
> (64 - 23 = 41 for `_mcp_aws-iac-mcp-server`):
>
> ```yaml
> mcpServers:
>   aws-iac-mcp-server:
>     command: uvx
>     args: ["schemashim", "proxy", "--max-name-length", "40", "--",
>            "uvx", "awslabs.aws-iac-mcp-server@latest"]
> ```
>
> The tool then shows up as `get_cloudformation_pre_deploy_v_63c496f4` (start of the name
> plus a hash of the full name, the same on every start), names that already fit are left
> alone, and each `tools/call` is mapped back to the real name before it reaches the server.

Checked and not drafted (2026-11-28): microsoft/powerplatform-build-tools#1483 also has
property keys over 64 characters, which schemashim doesn't rename yet, so the proxy alone
would not fix that session. decolua/9router#5761 asks for the feature inside the gateway.

## Property names Claude rejects (added 2026-12-13, schemashim 0.4.0)

Post only after schemashim 0.4.0 is on PyPI (`pip index versions schemashim`). Status on
2026-12-13 (GitHub search): all six issues below are open; twilio-labs/mcp#42 has 8 reactions.
GitHub search finds 73 issues with the error text "Property keys should match pattern".

### twilio-labs/mcp#42 (Claude Code: `Property keys should match pattern`)

https://github.com/twilio-labs/mcp/issues/42 (same cause: #49, #53, #55, #56, #58)

> Until the generator sanitizes `StartTime<` / `DateCreated>` style names (#55), a workaround
> that needs no change here: wrap the server in
> [schemashim](https://github.com/srikrishnaL/kitforge/tree/main/packages/schemashim)'s proxy,
> which renames the property names Claude rejects and maps the arguments back on each call:
>
> ```bash
> claude mcp add twilio -- uvx schemashim proxy --fix-keys -- npx -y @twilio-alpha/mcp ACCOUNT_SID/API_KEY:API_SECRET
> ```
>
> `StartTime<` reaches Claude as `StartTime_lt`, `StartTime>` as `StartTime_gt`, so the two
> filters stay distinct. Disclosure: I wrote it.

### etnperlong/firefly-iii-mcp#6 (v1.4.0: `accounts[]` keys rejected)

https://github.com/etnperlong/firefly-iii-mcp/issues/6

> Workaround while this is open: run the server behind
> `uvx schemashim proxy --fix-keys -- npx -y @firefly-iii-mcp/local` (keep your env block).
> It renames `accounts[]`, `budgets[]`... to `accounts`, `budgets` for the model and sends the
> original names to the server on each call.
> [schemashim](https://github.com/srikrishnaL/kitforge/tree/main/packages/schemashim), MIT,
> no dependencies; I wrote it.

### Vizioz/Teamwork-MCP#8 and JanGoebel/G-AI#4

https://github.com/Vizioz/Teamwork-MCP/issues/8, https://github.com/JanGoebel/G-AI/issues/4

> To see exactly which tool and property break the request:
> `mcptest tools -- <server command> | schemashim check - --target anthropic`. Until the names
> are fixed in the server, `schemashim proxy --fix-keys -- <server command>` renames them for
> Claude and maps the arguments back.

### NousResearch/hermes-agent#40232 (schema sanitizer should rename invalid property keys)

https://github.com/NousResearch/hermes-agent/issues/40232

> For reference, the mapping I settled on in
> [schemashim](https://github.com/srikrishnaL/kitforge/tree/main/packages/schemashim)
> (`fix_keys` / `KeyShim.restore`): drop leading and trailing invalid runs (`$filter` ->
> `filter`, `accounts[]` -> `accounts`), keep a trailing comparison (`StartTime<` ->
> `StartTime_lt`), add an 8-character hash only on a clash with a real key or past 64 chars,
> and restore the arguments by walking the original schema (nested, `anyOf`, recursive
> `$defs`). Happy to help port it if useful.
