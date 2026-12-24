"""Fallback backend used when no supported desktop integration is available."""
from __future__ import annotations

from typing import Any

from src.desktop.base import BackendError, WallpaperBackend
from src.desktop.models import DisplayInfo


class UnsupportedBackend(WallpaperBackend):
    id = "unsupported"
    label = "Unsupported desktop"

    def __init__(self, desktop: str = ""):
        self.desktop = desktop or "Unknown"

    @classmethod
    def is_available(cls, env: dict[str, str] | None = None) -> bool:
        return True

    @property
    def message(self) -> str:
        return f"OS '{self.desktop}' wallpaper setting not fully supported yet."

    def _fail(self):
        raise BackendError(self.message)

    def get_displays(self) -> list[DisplayInfo]:
        return []

    def get_snapshot(self, display: DisplayInfo) -> dict[str, Any]:
        self._fail()

    def set_wallpaper(self, image_path: str, display: DisplayInfo) -> None:
        self._fail()

    def restore_snapshot(self, snapshot: dict[str, Any], display: DisplayInfo) -> None:
        self._fail()

    def path_from_snapshot(self, snapshot: dict[str, Any]) -> str | None:
        return None
