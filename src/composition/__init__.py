"""Composition layer: preferences, safe areas, fonts and rendering engine."""
from __future__ import annotations

from src.composition.preferences import (
    CompositionPreferences,
    ContentSourcePreference,
    ContrastPreferences,
    TypographyPreferences,
)

__all__ = [
    "CompositionPreferences",
    "ContentSourcePreference",
    "ContrastPreferences",
    "TypographyPreferences",
    "CompositionEngine",
    "CompositionResult",
    "render_document",
    "SafeArea",
    "resolve_safe_area",
    "get_preset",
    "PRESETS",
]

_LAZY = {
    "CompositionEngine": ("src.composition.engine", "CompositionEngine"),
    "CompositionResult": ("src.composition.engine", "CompositionResult"),
    "render_document": ("src.composition.engine", "render_document"),
    "SafeArea": ("src.composition.safe_areas", "SafeArea"),
    "resolve_safe_area": ("src.composition.safe_areas", "resolve_safe_area"),
    "get_preset": ("src.composition.presets", "get_preset"),
    "PRESETS": ("src.composition.presets", "PRESETS"),
}


def __getattr__(name: str):
    if name in _LAZY:
        module_name, attr = _LAZY[name]
        module = __import__(module_name, fromlist=[attr])
        return getattr(module, attr)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
