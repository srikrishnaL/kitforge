# mcp-keyring

MCP client configs (`claude_desktop_config.json`, `.cursor/mcp.json`, `.mcp.json`, VS Code
`mcp.json`, `~/.claude.json`, Codex `~/.codex/config.toml`...) keep every server's API key in plaintext, where backups,
dotfile repos, screen shares and other tools can read it. Most clients can't read a key from
the OS keychain or a `.env` file, so there is nowhere better to put it.

mcp-keyring is a small launcher you put in front of the server command: the config says
`"GITHUB_TOKEN": "keyring:github"`, and when the client starts the server, mcp-keyring reads the
real key from the OS keyring (macOS Keychain, Windows Credential Manager, Linux Secret Service)
or a `.env` file and starts the server with it. `mcp-keyring scan` finds plaintext keys in your
configs and `mcp-keyring migrate` moves them in one command. Works with any client and any
stdio server (npx, uvx, docker, binaries).

```bash
pip install mcp-keyring        # or: uv tool install mcp-keyring / pipx install mcp-keyring
```

## Quick start

Store the key once (you are prompted; it never touches a file or your shell history):

```bash
mcp-keyring set github
```

Then start the server through `mcp-keyring run --` and refer to the key by name:

```json
{
  "mcpServers": {
    "github": {
      "command": "mcp-keyring",
      "args": ["run", "--", "npx", "-y", "@modelcontextprotocol/server-github"],
      "env": { "GITHUB_PERSONAL_ACCESS_TOKEN": "keyring:github" }
    }
  }
}
```

Desktop apps such as Claude Desktop on macOS don't use your shell's `PATH`, so give the full
path as `command` (`which mcp-keyring` prints it), or use
`"command": "uvx", "args": ["mcp-keyring", "run", "--", ...]` with nothing installed first.

## Move the keys you already have

```bash
mcp-keyring scan          # every known client config on this machine; exit 1 if it finds keys
mcp-keyring migrate ~/Library/Application\ Support/Claude/claude_desktop_config.json --dry-run
mcp-keyring migrate ~/Library/Application\ Support/Claude/claude_desktop_config.json
```

```text
github: env GITHUB_PERSONAL_ACCESS_TOKEN -> keyring:github/GITHUB_PERSONAL_ACCESS_TOKEN
brave: arg --api-key -> keyring:brave/api-key
github: now started through mcp-keyring run
brave: now started through mcp-keyring run
Moved 2 secret(s) into the keyring (service 'mcp-keyring') and updated .../claude_desktop_config.json.
Backup: .../claude_desktop_config.json.bak (it still holds the plaintext secrets: delete it once the servers start fine). Restart the client to pick up the change.
```

`migrate` stores each key as `<server>/<VARIABLE>`, reads it back to check, and only then
rewrites the config (keeping a `.bak` copy). It finds keys in `env` blocks (by name, such as
`*_TOKEN`, `*_API_KEY`, `*_SECRET`, `*PASSWORD`, and by shape, such as `sk-...`, `ghp_...`,
`github_pat_...`, `xoxb-...`, `AKIA...`, `AIza...`) and in arguments (`--api-key VALUE`,
`--token=VALUE`, `docker run -e KEY=VALUE`). Use `--server NAME` to move one server only and
`--launcher "uvx mcp-keyring"` to choose how the client starts mcp-keyring.

`scan` knows the configs of Claude Desktop, Claude Code (`~/.claude.json` including
per-project servers, `.mcp.json`), Cursor, VS Code, Windsurf, Gemini CLI, Kiro, opencode, Zed
and Codex (`~/.codex/config.toml`). Pass paths to scan other files; `--json` for CI or
pre-commit.

`migrate` edits every config in place: only the `command`, `args` and secret `env` values of
the servers it moves are replaced, and an `args` key a server didn't have is added after its
last key. Comments and trailing commas in VS Code `mcp.json` or Zed `settings.json`, your other
settings, key order and indentation stay as they were. The result is read back and must parse
to the expected config before anything is written.

### VS Code `mcp.json` and Zed `settings.json`

```jsonc
{
  "servers": {
    // GitHub, classic token
    "github": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"],
      "env": { "GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_..." }, // TODO rotate
    },
  },
}
```

```jsonc
{
  "servers": {
    // GitHub, classic token
    "github": {
      "command": "/Users/ann/.local/bin/mcp-keyring",
      "args": ["run", "--", "npx", "-y", "@modelcontextprotocol/server-github"],
      "env": { "GITHUB_PERSONAL_ACCESS_TOKEN": "keyring:github/GITHUB_PERSONAL_ACCESS_TOKEN" }, // TODO rotate
    },
  },
}
```

### Codex `config.toml`

`migrate ~/.codex/config.toml` edits the file in place the same way, so your comments,
profiles and other settings stay exactly as they were. Before and after:

```toml
[mcp_servers.github]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-github"]
env = { GITHUB_PERSONAL_ACCESS_TOKEN = "ghp_..." }
```

```toml
[mcp_servers.github]
command = "/Users/ann/.local/bin/mcp-keyring"
args = ["run", "--", "npx", "-y", "@modelcontextprotocol/server-github"]
env = { GITHUB_PERSONAL_ACCESS_TOKEN = "keyring:github/GITHUB_PERSONAL_ACCESS_TOKEN" }
```

