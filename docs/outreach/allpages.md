# allpages outreach drafts

Drafts for Sri to post, or not. Nothing here has been posted. Post only after mcp-allpages
0.1.0 is on PyPI (https://pypi.org/project/mcp-allpages/). The issues below were open on
2026-12-08; check again before posting, and skip any where the client already shipped a fix.
Each offers a workaround until the client follows `nextCursor` itself, not a replacement for
fixing it.

## openai/codex#28858 (Codex does not follow `tools/list` pagination, 11 upvotes, 9 comments)

https://github.com/openai/codex/issues/28858

> Until Codex follows `nextCursor`, a workaround that needs no change to the server: I wrote
> [allpages](https://github.com/srikrishnaL/kitforge/tree/main/packages/allpages) (MIT, no
> dependencies), a stdio proxy that follows the cursors itself and gives the client one
> `tools/list` reply with every page joined:
>
> ```toml
> [mcp_servers.gateway]
> command = "uvx"
> args = ["--from", "mcp-allpages", "allpages", "proxy", "--", "npx", "-y", "@acme/gateway"]
> ```
>
> `allpages check -- <server command>` shows how many pages a server sends and how many tools a
> client that reads only the first page misses, which may help confirm the fix when it lands.
> For a remote server, put a stdio bridge such as `mcp-remote` after the `--`.

## Palm1r/llmqore#51 (MCP client ignores pagination in list calls, opened 2026-12-06)

https://github.com/Palm1r/llmqore/issues/51

> For anyone hitting this before a fix ships: with a stdio server, putting
> [allpages](https://github.com/srikrishnaL/kitforge/tree/main/packages/allpages) in front of it
> (`allpages proxy -- <server command>`) makes the server answer every list in one page, so
> nothing is lost. To test a fix, `allpages check -- <server command>` prints the items on each
> page of `tools/list`, `prompts/list`, `resources/list` and `resources/templates/list`.

## Agent platforms that connect by URL (added 2026-12-12, needs 0.2.0 on PyPI)

Post only after mcp-allpages 0.2.0 is on PyPI (`allpages http` is new in 0.2.0). All four
were open on 2026-12-12 with no fix merged; check again first.

### onyx-dot-app/onyx#19316, Significant-Gravitas/AutoGPT#18047, infiniflow/ragflow#23520

https://github.com/onyx-dot-app/onyx/issues/19316
https://github.com/Significant-Gravitas/AutoGPT/issues/18047
https://github.com/infiniflow/ragflow/issues/23520

> Until this is fixed here, a workaround that needs no change to either side: I wrote
> [allpages](https://github.com/srikrishnaL/kitforge/tree/main/packages/allpages) (MIT), which
> follows `nextCursor` itself. For a server added by URL:
>
> ```console
> pip install "mcp-allpages[http]"
> allpages http https://mcp.example.com/mcp --port 8080 --host 0.0.0.0
> ```
>
> Then add `http://<that host>:8080/mcp` as the server URL. Headers (session id, auth) are
> passed through, and `tools/list` comes back with every page joined. It may also help to test
> the fix: the stderr line says how many pages were joined.

### langflow-ai/langflow#17015

https://github.com/langflow-ai/langflow/issues/17015

> Workaround until the fix lands, for both transports:
> [allpages](https://github.com/srikrishnaL/kitforge/tree/main/packages/allpages) joins the
> pages before Langflow sees them. Stdio: `allpages proxy -- <server command>`. Streamable
> HTTP: `allpages http <server URL> --port 8080`, then connect the MCP Tools component to
> `http://127.0.0.1:8080/mcp`.

## Not a fit

- anthropics/claude-ai-mcp#87 (claude.ai web client): it connects only to remote URLs, so a
  local proxy can't help. Don't post there.
