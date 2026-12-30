"""Stop MCP clients rejecting tool results that don't match the tool's outputSchema."""

from .core import Fit, Guarded, guard, problems, relax, repair

__version__ = "0.2.0"
__all__ = ["Fit", "Guarded", "guard", "problems", "relax", "repair", "__version__"]
