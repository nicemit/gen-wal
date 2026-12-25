"""Optional MCP server entry point.

The official Python MCP SDK (``mcp>=2,<3``) is an optional dependency. This
package deliberately does not import the SDK at module import time so the base
Gen-Wal install and CLI continue to work without it.
"""
from __future__ import annotations

import sys

MCP_INSTALL_HINT = (
    "Gen-Wal MCP support requires the optional 'mcp' package (mcp>=2,<3). "
    "Install it with: pip install 'mcp>=2,<3' "
    "(or pip install -r requirements-mcp.txt)."
)


def sdk_available() -> bool:
    """Return True when the optional MCP SDK can be imported."""
    import importlib.util

    try:
        return importlib.util.find_spec("mcp") is not None
    except (ImportError, ValueError):
        return False


def _import_server_factory():
    """Import the server builder; kept separate so missing SDK errors are clear."""
    import importlib

    module = importlib.import_module("src.mcp_server.server")
    return module.create_server


def run_stdio() -> int:
    """Run the Gen-Wal MCP server over stdio only.

    Returns a process exit code. No network transport is exposed: this entry
    point intentionally supports stdio only.
    """
    try:
        factory = _import_server_factory()
    except ImportError:
        print(MCP_INSTALL_HINT, file=sys.stderr)
        return 1

    try:
        server = factory()
        server.run(transport="stdio")
    except ImportError:
        print(MCP_INSTALL_HINT, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0


__all__ = ["MCP_INSTALL_HINT", "run_stdio", "sdk_available"]
