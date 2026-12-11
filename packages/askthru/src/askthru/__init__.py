"""Let MCP servers ask the user questions (elicitation) in clients that can't show them."""

from .bridge import ANSWER_TOOL, Bridge, client_modes
from .forms import check, describe

__version__ = "0.1.0"
__all__ = ["ANSWER_TOOL", "Bridge", "check", "client_modes", "describe", "run", "__version__"]


def run(command, **options):  # type: ignore[no-untyped-def]
    """Run ``command`` (a stdio MCP server) behind the bridge; see :func:`askthru.proxy.run`."""
    from .proxy import run as _run

    return _run(command, **options)
