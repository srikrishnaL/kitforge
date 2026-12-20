# mcp-keyring outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. Post only after mcp-keyring 0.1.0
is on PyPI (https://pypi.org/project/mcp-keyring/). The issues below were open on 2026-12-15;
check again before posting and skip any where the client already shipped keychain or `.env`
support. Each offers a workaround until the client supports it natively, not a replacement.

## anomalyco/opencode#63867 (Native secret references for MCP credentials)

https://github.com/anomalyco/opencode/issues/63867

> Until opencode resolves secret references itself, a workaround for local (stdio) servers
> that needs no change to opencode: [mcp-keyring](https://github.com/srikrishnaL/kitforge/tree/main/packages/mcp-keyring)
> (MIT) is a launcher that reads `keyring:NAME` values from the OS credential store (macOS
> Keychain, Windows Credential Manager, Secret Service) when the server starts.
>
> ```bash
> uv tool install mcp-keyring && mcp-keyring set github
> ```
>
> ```json
> "mcp": {
>   "github": {
>     "type": "local",
>     "command": ["mcp-keyring", "run", "--", "npx", "-y", "@modelcontextprotocol/server-github"],
>     "environment": { "GITHUB_PERSONAL_ACCESS_TOKEN": "keyring:github" }
>   }
> }
> ```
>
> `mcp-keyring migrate opencode.json` moves keys already in the file. It can't help remote
> servers' headers, so native support is still needed there.

## anomalyco/opencode#59308 (auto-load .env files for MCP server environments)

https://github.com/anomalyco/opencode/issues/59308

> For local MCP servers, a stopgap until opencode loads `.env` itself: start the server through
> `mcp-keyring run --env-file PATH -- <command>` ([mcp-keyring](https://github.com/srikrishnaL/kitforge/tree/main/packages/mcp-keyring),
> MIT). It loads the file (quotes, `export`, comments), expands `${VAR}` / `${VAR:-default}` in
> the server's env and args, and values in the `.env` can point at the OS keychain
> (`OPENAI_API_KEY=keyring:openai`) so the file holds no secrets either.
>
> ```json
> "command": ["mcp-keyring", "run", "--env-file", "/home/me/project/.env", "--", "uvx", "my-server"]
> ```

## kirodotdev/Kiro#12574 (Windows Credential Manager for MCP configuration)

https://github.com/kirodotdev/Kiro/issues/12574

> A workaround that works on Windows today for stdio servers:
> [mcp-keyring](https://github.com/srikrishnaL/kitforge/tree/main/packages/mcp-keyring) (MIT)
> stores the key in Windows Credential Manager (`mcp-keyring set github`) and reads it when Kiro
> starts the server, so `mcp.json` only holds `"GITHUB_TOKEN": "keyring:github"`:
>
> ```json
> "github": {
>   "command": "mcp-keyring",
>   "args": ["run", "--", "npx", "-y", "@modelcontextprotocol/server-github"],
>   "env": { "GITHUB_TOKEN": "keyring:github" }
> }
> ```
>
> `mcp-keyring scan` lists plaintext keys left in `.kiro/settings/mcp.json` and
> `mcp-keyring migrate .kiro/settings/mcp.json` moves them (keeps a `.bak`).

Not drafted: anthropics/claude-code#15961 and #33654 (closed), BeehiveInnovations/pal-mcp-server#185
(closed).

## openai/codex#43669 (`codex mcp add` can't persist env_vars, so secrets land in config.toml)

https://github.com/openai/codex/issues/43669

Added 2026-12-20. Post only after mcp-keyring 0.2.0 is on PyPI (it adds `migrate` for
`config.toml`). Check the issue is still open and `codex mcp add` still has no `--env-var` flag.

> Until `codex mcp add` can write `env_vars`, a workaround that keeps the value out of
> `config.toml` for stdio servers:
> [mcp-keyring](https://github.com/srikrishnaL/kitforge/tree/main/packages/mcp-keyring) (MIT)
> stores the token in the OS keychain and resolves `keyring:NAME` when Codex starts the server:
>
> ```bash
> uv tool install mcp-keyring && mcp-keyring set my-token
> codex mcp add my-server --env MY_BEARER_TOKEN=keyring:my-token -- \
>   mcp-keyring run -- npx -y mcp-remote https://example.com/mcp --transport http-only \
>   --header 'Authorization:Bearer ${MY_BEARER_TOKEN}'
> ```
>
> For servers already added with a plaintext `--env`, `mcp-keyring migrate ~/.codex/config.toml`
> moves the values into the keychain and edits only those lines (comments and other settings
> stay; a `.bak` is kept).
