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
HORIZONTAL_POSITIONS = ("left", "center", "right")
VERTICAL_POSITIONS = ("top", "center", "bottom")
COLUMN_CHOICES = ("auto", 1, 2, 3)

# Version 1 is the original layout system and is kept only so that catalog
# wallpapers created with it refresh identically. Version 2 is the adaptive
# layout system used for everything new.
DESIGN_VERSION = 2
DESIGN_VERSIONS = (1, 2)

# Composition fields that callers (config, CLI, MCP, creation overrides) may
# change. ``sources`` is managed through ``content.sources`` instead.
COMPOSITION_FIELDS = (
    "preset",
    "show_title",
    "include_done",
    "max_items",
    "typography",
    "position",
    "spacing",
    "max_width",
    "columns",
    "safe_area",
    "contrast",
    "layout",
    "theme",
    "design_version",
)
NESTED_COMPOSITION_FIELDS = ("typography", "position", "spacing", "safe_area", "contrast")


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


def _parse_number_text(text: str, name: str) -> float:
    try:
        return float(text)
    except ValueError as exc:
        raise ContentError(f"Invalid {name}: {text!r}") from exc


def parse_length(
    value: Any, name: str, *, allow_negative: bool = False, allow_zero: bool = True
) -> float | str:
    """Validate a composition length and return its canonical form.

    Accepted forms:
      - a number: reference pixels on a 1080p canvas, scaled to the display;
      - ``"<n>px"``: exact device pixels;
      - ``"<n>%"``: percent of the canvas width (horizontal) or height (vertical).
    """
    if isinstance(value, bool) or value is None:
        raise ContentError(f"Invalid {name}: {value!r}")
    if isinstance(value, (int, float)):
        number = float(value)
        canonical: float | str = number
    elif isinstance(value, str):
        text = value.strip().lower()
        if text.endswith("%"):
            number = _parse_number_text(text[:-1].strip(), name)
            if abs(number) > 100:
                raise ContentError(f"{name} percentage must be between -100% and 100%")
            canonical = f"{number:g}%"
        elif text.endswith("px"):
            number = _parse_number_text(text[:-2].strip(), name)
            canonical = f"{number:g}px"
        else:
            number = _parse_number_text(text, name)
            canonical = number
    else:
        raise ContentError(f"Invalid {name}: {value!r}")
    if number < 0 and not allow_negative:
        raise ContentError(f"{name} must not be negative, got {value!r}")
    if number == 0 and not allow_zero:
        raise ContentError(f"{name} must be positive, got {value!r}")
    if abs(number) > 20000:
        raise ContentError(f"{name} is out of range: {value!r}")
    return canonical


def resolve_length(value: float | str, dimension: float, ref_scale: float) -> float:
    """Convert a canonical length (see :func:`parse_length`) into device pixels."""
    if isinstance(value, str):
        if value.endswith("%"):
            return dimension * float(value[:-1]) / 100.0
        if value.endswith("px"):
            return float(value[:-2])
        return float(value) * ref_scale
    return float(value) * ref_scale


def parse_font_size(value: Any, name: str) -> float | str:
    """Validate a font size: reference pixels (number) or exact ``"<n>px"``."""
    if isinstance(value, str) and value.strip().endswith("%"):
        raise ContentError(f"{name} does not accept percentages; use a number or '<n>px'")
    size = parse_length(value, name, allow_zero=False)
    number = float(size[:-2]) if isinstance(size, str) else float(size)
    if number < 4 or number > 600:
        raise ContentError(f"{name} must be between 4 and 600 pixels, got {value!r}")
    return size


def _parse_anchor(value: Any, name: str, choices: tuple[str, ...]) -> str | None:
    """Validate a named position or a custom ``"<n>%"`` anchor (0–100%)."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text in choices:
        return text
    if text.endswith("%"):
        number = _parse_number_text(text[:-1].strip(), name)
        if number < 0 or number > 100:
            raise ContentError(f"{name} percentage must be between 0% and 100%")
        return f"{number:g}%"
    raise ContentError(
        f"Invalid {name} {value!r}; expected one of {', '.join(choices)} or a percentage like '30%'"
    )


def anchor_fraction(anchor: str) -> float:
    """Return the fraction of free space placed before the block (0 = start)."""
    if anchor in ("left", "top"):
        return 0.0
    if anchor in ("right", "bottom"):
        return 1.0
    if anchor == "center":
        return 0.5
    return float(anchor[:-1]) / 100.0


def deep_merge(base: Mapping[str, Any], updates: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge ``updates`` into a copy of ``base``."""
    merged = dict(base)
    for key, value in updates.items():
        current = merged.get(key)
        if isinstance(value, Mapping) and isinstance(current, Mapping):
            merged[key] = deep_merge(current, value)
        elif isinstance(value, Mapping):
            merged[key] = dict(value)
        else:
            merged[key] = value
    return merged


