"""Desktop wallpaper backend selection."""
from __future__ import annotations

import os
from typing import Mapping

from src.desktop.base import BackendError, WallpaperBackend
from src.desktop.gnome import GnomeBackend
from src.desktop.kde import KdePlasmaBackend
from src.desktop.models import DisplayInfo
from src.desktop.unsupported import UnsupportedBackend

BACKENDS = {
    "kde": KdePlasmaBackend,
    "gnome": GnomeBackend,
}


def is_kde_session(env: Mapping[str, str]) -> bool:
    desktop = env.get("XDG_CURRENT_DESKTOP", "").strip()
    if desktop:
        return "KDE" in desktop.upper()
    if env.get("KDE_FULL_SESSION", "").lower() in ("true", "1"):
        return True
    if env.get("KDE_SESSION_VERSION"):
        return True
    return False


def is_gnome_session(env: Mapping[str, str]) -> bool:
    desktop = env.get("XDG_CURRENT_DESKTOP", "")
    lowered = desktop.lower()
    return (
        "gnome" in lowered
        or "unity" in lowered
        or "ubuntu" in lowered
    )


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

    # KDE Plasma is the primary target; GNOME is the secondary backend.
    if is_kde_session(env_map):
        if KdePlasmaBackend.is_available(env_map):
            return KdePlasmaBackend(env_map)
        return None
    if is_gnome_session(env_map):
        if GnomeBackend.is_available(env_map):
            return GnomeBackend(env_map)
        return None
    return None


__all__ = [
    "BACKENDS",
    "BackendError",
    "DisplayInfo",
    "GnomeBackend",
    "KdePlasmaBackend",
    "UnsupportedBackend",
    "WallpaperBackend",
    "detect_backend",
    "is_gnome_session",
    "is_kde_session",
]
