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

## Not a fit

- anthropics/claude-ai-mcp#87 (claude.ai web client): it connects only to remote URLs, so a
  local proxy can't help. Don't post there.
