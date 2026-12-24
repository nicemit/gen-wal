"""In-memory wallpaper backend used by service tests."""
from __future__ import annotations

import copy
from typing import Any

from src.desktop.base import BackendError, WallpaperBackend
from src.desktop.models import DisplayInfo


def plain_snapshot(path: str) -> dict[str, Any]:
    return {"plugin": "plain-image", "image": path}


class FakeBackend(WallpaperBackend):
    id = "fake"
    label = "Fake desktop"

    def __init__(self, displays=None, initial=None):
        self.displays = displays or [
            DisplayInfo(
                id="DISPLAY-1",
                index=0,
                name="DISPLAY-1",
                width=1920,
                height=1080,
                primary=True,
            )
        ]
        self.snapshots = {}
        for display in self.displays:
            snap = (initial or {}).get(display.id, plain_snapshot("/previous/wallpaper.jpg"))
            self.snapshots[display.id] = copy.deepcopy(snap)
        self.set_calls: list[tuple[str, str]] = []
        self.restore_calls: list[tuple[dict, str]] = []
        self.fail_get_snapshot = False
        self.fail_set = False
        self.fail_restore = False

    @classmethod
    def is_available(cls, env=None) -> bool:
        return True

    def get_displays(self) -> list[DisplayInfo]:
        return list(self.displays)

    def get_snapshot(self, display: DisplayInfo) -> dict[str, Any]:
        if self.fail_get_snapshot:
            raise BackendError("snapshot failed")
        return copy.deepcopy(self.snapshots[display.id])

    def set_wallpaper(self, image_path: str, display: DisplayInfo) -> None:
        if self.fail_set:
            raise BackendError("set failed")
        self.set_calls.append((image_path, display.id))
        self.snapshots[display.id] = plain_snapshot(image_path)

    def restore_snapshot(self, snapshot: dict[str, Any], display: DisplayInfo) -> None:
        if self.fail_restore:
            raise BackendError("restore failed")
        self.restore_calls.append((copy.deepcopy(snapshot), display.id))
        self.snapshots[display.id] = copy.deepcopy(snapshot)

    def path_from_snapshot(self, snapshot: dict[str, Any]) -> str | None:
        if isinstance(snapshot, dict) and snapshot.get("plugin") == "plain-image":
            return snapshot.get("image")
        return None

    def force_snapshot(self, display_id: str, snapshot: dict[str, Any]) -> None:
        """Simulate the user changing the wallpaper outside Gen-Wal."""
        self.snapshots[display_id] = copy.deepcopy(snapshot)
