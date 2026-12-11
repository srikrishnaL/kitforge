# Changelog

## 0.1.0 (2026-12-11)

First release.

- `askthru proxy [--always] [--expire SECONDS|never] [--keep N] [--answer-tool NAME] [--quiet]
  [--log FILE] -- <server command>`: a stdio proxy for any MCP server. For clients that can't
  show elicitation, it tells the server they can, turns each question asked during a tool call
  into that call's result (message, fields, question id), and sends the user's answer from the
  added `askthru_answer` tool back to the server, checked against the requested schema.
- Session-based servers (`elicitation/create`, protocol 2025-06-18 and 2025-11-25) and
  2026-07-28 servers (`input_required` results, retried with `inputResponses` and
  `requestState`, several questions per round).
- Form questions (strings with formats and lengths, numbers, booleans, single and multi-select
  enums, defaults) and URL questions. Loose answers are fixed when the meaning is clear
  (`"3"`, `"yes"`, labels, one pick for a list).
- Clients that support elicitation are left alone; `--always` relays even then, for clients
  that advertise it and decline without asking.
- `askthru.Bridge`: the same logic as relay hooks; `askthru.check` and `askthru.describe` for
  requested schemas.
