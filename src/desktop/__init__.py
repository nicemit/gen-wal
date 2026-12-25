"""Desktop wallpaper backend selection and capability model."""
from __future__ import annotations

import os
from typing import Mapping

from src.desktop.base import (
    CAPABILITY_NAMES,
    CAP_APPLY_WALLPAPER,
    CAP_DISPLAY_INFO,
    CAP_MULTIPLE_DISPLAYS,
    CAP_READ_CURRENT_WALLPAPER,
    CAP_RESOLVE_LOCAL_BACKGROUND,
    CAP_RESTORE_CONFIGURATION,
    BackendCapabilityError,
    BackendError,
    WallpaperBackend,
    unavailable_capabilities,
)
from src.desktop.gnome import GnomeBackend
from src.desktop.kde import KdePlasmaBackend
from src.desktop.models import DisplayInfo
from src.desktop.unsupported import UnsupportedBackend

# Insertion order is the auto-detection preference order. Each backend owns
# its own desktop-session detection in ``is_available`` so the registry stays
# desktop-agnostic and new backends only need to be added here.
BACKENDS = {
    "kde": KdePlasmaBackend,
    "gnome": GnomeBackend,
}


def detect_backend(
    env: Mapping[str, str] | None = None,
    preferred: str | None = None,
) -> WallpaperBackend | None:
    """Detect the wallpaper backend for the current session.

    Returns ``None`` when no supported backend is available so callers can
    report a clear, non-destructive error.
    """
    env_map: dict[str, str] = dict(os.environ if env is None else env)
    preferred = (preferred or "auto").lower()

    if preferred not in ("auto", ""):
        backend_cls = BACKENDS.get(preferred)
        if backend_cls is None:
            return None
        if not backend_cls.is_available(env_map):
            return None
        return backend_cls(env_map)

    for backend_cls in BACKENDS.values():
        if backend_cls.matches_session(env_map) and backend_cls.is_available(env_map):
            return backend_cls(env_map)
    return None


__all__ = [
    "BACKENDS",
    "CAPABILITY_NAMES",
    "CAP_APPLY_WALLPAPER",
    "CAP_DISPLAY_INFO",
    "CAP_MULTIPLE_DISPLAYS",
    "CAP_READ_CURRENT_WALLPAPER",
    "CAP_RESOLVE_LOCAL_BACKGROUND",
    "CAP_RESTORE_CONFIGURATION",
    "BackendCapabilityError",
    "BackendError",
    "DisplayInfo",
    "GnomeBackend",
    "KdePlasmaBackend",
    "UnsupportedBackend",
    "WallpaperBackend",
    "detect_backend",
    "unavailable_capabilities",
]
