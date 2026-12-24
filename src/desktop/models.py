"""Display model shared by desktop wallpaper backends."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class DisplayInfo:
    """A display known to a wallpaper backend.

    ``width``/``height`` are the mode resolution in pixels, ``x``/``y`` the
    layout position, and ``index`` the backend-specific screen number (Plasma
    screen number for the KDE backend). Multi-monitor backends can return one
    entry per output; Phase 1 applies to the primary display by default.
    """

    id: str
    index: int = 0
    name: str = ""
    width: int = 0
    height: int = 0
    x: int = 0
    y: int = 0
    scale: float = 1.0
    primary: bool = False
    priority: int | None = None

    def __post_init__(self):
        if not self.name:
            object.__setattr__(self, "name", self.id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "index": self.index,
            "name": self.name,
            "width": self.width,
            "height": self.height,
            "x": self.x,
            "y": self.y,
            "scale": self.scale,
            "primary": self.primary,
            "priority": self.priority,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DisplayInfo":
        return cls(
            id=str(data.get("id", "primary")),
            index=int(data.get("index", 0)),
            name=str(data.get("name") or data.get("id") or "primary"),
            width=int(data.get("width", 0)),
            height=int(data.get("height", 0)),
            x=int(data.get("x", 0)),
            y=int(data.get("y", 0)),
            scale=float(data.get("scale", 1.0)),
            primary=bool(data.get("primary", False)),
            priority=data.get("priority"),
        )
