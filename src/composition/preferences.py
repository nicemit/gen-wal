"""Composition and visual preferences, separate from content documents."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from src.content.models import ContentError, normalize_types, parse_bool

PRESET_ALIASES = {
    "minimal": "minimal",
    "editorial": "editorial",
    "artistic": "artistic",
    "futuristic": "futuristic",
    "futuristic/cyberpunk": "futuristic",
    "futuristic-cyberpunk": "futuristic",
    "cyberpunk": "futuristic",
    "cyber": "futuristic",
    "photography": "photography",
    "photo": "photography",
    "photographic": "photography",
}
SUPPORTED_PRESETS = ("minimal", "editorial", "artistic", "futuristic", "photography")
ALIGNMENTS = ("left", "center", "right")


def normalize_preset(value: Any) -> str:
    text = str(value).strip().lower() if value is not None else ""
    canonical = PRESET_ALIASES.get(text)
    if canonical is None:
        raise ContentError(
            f"Unknown composition preset '{value}'. Supported presets: "
            f"{', '.join(SUPPORTED_PRESETS)}"
        )
    return canonical


def _parse_positive(value: Any, name: str, *, allow_zero: bool = False) -> float:
    if isinstance(value, bool) or value is None:
        raise ContentError(f"Invalid {name}: {value!r}")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ContentError(f"Invalid {name}: {value!r}") from exc
    if number < 0 or (number == 0 and not allow_zero):
        qualifier = "non-negative" if allow_zero else "positive"
        raise ContentError(f"{name} must be {qualifier}, got {value!r}")
    return number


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
class TypographyPreferences:
    """Optional user overrides on top of a preset's typography system.

    All sizes are design values relative to a 1080p short-edge canvas and are
    scaled automatically for other resolutions. ``scale`` multiplies the
    preset's overall typographic scale; ``title_scale``, ``body_scale`` and
    ``label_scale`` adjust individual roles. ``base_size`` optionally replaces
    the preset's design body size. ``None`` means "use the preset value".
    """

    family: str | None = None
    display_family: str | None = None
    body_family: str | None = None
    label_family: str | None = None
    weight: str | None = None
    display_weight: str | None = None
    body_weight: str | None = None
    label_weight: str | None = None
    scale: float = 1.0
    base_size: float | None = None
    title_scale: float = 1.0
    body_scale: float = 1.0
    label_scale: float = 1.0
    line_height: float | None = None
    letter_spacing: float | None = None
    title_letter_spacing: float | None = None
    label_letter_spacing: float | None = None
    alignment: str | None = None
    wrap: str = "normal"

    def __post_init__(self) -> None:
        for attr in (
            "family",
            "display_family",
            "body_family",
            "label_family",
            "weight",
            "display_weight",
            "body_weight",
            "label_weight",
        ):
            value = getattr(self, attr)
            if value is not None:
                value = str(value).strip() or None
                setattr(self, attr, value)
        self.scale = _parse_positive(self.scale, "typography.scale")
        self.title_scale = _parse_positive(self.title_scale, "typography.title_scale")
        self.body_scale = _parse_positive(self.body_scale, "typography.body_scale")
        self.label_scale = _parse_positive(self.label_scale, "typography.label_scale")
        if self.base_size is not None:
            self.base_size = _parse_positive(self.base_size, "typography.base_size")
        if self.line_height is not None:
            self.line_height = _parse_positive(self.line_height, "typography.line_height")
            if self.line_height < 0.7 or self.line_height > 4.0:
                raise ContentError("typography.line_height must be between 0.7 and 4.0")
        for attr, label in (
            ("letter_spacing", "typography.letter_spacing"),
            ("title_letter_spacing", "typography.title_letter_spacing"),
            ("label_letter_spacing", "typography.label_letter_spacing"),
        ):
            value = getattr(self, attr)
            if value is not None:
                number = _parse_positive(value, label, allow_zero=True)
                if number > 1.0:
                    raise ContentError(f"{label} must be between 0 and 1 (em)")
                setattr(self, attr, number)
        if self.alignment is not None:
            align = str(self.alignment).strip().lower()
            if align not in ALIGNMENTS:
                raise ContentError(
                    f"Invalid typography.alignment {self.alignment!r}; "
                    f"expected one of {', '.join(ALIGNMENTS)}"
                )
            self.alignment = align
        wrap = str(self.wrap or "normal").strip().lower()
        if wrap not in ("normal", "balanced"):
            raise ContentError(
                f"Invalid typography.wrap {self.wrap!r}; expected 'normal' or 'balanced'"
            )
        self.wrap = wrap

    def to_dict(self) -> dict[str, Any]:
        return {
            "family": self.family,
            "display_family": self.display_family,
            "body_family": self.body_family,
            "label_family": self.label_family,
            "weight": self.weight,
            "display_weight": self.display_weight,
            "body_weight": self.body_weight,
            "label_weight": self.label_weight,
            "scale": self.scale,
            "base_size": self.base_size,
            "title_scale": self.title_scale,
            "body_scale": self.body_scale,
            "label_scale": self.label_scale,
            "line_height": self.line_height,
            "letter_spacing": self.letter_spacing,
            "title_letter_spacing": self.title_letter_spacing,
            "label_letter_spacing": self.label_letter_spacing,
            "alignment": self.alignment,
            "wrap": self.wrap,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "TypographyPreferences":
        if data is None:
            return cls()
        if not isinstance(data, Mapping):
            raise ContentError("composition.typography must be an object")
        return cls(
            family=data.get("family", data.get("base_family")),
            display_family=data.get("display_family", data.get("title_family")),
            body_family=data.get("body_family", data.get("item_family")),
            label_family=data.get("label_family"),
            weight=data.get("weight", data.get("base_weight")),
            display_weight=data.get("display_weight", data.get("title_weight")),
            body_weight=data.get("body_weight", data.get("item_weight")),
            label_weight=data.get("label_weight"),
            scale=data.get("scale", 1.0),
            base_size=data.get("base_size", data.get("body_size")),
            title_scale=data.get("title_scale", 1.0),
            body_scale=data.get("body_scale", data.get("item_scale", 1.0)),
            label_scale=data.get("label_scale", 1.0),
            line_height=data.get("line_height"),
            letter_spacing=data.get(
                "letter_spacing", data.get("tracking", data.get("body_letter_spacing"))
            ),
            title_letter_spacing=data.get(
                "title_letter_spacing", data.get("title_tracking")
            ),
            label_letter_spacing=data.get(
                "label_letter_spacing", data.get("label_tracking")
            ),
            alignment=data.get("alignment", data.get("align")),
            wrap=data.get("wrap", "normal"),
        )


@dataclass
class ContrastPreferences:
    """Automatic contrast/scrim handling preferences."""

    enabled: bool = True
    min_ratio: float = 4.5
    tone: str = "auto"
    scrim: float | None = None
    shadow: bool = True

    def __post_init__(self) -> None:
        self.enabled = parse_bool(self.enabled, "contrast.enabled")
        self.min_ratio = _parse_positive(self.min_ratio, "contrast.min_ratio")
        if self.min_ratio < 1.0:
            raise ContentError("contrast.min_ratio must be at least 1.0")
        tone = str(self.tone or "auto").strip().lower()
        if tone not in ("auto", "dark", "light"):
            raise ContentError(
                f"Invalid contrast.tone {self.tone!r}; expected auto, dark or light"
            )
        self.tone = tone
        if self.scrim is not None:
            strength = _parse_positive(self.scrim, "contrast.scrim", allow_zero=True)
            if strength > 1.0:
                raise ContentError("contrast.scrim must be between 0 and 1")
            self.scrim = strength
        self.shadow = parse_bool(self.shadow, "contrast.shadow")

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "min_ratio": self.min_ratio,
            "tone": self.tone,
            "scrim": self.scrim,
            "shadow": self.shadow,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ContrastPreferences":
        if data is None:
            return cls()
        if not isinstance(data, Mapping):
            raise ContentError("composition.contrast must be an object")
        return cls(
            enabled=data.get("enabled", True),
            min_ratio=data.get("min_ratio", data.get("minimum_ratio", 4.5)),
            tone=data.get("tone", "auto"),
            scrim=data.get("scrim", data.get("strength")),
            shadow=data.get("shadow", True),
        )


@dataclass
class CompositionPreferences:
    """Preferences for composing wallpaper content and presentation.

    Source selection determines which content providers are combined. Visual
    preferences (``preset``, typography, safe areas, contrast, layout, theme,
    ``include_done`` and ``max_items``) are intentionally never stored on a
    ``ContentDocument``.
    """

    sources: list[ContentSourcePreference] = field(default_factory=list)
    layout: str = "minimal"
    theme: str = "minimal"
    include_done: bool = False
    max_items: int | None = None
    preset: str = "minimal"
    typography: TypographyPreferences = field(default_factory=TypographyPreferences)
    safe_area: dict[str, Any] = field(default_factory=dict)
    contrast: ContrastPreferences = field(default_factory=ContrastPreferences)
    show_title: bool = True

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
        self.preset = normalize_preset(self.preset)
        if not isinstance(self.typography, TypographyPreferences):
            self.typography = TypographyPreferences.from_dict(self.typography)
        if self.safe_area is None:
            self.safe_area = {}
        if not isinstance(self.safe_area, Mapping):
            raise ContentError("composition.safe_area must be an object")
        self.safe_area = dict(self.safe_area)
        if not isinstance(self.contrast, ContrastPreferences):
            self.contrast = ContrastPreferences.from_dict(self.contrast)
        self.show_title = parse_bool(self.show_title, "show_title")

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
            "preset": self.preset,
            "typography": self.typography.to_dict(),
            "safe_area": dict(self.safe_area),
            "contrast": self.contrast.to_dict(),
            "show_title": self.show_title,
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
        layout = data.get("layout", "minimal")
        raw_preset = data.get("preset")
        if raw_preset is None:
            raw_preset = "editorial" if str(layout).lower() == "centered" else "minimal"
        return cls(
            sources=sources,
            layout=layout,
            theme=data.get("theme", "minimal"),
            include_done=data.get("include_done", False),
            max_items=data.get("max_items"),
            preset=raw_preset,
            typography=data.get("typography", {}),
            safe_area=data.get("safe_area", {}),
            contrast=data.get("contrast", {}),
            show_title=data.get("show_title", True),
        )

    @classmethod
    def from_config(cls, config: Mapping[str, Any] | None) -> "CompositionPreferences":
        """Build preferences from a Gen-Wal config.

        Content source selection lives under ``content.sources``. Visual
        preferences live under ``composition`` and fall back to legacy
        top-level keys (``layout``, ``layout_hint``, ``theme``). If no preset
        is configured, ``layout: centered`` maps to the ``editorial`` preset
        and everything else to ``minimal`` for backward compatibility.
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
        raw_preset = composition_cfg.get("preset")
        if raw_preset is None:
            raw_preset = "editorial" if str(layout).strip().lower() == "centered" else "minimal"
        else:
            raw_preset = normalize_preset(raw_preset)
        return cls(
            sources=[ContentSourcePreference.from_dict(item) for item in raw_sources],
            layout=layout,
            theme=theme,
            include_done=composition_cfg.get("include_done", False),
            max_items=composition_cfg.get("max_items"),
            preset=raw_preset,
            typography=composition_cfg.get("typography", {}),
            safe_area=composition_cfg.get(
                "safe_area", composition_cfg.get("safe_areas", {})
            ),
            contrast=composition_cfg.get("contrast", {}),
            show_title=composition_cfg.get("show_title", True),
        )
