# mcp-ondemand outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. Post only after mcp-ondemand
0.1.0 is on PyPI (https://pypi.org/project/mcp-ondemand/). The issues below were open on
2026-12-18; check again before posting and skip any where the client already shipped lazy
start or reload. Each offers a workaround until the client does it natively.

## anthropics/claude-code#112705 (Lazy-start MCP servers and stop idle sessions)

https://github.com/anthropics/claude-code/issues/112705

> For the MCP half of this, a client-independent workaround in the meantime:
> [mcp-ondemand](https://github.com/srikrishnaL/kitforge/tree/main/packages/ondemand) (MIT,
> no dependencies) wraps any stdio server. It answers `initialize` and `tools/list` from a
> cache saved on first use, starts the real server on the first tool call (replaying the
> handshake), and stops it after `--idle` seconds. If the restarted server's tools changed, it
> sends `notifications/tools/list_changed`.
>
> ```bash
> pip install mcp-ondemand
> claude mcp add github -- mcp-ondemand run --idle 600 -- npx -y @modelcontextprotocol/server-github
> ```
>
> It does nothing for idle sessions themselves, so the second ask still needs native support.

## jmfederico/pi-web#577 (Lazy MCP lifecycle: start at first tool call, close after idle)

https://github.com/jmfederico/pi-web/issues/577

> Until pi-web does this itself, the same behaviour per server, with no change to pi-web:
> put [mcp-ondemand](https://github.com/srikrishnaL/kitforge/tree/main/packages/ondemand)
> (MIT) in front of the command, e.g. `"command": "mcp-ondemand", "args": ["run", "--idle",
> "300", "--", "npx", "-y", "@acme/server"]`. Sessions that never call the server's tools get
> its tool list from a cache and no process; the first call starts it, and it exits after 300
> idle seconds. `--idle off` matches your "0 = keep forever".

## anthropics/claude-code#97369 (A changed MCP tool description never reaches a running session)

https://github.com/anthropics/claude-code/issues/97369

> If the server is stdio and you are iterating on it, one workaround is to launch it through
> [mcp-ondemand](https://github.com/srikrishnaL/kitforge/tree/main/packages/ondemand) (MIT)
> with `--watch`: `mcp-ondemand run --idle off --watch ./src -- node build/index.js`. When a
> file under `./src` changes it restarts the server in place, compares the new `tools/list`
> with the old one and sends `notifications/tools/list_changed` if they differ. That only
> helps as far as the client re-reads the list on that notification, which is what this
> issue is about, so it's a check as much as a fix.
