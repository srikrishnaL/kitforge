"""``Confirmer.resolve``: confirmation as a resolver parameter (MCP Python SDK 2.x).

SDK 2.x fills a tool parameter annotated ``Annotated[T, Resolve(fn)]`` by running
``fn`` before the tool body. When ``fn`` returns ``Elicit(...)``, the SDK asks the
client: on 2026-07-28 connections inside the ``tools/call`` result itself
(``InputRequiredResult``, then the client retries with the answer), on older ones
with a normal ``elicitation/create`` request. That is the only way a 2026-07-28
server can show a prompt, because those connections have no back-channel.

``build_resolve`` returns such a marker. It wires two resolvers:

- ``ask``: takes the tool arguments it needs by name. On 2026-07-28 connections
  whose client can show forms it returns ``Elicit(message, confirm: bool)``.
  Everywhere else it runs the normal ``Confirmer.__call__`` (prompt over the
  back-channel, or the token fallback) and returns how the user confirmed.
- ``check``: depends on ``ask``, receives the full outcome and raises ``Declined``
  unless the user accepted with the box checked.

The SDK checks the parameter names at registration, so a name in ``args`` that is
not a tool argument fails when the tool is registered, not when it is called.

No ``from __future__ import annotations`` here: the SDK reads these annotations
as objects.
"""

import inspect
import string
from typing import Annotated, Any, Callable, Dict, List, Optional, Sequence

from .confirm import client_supports_elicitation, confirmation_schema, interpret

_CTX = "askfirst_ctx_"
_ANSWER = "askfirst_answer_"


def _sdk() -> Any:
    try:
        from mcp.server import mcpserver
    except ImportError as exc:  # SDK 1.x or no SDK
        raise ImportError(
            "Confirmer.resolve needs the MCP Python SDK 2.x (mcp>=2, MCPServer). "
            "On SDK 1.x, call `await ask(ctx, ...)` in the tool body instead."
        ) from exc
    return mcpserver


def _template_fields(template: str) -> List[str]:
    names: List[str] = []
    for _, field, _, _ in string.Formatter().parse(template):
        if field is None:
            continue
        name = field.split(".", 1)[0].split("[", 1)[0]
        if not name.isidentifier():
            raise ValueError(f"message template field {field!r} must name a tool argument")
        if name not in names:
            names.append(name)
    return names


def _uses_input_required(ctx: Any) -> bool:
    version = getattr(ctx, "protocol_version", None)
    # Protocol versions are dates, so string order is date order.
    return isinstance(version, str) and version >= "2026-07-28"


def build_resolve(
    confirmer: Any,
    message: Any,
    *,
    action: str,
    args: Optional[Sequence[str]],
    subject: Optional[Callable[[Any], str]],
) -> Any:
    sdk = _sdk()
    if not action:
        raise ValueError("action is required")
    if callable(message):
        if args is None:
            raise ValueError("pass args=[...] when message is a function")
        render: Callable[[Dict[str, Any]], str] = lambda values: str(message(**values))
    elif isinstance(message, str):
        render = lambda values: message.format(**values)
    else:
        raise TypeError("message must be a str template or a function")
    names = list(args) if args is not None else _template_fields(message)
    token_param = confirmer.token_param
    for name in names + [token_param]:
        if not name.isidentifier() or name in (_CTX, _ANSWER):
            raise ValueError(f"{name!r} is not a usable tool argument name")
    if token_param in names:
        raise ValueError(f"{token_param!r} is the token parameter; leave it out of args")

    def split(kw: Dict[str, Any]) -> Dict[str, Any]:
        return {n: kw[n] for n in names}

    async def ask(**kw: Any) -> Any:
        ctx = kw[_CTX]
        values = split(kw)
        text = render(values)
        if (
            confirmer.mode != "token"
            and _uses_input_required(ctx)
            and client_supports_elicitation(ctx)
        ):
            return sdk.Elicit(text, confirmation_schema())
        how = await confirmer(
            ctx,
            text,
            action=action,
            args=values,
            token=kw.get(token_param) or None,
            subject=subject(ctx) if subject is not None else "",
        )
        return _Done(how)

    async def check(**kw: Any) -> str:
        outcome = kw[_ANSWER]
        text = render(split(kw))
        data = getattr(outcome, "data", None)
        if isinstance(data, _Done):
            return data.how
        return interpret(getattr(outcome, "action", None), data, text)

    by_name = [inspect.Parameter(n, inspect.Parameter.KEYWORD_ONLY) for n in names]
    ctx_param = inspect.Parameter(_CTX, inspect.Parameter.KEYWORD_ONLY, annotation=sdk.Context)
    ask.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [ctx_param, *by_name, inspect.Parameter(token_param, inspect.Parameter.KEYWORD_ONLY)]
    )
    ask.__annotations__ = {_CTX: sdk.Context}
    answer_type = Annotated[sdk.ElicitationResult, sdk.Resolve(ask)]
    check.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [inspect.Parameter(_ANSWER, inspect.Parameter.KEYWORD_ONLY, annotation=answer_type), *by_name]
    )
    check.__annotations__ = {_ANSWER: answer_type, "return": str}
    # Distinct qualnames keep the SDK's wire keys readable and stable across workers.
    ask.__qualname__ = f"askfirst.{action}.ask"
    check.__qualname__ = f"askfirst.{action}.check"
    return sdk.Resolve(check)


class _Done:
    """A confirmation finished outside the elicitation marker (token or legacy prompt)."""

    __slots__ = ("how",)

    def __init__(self, how: str) -> None:
        self.how = how
