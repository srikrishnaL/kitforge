"""Keep MCP server API keys in the OS keyring instead of plaintext client configs."""

from .expand import MissingSecrets, expand, parse_env_file, resolve

__version__ = "0.2.0"
__all__ = ["MissingSecrets", "expand", "parse_env_file", "resolve", "__version__"]