def check_composition_fields(updates: Mapping[str, Any]) -> None:
    unknown = sorted(set(updates) - set(COMPOSITION_FIELDS))
    if unknown:
        raise ContentError(
            f"Unknown composition preference(s): {', '.join(unknown)}. "
            f"Supported: {', '.join(COMPOSITION_FIELDS)}"
        )


def merge_composition_updates(
    base: Mapping[str, Any], updates: Mapping[str, Any]
) -> dict[str, Any]:
    """Merge validated composition updates into a composition mapping.

    Nested objects (typography, position, spacing, safe_area, contrast) are
    merged key by key so changing one value keeps the others. Setting a nested
    object to ``None`` resets it to its defaults.
    """
    if not isinstance(updates, Mapping):
        raise ContentError("Composition preferences must be an object")
    check_composition_fields(updates)
    merged = dict(base)
    for key, value in updates.items():
        if key in NESTED_COMPOSITION_FIELDS:
            if value is None:
                merged[key] = {}
                continue
            if not isinstance(value, Mapping):
                raise ContentError(f"composition.{key} must be an object")
            current = merged.get(key)
            merged[key] = deep_merge(current if isinstance(current, Mapping) else {}, value)
        else:
            merged[key] = value
    return merged


def reset_composition_paths(
    base: Mapping[str, Any], paths: list[str] | tuple[str, ...] | None
) -> dict[str, Any]:
    """Remove saved composition values so they fall back to preset defaults.

    ``paths`` are field names or dotted paths such as ``typography.item_size``.
    ``None`` or an empty list resets every visual field (content sources are
    managed separately and are left untouched).
    """
    merged = {key: value for key, value in base.items()}
    if not paths:
        for key in COMPOSITION_FIELDS:
            merged.pop(key, None)
        return merged
    for path in paths:
        parts = [part for part in str(path).strip().split(".") if part]
        if not parts:
            raise ContentError("Empty composition field path")
        if parts[0] == "composition":
            parts = parts[1:]
        check_composition_fields({parts[0]: None})
        if len(parts) == 1:
            merged.pop(parts[0], None)
            continue
        if parts[0] not in NESTED_COMPOSITION_FIELDS or len(parts) != 2:
            raise ContentError(f"Cannot reset composition field {path!r}")
        nested = merged.get(parts[0])
        if isinstance(nested, Mapping):
            nested = dict(nested)
            nested.pop(parts[1], None)
            merged[parts[0]] = nested
    return merged


def composition_reference() -> dict[str, Any]:
    """Describe every composition preference, its valid values and defaults.

    Used by ``genwal composition options`` and the MCP preference tools so both
    document the same contract.
    """
    from src.composition.presets import PRESETS

    length = (
        "number (reference px on a 1080p canvas, adapted to the display), "
        "'<n>px' (exact pixels) or '<n>%' (percent of the canvas)"
    )
    return {
        "units": {
            "length": length,
            "font_size": "number (reference px at 1080p, adapted) or '<n>px' (exact), 4-600",
            "em": "multiple of the item font size",
        },
        "fields": {
            "preset": {"values": list(SUPPORTED_PRESETS), "default": "minimal"},
            "position.horizontal": {
                "values": list(HORIZONTAL_POSITIONS) + ["'<n>%' (0-100)"],
                "default": "preset",
            },
            "position.vertical": {
                "values": list(VERTICAL_POSITIONS) + ["'<n>%' (0-100)"],
                "default": "preset",
            },
            "position.offset_x": {"values": length + "; negative moves left", "default": 0},
            "position.offset_y": {"values": length + "; negative moves up", "default": 0},
            "typography.heading_size": {"values": "font_size", "default": "preset"},
            "typography.item_size": {"values": "font_size", "default": "preset"},
            "typography.secondary_size": {"values": "font_size", "default": "preset"},
            "typography.family": {"values": "font family name", "default": "preset"},
            "typography.display_family": {"values": "font family name", "default": "preset"},
            "typography.body_family": {"values": "font family name", "default": "preset"},
            "typography.weight": {"values": "e.g. regular, medium, semibold, bold", "default": "preset"},
            "typography.line_height": {"values": "0.7-4.0", "default": "preset"},
            "typography.letter_spacing": {"values": "0-1 (em)", "default": "preset"},
            "typography.alignment": {"values": list(ALIGNMENTS), "default": "preset"},
            "typography.wrap": {"values": ["normal", "balanced"], "default": "normal"},
            "spacing.margin_x": {"values": length, "default": "preset"},
            "spacing.margin_y": {"values": length, "default": "preset"},
            "spacing.item": {"values": "0-4 (em)", "default": "preset"},
            "spacing.section": {"values": "0-6 (em)", "default": "preset"},
            "max_width": {"values": length, "default": "preset measure"},
            "columns": {"values": list(COLUMN_CHOICES), "default": "auto"},
            "show_title": {"values": [True, False], "default": True},
            "max_items": {"values": "integer >= 0 or null (no limit)", "default": "no limit"},
            "include_done": {"values": [True, False], "default": False},
            "safe_area": {
                "values": "object of zones, e.g. {\"dock\": {\"side\": \"bottom\", \"size\": 80}}",
                "default": {},
            },
            "contrast.min_ratio": {"values": ">= 1.0", "default": 4.5},
            "contrast.tone": {"values": ["auto", "dark", "light"], "default": "auto"},
            "design_version": {
                "values": list(DESIGN_VERSIONS),
                "default": DESIGN_VERSION,
                "note": "1 is the original layout, kept so older wallpapers refresh identically",
            },
        },
        "preset_defaults": {
            name: {
                "horizontal": spec.align,
                "vertical": spec.valign,
                "heading_size": spec.heading_size,
                "item_size": spec.item_size,
                "secondary_size": spec.secondary_size,
                "margin_x": f"{spec.margin_x * 100:g}% of focus width",
                "margin_y": f"{spec.margin_y * 100:g}% of height",
                "item_spacing_em": spec.item_spacing,
                "section_spacing_em": spec.section_spacing,
                "measure_em": spec.measure,
                "display_family": spec.display_family,
                "body_family": spec.body_family,
            }
            for name, spec in PRESETS.items()
        },
    }


