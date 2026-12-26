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
    wallpaper_id: str = ""
    content_mode: str = ""
    content_summary: dict[str, Any] = field(default_factory=dict)
    background: dict[str, Any] = field(default_factory=dict)
    generation_status: str = "completed"
    application_status: str = "not_applied"
    refresh_of: str = ""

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
    capability: str = ""
    message: str = ""
    wallpaper_id: str = ""
    background: dict[str, Any] = field(default_factory=dict)
    original_background: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class UnsetResult:
    restored: bool
    restored_path: str | None = None
    backend: str = ""
    display_id: str = ""
    reason: str = ""
    capability: str = ""
    message: str = ""
    restored_snapshot: dict[str, Any] = field(default_factory=dict)
    restored_plugin: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ComposeResult:
    composed: bool
    wallpaper_id: str = ""
    path: str = ""
    width: int = 0
    height: int = 0
    preset: str = "minimal"
    content_summary: dict[str, Any] = field(default_factory=dict)
    background: dict[str, Any] = field(default_factory=dict)
    original_background: dict[str, Any] = field(default_factory=dict)
    generation_status: str = "completed"
    application_status: str = "not_applied"
    applied: bool = False
    error: str | None = None
    message: str = ""
    result: dict[str, Any] = field(default_factory=dict)
    source_wallpaper_id: str = ""
    revision: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RefreshResult:
    refreshed: bool
    wallpaper_id: str = ""
    path: str = ""
    width: int = 0
    height: int = 0
    preset: str = "minimal"
    content_summary: dict[str, Any] = field(default_factory=dict)
    background: dict[str, Any] = field(default_factory=dict)
    original_background: dict[str, Any] = field(default_factory=dict)
    refresh_of: str = ""
    generation_status: str = "completed"
    application_status: str = "not_applied"
    applied: bool = False
    adjustments: dict[str, Any] = field(default_factory=dict)
    message: str = ""
    result: dict[str, Any] = field(default_factory=dict)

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
    capabilities: dict[str, bool] = field(default_factory=dict)
    displays: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
