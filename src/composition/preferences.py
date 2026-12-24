"""Composition and visual preferences, separate from content documents."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from src.content.models import ContentError, normalize_types, parse_bool


@dataclass
class ContentSourcePreference:
    """One content source in a composition.

    Multiple sources may be enabled at once; the content service combines them
    in declaration order. ``limit`` applies per source. ``types`` optionally
    restricts that source to specific content types.
    """

    provider: str
    enabled: bool = True
    limit: int | None = None
    types: tuple[str, ...] = ()
    options: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.provider = str(self.provider).strip() if self.provider is not None else ""
        if not self.provider:
            raise ContentError("Content source provider must not be empty")
        self.enabled = parse_bool(self.enabled, "enabled")
        self.types = normalize_types(self.types)
        if self.limit is not None:
            if isinstance(self.limit, bool) or not isinstance(self.limit, int):
                raise ContentError(f"Invalid source limit: {self.limit!r}")
            if self.limit < 0:
                raise ContentError("Source limit must not be negative")
        if self.options is None:
            self.options = {}
        if not isinstance(self.options, dict):
            raise ContentError("Content source options must be an object")

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "enabled": self.enabled,
            "limit": self.limit,
            "types": list(self.types),
            "options": dict(self.options),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ContentSourcePreference":
        if isinstance(data, str):
            return cls(provider=data)
        if not isinstance(data, dict):
            raise ContentError("Content source must be a provider name or object")
        provider = data.get("provider", data.get("name", ""))
        return cls(
            provider=provider,
            enabled=data.get("enabled", True),
            limit=data.get("limit"),
            types=data.get("types", ()),
            options=data.get("options", {}),
        )


@dataclass
class CompositionPreferences:
    """Preferences for composing wallpaper content and presentation.

    Source selection determines which content providers are combined.
    ``layout``, ``theme``, ``include_done`` and ``max_items`` are display /
    composition preferences and are intentionally never stored on a
    ``ContentDocument``.
    """

    sources: list[ContentSourcePreference] = field(default_factory=list)
    layout: str = "minimal"
    theme: str = "minimal"
    include_done: bool = False
    max_items: int | None = None

    def __post_init__(self) -> None:
        self.sources = [
            source
            if isinstance(source, ContentSourcePreference)
            else ContentSourcePreference.from_dict(source)
            for source in (self.sources or [])
        ]
        self.layout = str(self.layout or "minimal")
        self.theme = str(self.theme or "minimal")
        self.include_done = parse_bool(self.include_done, "include_done")
        if self.max_items is not None:
            if isinstance(self.max_items, bool) or not isinstance(self.max_items, int):
                raise ContentError(f"Invalid max_items: {self.max_items!r}")
            if self.max_items < 0:
                raise ContentError("max_items must not be negative")

    @property
    def enabled_sources(self) -> list[ContentSourcePreference]:
        return [source for source in self.sources if source.enabled]

    @property
    def has_enabled_sources(self) -> bool:
        return bool(self.enabled_sources)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sources": [source.to_dict() for source in self.sources],
            "layout": self.layout,
            "theme": self.theme,
            "include_done": self.include_done,
            "max_items": self.max_items,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "CompositionPreferences":
        if not isinstance(data, dict):
            raise ContentError("Composition preferences must be an object")
        sources = data.get("sources", [])
        if sources is None:
            sources = []
        if not isinstance(sources, list):
            raise ContentError("Composition sources must be a list")
        return cls(
            sources=sources,
            layout=data.get("layout", "minimal"),
            theme=data.get("theme", "minimal"),
            include_done=data.get("include_done", False),
            max_items=data.get("max_items"),
        )

    @classmethod
    def from_config(cls, config: Mapping[str, Any] | None) -> "CompositionPreferences":
        """Build preferences from a Gen-Wal config.

        Content source selection lives under ``content.sources``. Visual
        preferences live under ``composition`` and fall back to legacy
        top-level keys (``layout``, ``layout_hint``, ``theme``).
        """
        config = config or {}
        content_cfg = config.get("content", {})
        if not isinstance(content_cfg, Mapping):
            content_cfg = {}
        raw_sources = content_cfg.get("sources", [])
        if raw_sources is None:
            raw_sources = []
        if not isinstance(raw_sources, list):
            raise ContentError("Config 'content.sources' must be a list")

        composition_cfg = config.get("composition", {})
        if not isinstance(composition_cfg, Mapping):
            composition_cfg = {}

        layout = composition_cfg.get(
            "layout",
            config.get("layout", config.get("layout_hint", "minimal")),
        )
        theme = composition_cfg.get("theme", config.get("theme", "minimal"))
        return cls(
            sources=[ContentSourcePreference.from_dict(item) for item in raw_sources],
            layout=layout,
            theme=theme,
            include_done=composition_cfg.get("include_done", False),
            max_items=composition_cfg.get("max_items"),
        )
