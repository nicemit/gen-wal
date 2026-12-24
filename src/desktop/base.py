"""Wallpaper backend interface and shared errors."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from src.desktop.models import DisplayInfo


class BackendError(RuntimeError):
    """Raised when a desktop wallpaper backend operation fails."""


class WallpaperBackend(ABC):
    """Desktop wallpaper integration boundary.

    Backends are responsible only for reading and changing the desktop
    wallpaper. Recording what was active before Gen-Wal, safe restore and
    persistence live in the application service layer.
    """

    id: str = "base"
    label: str = "Base"

    @classmethod
    @abstractmethod
    def is_available(cls, env: dict[str, str] | None = None) -> bool:
        """Return True if this backend can be used in the current session."""

    @abstractmethod
    def get_displays(self) -> list[DisplayInfo]:
        """Return known displays, primary first."""

    @abstractmethod
    def get_snapshot(self, display: DisplayInfo) -> dict[str, Any]:
        """Capture the current wallpaper configuration for *display*.

        The returned dict is JSON-serializable and understood by
        ``restore_snapshot`` and ``path_from_snapshot``.
        """

    @abstractmethod
    def set_wallpaper(self, image_path: str, display: DisplayInfo) -> None:
        """Apply *image_path* to *display*."""

    @abstractmethod
    def restore_snapshot(self, snapshot: dict[str, Any], display: DisplayInfo) -> None:
        """Restore a snapshot previously returned by ``get_snapshot``."""

    @abstractmethod
    def path_from_snapshot(self, snapshot: dict[str, Any]) -> str | None:
        """Return the active local image path if the snapshot is a plain image."""

    def get_active_wallpaper(self, display: DisplayInfo) -> str | None:
        return self.path_from_snapshot(self.get_snapshot(display))

    def primary_display(self) -> DisplayInfo | None:
        displays = self.get_displays()
        if not displays:
            return None
        for display in displays:
            if display.primary:
                return display
        return displays[0]

    def find_display(self, selector: str | int | None) -> DisplayInfo | None:
        displays = self.get_displays()
        if selector is None:
            for display in displays:
                if display.primary:
                    return display
            return displays[0] if displays else None
        if isinstance(selector, int):
            for display in displays:
                if display.index == selector:
                    return display
            return None
        for display in displays:
            if selector in (display.id, display.name) or str(display.index) == selector:
                return display
        return None
