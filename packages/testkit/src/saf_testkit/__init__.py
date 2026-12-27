"""Development tools for end-to-end tests that drive a real Claude agent against ``saf-mcp-server``.

Claude (through the Claude Code CLI bundled with the Claude Agent SDK and the owner's subscription
token, never an API key) talks to the MCP server over stdio. The guards against extra payment stop
a session whose billing cannot be verified. Not part of the product: no product package may import
or depend on it (``scripts/check_repo_boundaries.py``).
"""

__version__ = "0.1.0"
