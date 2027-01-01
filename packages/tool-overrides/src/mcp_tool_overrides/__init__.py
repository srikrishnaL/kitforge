"""Hide, rename and redescribe an MCP server's tools, and pin their arguments, for any client."""

from .core import Overrides, Rule, RulesError, estimate_tokens, shorten

__version__ = "0.1.0"
__all__ = ["Overrides", "Rule", "RulesError", "estimate_tokens", "shorten", "__version__"]