@dataclass
class PositionPreferences:
    """Where the text block sits inside the safe area.

    ``None`` means "use the preset default". Offsets move the block after
    placement (positive ``offset_x`` moves right, positive ``offset_y`` moves
    down) and the block is always kept inside the safe area.
    """

    horizontal: str | None = None
    vertical: str | None = None
    offset_x: float | str = 0.0
    offset_y: float | str = 0.0

    def __post_init__(self) -> None:
        self.horizontal = _parse_anchor(
            self.horizontal, "position.horizontal", HORIZONTAL_POSITIONS
        )
        self.vertical = _parse_anchor(self.vertical, "position.vertical", VERTICAL_POSITIONS)
        self.offset_x = parse_length(
            0.0 if self.offset_x is None else self.offset_x,
            "position.offset_x",
            allow_negative=True,
        )
        self.offset_y = parse_length(
            0.0 if self.offset_y is None else self.offset_y,
            "position.offset_y",
            allow_negative=True,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "horizontal": self.horizontal,
            "vertical": self.vertical,
            "offset_x": self.offset_x,
            "offset_y": self.offset_y,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "PositionPreferences":
        if data is None:
            return cls()
        if not isinstance(data, Mapping):
            raise ContentError("composition.position must be an object")
        unknown = sorted(set(data) - {"horizontal", "vertical", "offset_x", "offset_y", "x", "y"})
        if unknown:
            raise ContentError(f"Unknown composition.position field(s): {', '.join(unknown)}")
        return cls(
            horizontal=data.get("horizontal", data.get("x")),
            vertical=data.get("vertical", data.get("y")),
            offset_x=data.get("offset_x", 0.0),
            offset_y=data.get("offset_y", 0.0),
        )


@dataclass
class SpacingPreferences:
    """Margins and rhythm. ``None`` means "use the preset default".

    ``margin_x``/``margin_y`` are lengths (see :func:`parse_length`) added
    inside the canvas edges before safe-area zones. ``item`` and ``section``
    are multiples of the item font size (em).
    """

    margin_x: float | str | None = None
    margin_y: float | str | None = None
    item: float | None = None
    section: float | None = None

    def __post_init__(self) -> None:
        if self.margin_x is not None:
            self.margin_x = parse_length(self.margin_x, "spacing.margin_x")
        if self.margin_y is not None:
            self.margin_y = parse_length(self.margin_y, "spacing.margin_y")
        for attr, limit in (("item", 4.0), ("section", 6.0)):
            value = getattr(self, attr)
            if value is None:
                continue
            number = _parse_positive(value, f"spacing.{attr}", allow_zero=True)
            if number > limit:
                raise ContentError(f"spacing.{attr} must be between 0 and {limit:g} (em)")
            setattr(self, attr, number)

    def to_dict(self) -> dict[str, Any]:
        return {
            "margin_x": self.margin_x,
            "margin_y": self.margin_y,
            "item": self.item,
            "section": self.section,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "SpacingPreferences":
        if data is None:
            return cls()
        if not isinstance(data, Mapping):
            raise ContentError("composition.spacing must be an object")
        unknown = sorted(set(data) - {"margin_x", "margin_y", "item", "section"})
        if unknown:
            raise ContentError(f"Unknown composition.spacing field(s): {', '.join(unknown)}")
        return cls(
            margin_x=data.get("margin_x"),
            margin_y=data.get("margin_y"),
            item=data.get("item"),
            section=data.get("section"),
        )


def _parse_columns(value: Any) -> str | int:
    if value is None:
        return "auto"
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("", "auto"):
            return "auto"
        if text.isdigit():
            value = int(text)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value not in (1, 2, 3):
        raise ContentError(f"Invalid composition.columns {value!r}; expected auto, 1, 2 or 3")
    return value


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


_TYPOGRAPHY_KEYS = frozenset(
    {
        "family", "base_family", "display_family", "title_family", "body_family",
        "item_family", "label_family", "weight", "base_weight", "display_weight",
        "title_weight", "body_weight", "item_weight", "label_weight", "scale",
        "base_size", "body_size", "title_scale", "body_scale", "item_scale",
        "label_scale", "line_height", "letter_spacing", "tracking",
        "body_letter_spacing", "title_letter_spacing", "title_tracking",
        "label_letter_spacing", "label_tracking", "alignment", "align", "wrap",
        "heading_size", "title_size", "item_size", "secondary_size", "label_size",
    }
)


@dataclass
class TypographyPreferences:
    """Optional user overrides on top of a preset's typography system.

    All sizes are design values relative to a 1080p short-edge canvas and are
    scaled automatically for other resolutions. ``scale`` multiplies the
    preset's overall typographic scale; ``title_scale``, ``body_scale`` and
    ``label_scale`` adjust individual roles. ``base_size`` optionally replaces
    the preset's design body size. ``None`` means "use the preset value".

    ``heading_size``, ``item_size`` and ``secondary_size`` set the preferred
    (maximum) size of the heading, content items and secondary text (item
    numbers and labels): a number is reference pixels on a 1080p canvas and is
    adapted to the display; ``"<n>px"`` is exact. Text is only made smaller
    than these sizes when the content would not otherwise fit.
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
    heading_size: float | str | None = None
    item_size: float | str | None = None
    secondary_size: float | str | None = None

    def __post_init__(self) -> None:
        for attr in ("heading_size", "item_size", "secondary_size"):
            value = getattr(self, attr)
            if value is not None:
                setattr(self, attr, parse_font_size(value, f"typography.{attr}"))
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
            "heading_size": self.heading_size,
            "item_size": self.item_size,
            "secondary_size": self.secondary_size,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "TypographyPreferences":
        if data is None:
            return cls()
        if not isinstance(data, Mapping):
            raise ContentError("composition.typography must be an object")
        unknown = sorted(set(data) - _TYPOGRAPHY_KEYS)
        if unknown:
            raise ContentError(f"Unknown composition.typography field(s): {', '.join(unknown)}")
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
            heading_size=data.get("heading_size", data.get("title_size")),
            item_size=data.get("item_size"),
            secondary_size=data.get("secondary_size", data.get("label_size")),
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
    position: PositionPreferences = field(default_factory=PositionPreferences)
    spacing: SpacingPreferences = field(default_factory=SpacingPreferences)
    max_width: float | str | None = None
    columns: str | int = "auto"
    design_version: int = DESIGN_VERSION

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
        if not isinstance(self.position, PositionPreferences):
            self.position = PositionPreferences.from_dict(self.position)
        if not isinstance(self.spacing, SpacingPreferences):
            self.spacing = SpacingPreferences.from_dict(self.spacing)
        if self.max_width is not None:
            self.max_width = parse_length(self.max_width, "max_width", allow_zero=False)
        self.columns = _parse_columns(self.columns)
        if isinstance(self.design_version, bool) or self.design_version not in DESIGN_VERSIONS:
            raise ContentError(
                f"Invalid design_version {self.design_version!r}; expected 1 or 2"
            )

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
            "position": self.position.to_dict(),
            "spacing": self.spacing.to_dict(),
            "max_width": self.max_width,
            "columns": self.columns,
            "design_version": self.design_version,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "CompositionPreferences":
        """Rebuild preferences from :meth:`to_dict` output.

        Data without ``design_version`` predates the adaptive layout system
        (for example content plans of older catalog wallpapers) and keeps the
        original layout system so it renders exactly as before.
        """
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
            position=data.get("position", {}),
            spacing=data.get("spacing", {}),
            max_width=data.get("max_width"),
            columns=data.get("columns", "auto"),
            design_version=data.get("design_version", 1),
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
            position=composition_cfg.get("position", {}),
            spacing=composition_cfg.get("spacing", {}),
            max_width=composition_cfg.get("max_width"),
            columns=composition_cfg.get("columns", "auto"),
            design_version=composition_cfg.get("design_version", DESIGN_VERSION),
        )
