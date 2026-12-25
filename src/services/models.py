"""Structured, JSON-serializable results returned by application services."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class GenerationResult:
    path: str
    preview: bool = False
    width: int = 0
    height: int = 0
    seed: int = 0
    seed_config: Any = "auto"
    theme: str = "minimal"
    layout: str = "minimal"
    palette_provider: str = "system_theme"
    image_provider: str = "ai"
    quote_provider: str = "ai"
    color_mode: str = "balanced"
    quote: str = ""
    content_providers: list[str] = field(default_factory=list)
    preset: str = "minimal"
    composition: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ApplyResult:
    applied: bool
    path: str
    backend: str = ""
    display_id: str = ""
    display: dict[str, Any] | None = None
    previous_captured: bool = False
    preserved_previous: bool = False
    error: str | None = None
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class UnsetResult:
    restored: bool
    restored_path: str | None = None
    backend: str = ""
    display_id: str = ""
    reason: str = ""
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WallpaperStatus:
    supported: bool = False
    backend: str = "unsupported"
    backend_label: str = "Unsupported desktop"
    display: dict[str, Any] | None = None
    active_path: str | None = None
    tracked_path: str | None = None
    applied_by_genwal: bool = False
    previous_available: bool = False
    previous_path: str | None = None
    state_version: int = 1
    message: str = ""
    displays: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
