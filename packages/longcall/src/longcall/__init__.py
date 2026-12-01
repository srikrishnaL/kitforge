"""Keep slow MCP tool calls from failing on the client's timeout."""

from .keeper import RESULT_TOOL, Keeper

__version__ = "0.1.0"
__all__ = ["Keeper", "RESULT_TOOL", "run", "__version__"]


def run(command, **options):  # type: ignore[no-untyped-def]
    """Run ``command`` (a stdio MCP server) behind the proxy; see :func:`longcall.proxy.run`."""
    from .proxy import run as _run

    return _run(command, **options)