`[mcp_servers.NAME.env]` tables and `env.KEY = "..."` keys work too. Reading TOML needs
Python 3.11+, or `tomli` installed on older Pythons.

## References

| In an env value or argument | Becomes |
| --- | --- |
| `keyring:NAME` (the whole value) | the secret stored as `NAME` |
| `${keyring:NAME}` (inside a value) | the secret, e.g. `"Bearer ${keyring:github}"` |
| `${VAR}` / `${VAR:-default}` | the environment variable, or the default when unset or empty |

A `${VAR}` that is not set and has no default is left as it is, so unrelated values are never
damaged; `--no-expand` turns `${VAR}` expansion off for environment values (arguments and
`keyring:` references are still resolved). A missing keyring entry stops the launch with the command that adds it:

```text
mcp-keyring: missing from the OS keyring (service 'mcp-keyring'): 'github'. Add with:
  mcp-keyring set github
```

## `.env` files

For servers that expect a `.env` file in a directory the client doesn't start them in:

```json
"args": ["run", "--env-file", "/home/ann/agents/.env", "--", "uvx", "zen-mcp-server"]
```

`--env-file FILE` (repeatable) loads `KEY=value` lines (`export`, quotes, comments and
multi-line double-quoted values work). Values in the file may be references too
(`OPENAI_API_KEY=keyring:openai`), so the file itself holds no secrets. Variables already set
by the client win unless you pass `--override`.

## Commands

| Command | What it does |
| --- | --- |
| `mcp-keyring run [--env-file FILE] [--override] [--no-expand] [--no-exec] [--quiet] -- CMD ARGS...` | resolve references and start the server (replaces itself with it on macOS/Linux; child process on Windows or with `--no-exec`) |
| `mcp-keyring set NAME` | store a secret (prompted on a terminal, read from stdin otherwise: `op read ... \| mcp-keyring set github`) |
| `mcp-keyring get NAME [--masked]` | print it |
| `mcp-keyring delete NAME` | remove it |
| `mcp-keyring scan [PATH...] [--json]` | list plaintext keys in client configs, masked; exit 1 if any |
| `mcp-keyring migrate PATH [--server NAME] [--dry-run] [--launcher CMD]` | move them into the keyring and rewrite the config in place (JSON, JSONC or Codex `config.toml`) |

On macOS and Linux `run` replaces itself with the server (same process id, signals and exit
code); `--no-exec` keeps it as a parent process instead, which is what Windows always does.
`--quiet` drops the one stderr line saying how many secrets were resolved.

Every command takes `--service NAME` (default `mcp-keyring`, or `$MCP_KEYRING_SERVICE`) to keep
separate sets, e.g. per profile.

## Limits

- Only stdio servers: a launcher can't set the headers a client sends to a remote (HTTP)
  server. `scan` reports keys in remote servers' `headers` and URLs, and `migrate` leaves them in
  place; use the client's own variable support there if it has one.
- `migrate` never regenerates a file with comments: if a JSONC or TOML edit would not parse
  back to the expected config, nothing is written. Close Claude Code before migrating `~/.claude.json`, which it
  rewrites while running.
- The secret still reaches the server as an environment variable, as before: this keeps keys
  out of config files, not away from the server process.
- On a headless Linux machine with no Secret Service, `keyring` has no backend: install and
  unlock GNOME Keyring or KWallet, or choose another backend with `PYTHON_KEYRING_BACKEND`
  (for example `keyrings.alt.file.EncryptedKeyring`); see the
  [keyring docs](https://pypi.org/project/keyring/).
- On macOS the first read of a key may show a Keychain prompt for `python`; choose
  "Always Allow".

## Why this exists

People keep asking their MCP clients for keychain or secret-reference support, and each
client would have to build it:

- [anthropics/claude-code#15961](https://github.com/anthropics/claude-code/issues/15961) and
  [#33654](https://github.com/anthropics/claude-code/issues/33654): OS Keychain/Credential
  Manager support for MCP configuration
- [openai/codex#43669](https://github.com/openai/codex/issues/43669) and
  [#22029](https://github.com/openai/codex/issues/22029): `codex mcp add` puts secrets into
  `config.toml` as plaintext; a local secret store for credentials
- [anomalyco/opencode#63867](https://github.com/anomalyco/opencode/issues/63867): native secret
  references for MCP credentials (OS credential store)
- [kirodotdev/Kiro#12574](https://github.com/kirodotdev/Kiro/issues/12574): Windows Credential
  Manager for MCP configuration
- [anomalyco/opencode#59308](https://github.com/anomalyco/opencode/issues/59308) and
  [TencentCloud/Octop#3359](https://github.com/TencentCloud/Octop/issues/3359): load `.env`
  files / expand `${VAR}` for MCP server environments
- [BeehiveInnovations/pal-mcp-server#185](https://github.com/BeehiveInnovations/pal-mcp-server/issues/185):
  server can't find its `.env` when started through `uvx`

[envchain](https://github.com/sorah/envchain) does the keychain part on macOS and Linux but is
unmaintained and has no Windows support, and nothing moved the keys already sitting in MCP
configs. mcp-keyring works the same in every client, on all three systems, today.

Part of [kitforge](https://github.com/srikrishnaL/kitforge). MIT licensed.
