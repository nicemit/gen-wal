"""Application services shared by the CLI and future MCP server.

Modules are imported directly (``src.services.wallpaper_service``) so config
imports of ``src.services.storage`` do not create import cycles. The public
service/models are also available lazily from this package.
"""
from __future__ import annotations

_LAZY = {
    "WallpaperService": ("src.services.wallpaper_service", "WallpaperService"),
    "GenerationResult": ("src.services.models", "GenerationResult"),
    "ApplyResult": ("src.services.models", "ApplyResult"),
    "UnsetResult": ("src.services.models", "UnsetResult"),
    "WallpaperStatus": ("src.services.models", "WallpaperStatus"),
    "ComposeResult": ("src.services.models", "ComposeResult"),
    "RefreshResult": ("src.services.models", "RefreshResult"),
    "StateStore": ("src.services.state", "StateStore"),
    "WallpaperCatalog": ("src.services.wallpaper_catalog", "WallpaperCatalog"),
    "AutomationService": (
        "src.services.automation_service",
        "AutomationService",
    ),
}


def __getattr__(name):
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(name)
    import importlib

    module = importlib.import_module(target[0])
    return getattr(module, target[1])


__all__ = list(_LAZY)
