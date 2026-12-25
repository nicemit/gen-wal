"""Fallback backend used when no supported desktop integration is available."""
from __future__ import annotations

from typing import Any

from src.desktop.base import (
    CAP_APPLY_WALLPAPER,
    CAP_DISPLAY_INFO,
    CAP_READ_CURRENT_WALLPAPER,
    CAP_RESTORE_CONFIGURATION,
    BackendCapabilityError,
    WallpaperBackend,
    unavailable_capabilities,
)
from src.desktop.models import DisplayInfo


class UnsupportedBackend(WallpaperBackend):
    id = "unsupported"
    label = "Unsupported desktop"
    CAPABILITIES = unavailable_capabilities()

    def __init__(self, desktop: str = ""):
        self.desktop = desktop or "Unknown"

    @classmethod
    def is_available(cls, env: dict[str, str] | None = None) -> bool:
        return True

    @property
    def message(self) -> str:
        return f"OS '{self.desktop}' wallpaper setting not fully supported yet."

    def _fail(self, capability: str):
        raise BackendCapabilityError(self.id, capability, self.message)

    def get_displays(self) -> list[DisplayInfo]:
        self._fail(CAP_DISPLAY_INFO)

    def get_snapshot(self, display: DisplayInfo) -> dict[str, Any]:
        self._fail(CAP_READ_CURRENT_WALLPAPER)

    def set_wallpaper(self, image_path: str, display: DisplayInfo) -> None:
        self._fail(CAP_APPLY_WALLPAPER)

    def restore_snapshot(self, snapshot: dict[str, Any], display: DisplayInfo) -> None:
        self._fail(CAP_RESTORE_CONFIGURATION)

    def path_from_snapshot(self, snapshot: dict[str, Any]) -> str | None:
        return None
