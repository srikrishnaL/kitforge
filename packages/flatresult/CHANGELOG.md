# Changelog

## 0.4.0 (2026-12-23)

- `--join` (proxy, http and check), `flatten(..., join=True)` and `FlatResult(app, join=True)`:
  put every text block of a result into one, separated by a blank line, for clients that pass
  only one text block to the model (Gemini's connected apps, clients that take `content[0]`).
  Text made from resources and `structuredContent` is joined too; image blocks, and with
  `--keep` the original blocks, stay where they were. The first block's other fields
  (`annotations`, `_meta`) are kept. Results with one text block or none are not changed.

## 0.3.0 (2026-12-17)

- `flatresult http URL`: a local reverse proxy for remote (Streamable HTTP) MCP servers, for
  clients and agent platforms that connect by URL and can't run a stdio command. Same options
  as `flatresult proxy`, plus `--host`, `--port` and `--upstream-timeout`. Needs the new `http`
  extra (`pip install "flatresult[http]"`: httpx and uvicorn).
- `flatresult.remote.FlatResult`: ASGI middleware doing the same for your own Streamable HTTP
  server (no dependencies). Linked resources are read with the calling client's headers
  (session, authorization), with the 2026-07-28 `_meta` envelope and `Mcp-Method`/`Mcp-Name`
  headers set for `resources/read`. JSON and SSE replies are both handled; SSE events before
  the result are passed on as they arrive.

## 0.2.0 (2026-12-10)

- `--structured always` (proxy and check) and `flatten(..., structured="always")`: also add the
  JSON of `structuredContent` when the result's text block only summarises it ("11 items
  returned. Details are in structuredContent."), so clients that show the model only text
  blocks see the data. Nothing is added when a text block already holds the same JSON
  (compared as parsed JSON, and the SDKs' `{"result": ...}` wrapper is seen through), so
  SDK servers that already mirror their output don't get it twice.
- `--structured off` / `structured="off"`: never add `structuredContent` text, for clients that
  read `structuredContent` but fail on resource links or embedded resources.
- The default, `missing`, works as before: the JSON is added only when there is no text block.

## 0.1.0 (2026-11-27)

First release.

- `flatten(result, keep=False, read=None, max_text=100_000)` rewrites a `tools/call` result for
  clients that only handle text and image blocks: `structuredContent` without a text block gets
  one with its JSON; `resource_link` becomes a text line naming it, plus the resource's contents
  when `read` can fetch them; embedded text resources become text; image blobs become `image`
  blocks; other blobs and `audio` become a short note. `keep=True` keeps the original blocks.
  Returns the same object when nothing needs rewriting. `links(result)` lists the link uris.
- `flatresult proxy [--keep] [--no-inline] [--max-links N] [--max-text CHARS]
  [--timeout SECONDS] [--quiet] [--log FILE] -- <server command>`: stdio proxy for any MCP
  server. Rewrites only the results of the client's `tools/call` requests, reads linked
  resources with the server's own `resources/read` (copying the 2026-07-28 request envelope
  from the client's call), and holds the result until they arrive or the timeout passes.
- `flatresult check [FILE]`: rewrite one result or JSON-RPC response from the command line;
  exit code 2 when something was rewritten.
