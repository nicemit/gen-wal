"""Optional MCP server entry point.

The official Python MCP SDK (``mcp>=2,<3``) is an optional dependency. This
package deliberately does not import the SDK at module import time so the base
Gen-Wal install and CLI continue to work without it.
"""
from __future__ import annotations

import os
import shlex
import sys

_REQUIREMENTS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "requirements-mcp.txt",
)

MCP_INSTALL_HINT = (
    "Gen-Wal MCP support is not installed (it is optional and needs the "
    "'mcp' package, mcp>=2,<3).\n"
    "Install it into Gen-Wal's environment with:\n"
    f"  {shlex.quote(sys.executable)} -m pip install -r {shlex.quote(_REQUIREMENTS)}\n"
    "or re-run the installer with MCP enabled:\n"
    "  curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --mcp"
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
