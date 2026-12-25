"""Configurable safe areas for wallpaper composition.

A safe area describes the part of a display that should remain free of
desktop chrome (panels/taskbars, docks, desktop icon columns).  Content is
laid out inside the resolved rectangle so icons and panels do not cover it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from src.content.models import ContentError

SIDES = ("left", "right", "top", "bottom")
ZONE_DEFAULTS = {
    # zone name: (default side, aliases)
    "icons": "left",
    "dock": "bottom",
    "panel": "bottom",
    "taskbar": "bottom",
}


@dataclass(frozen=True)
class SafeArea:
    """Pixel insets from each canvas edge."""

    left: int = 0
    right: int = 0
    top: int = 0
    bottom: int = 0

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def clamp_rect(self, width: int, height: int) -> "SafeArea":
        left = max(0, min(self.left, width))
        top = max(0, min(self.top, height))
        right = max(left, min(self.right, width))
        bottom = max(top, min(self.bottom, height))
        return SafeArea(left=left, top=top, right=right, bottom=bottom)

    def to_dict(self) -> dict[str, int]:
        return {
            "left": self.left,
            "top": self.top,
            "right": self.right,
            "bottom": self.bottom,
            "width": self.width,
            "height": self.height,
        }

    @classmethod
    def from_insets(
        cls, insets: Mapping[str, int], width: int, height: int
    ) -> "SafeArea":
        return cls(
            left=int(insets.get("left", 0)),
            right=width - int(insets.get("right", 0)),
            top=int(insets.get("top", 0)),
            bottom=height - int(insets.get("bottom", 0)),
        ).clamp_rect(width, height)


def _parse_length(value: Any, dimension: int, name: str) -> float:
    """Parse a pixel or percentage length into pixels."""
    if isinstance(value, bool) or value is None:
        raise ContentError(f"Invalid safe area length for '{name}': {value!r}")
    if isinstance(value, (int, float)):
        if value < 0:
            raise ContentError(f"Safe area '{name}' must not be negative")
        # Integers are pixels; fractional values <= 1 are treated as a fraction
        # of the dimension (0.1 == 10%).
        if isinstance(value, float) and 0 < value <= 1.0:
            return value * dimension
        return float(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if not text:
            raise ContentError(f"Safe area '{name}' must not be empty")
        if text.endswith("%"):
            try:
                pct = float(text[:-1])
            except ValueError as exc:
                raise ContentError(
                    f"Invalid safe area percentage for '{name}': {value!r}"
                ) from exc
            if pct < 0:
                raise ContentError(f"Safe area '{name}' must not be negative")
            return dimension * pct / 100.0
        if text.endswith("px"):
            text = text[:-2].strip()
        try:
            px = float(text)
        except ValueError as exc:
            raise ContentError(
                f"Invalid safe area length for '{name}': {value!r}"
            ) from exc
        if px < 0:
            raise ContentError(f"Safe area '{name}' must not be negative")
        return px
    raise ContentError(f"Invalid safe area length for '{name}': {value!r}")


def _parse_zone(
    zone: str, value: Any, width: int, height: int
) -> tuple[str, float]:
    default_side = ZONE_DEFAULTS.get(zone, "bottom")
    if isinstance(value, Mapping):
        if "enabled" in value and value["enabled"] is False:
            return default_side, 0.0
        side = str(value.get("side", default_side)).strip().lower()
        if side not in SIDES:
            raise ContentError(
                f"Invalid safe area side for '{zone}': {side!r} "
                f"(expected one of {', '.join(SIDES)})"
            )
        raw_size = value.get("size", value.get("value", 0))
    else:
        side = default_side
        raw_size = value
    dimension = width if side in ("left", "right") else height
    return side, _parse_length(raw_size, dimension, zone)


def resolve_safe_area(
    config: Mapping[str, Any] | None,
    width: int,
    height: int,
    *,
    base_ratio: float = 0.055,
    min_base: int = 12,
    min_usable_ratio: float = 0.2,
    base_insets: Mapping[str, float] | None = None,
) -> SafeArea:
    """Resolve safe area configuration into a pixel rectangle.

    Supported keys:
      - ``left``, ``right``, ``top``, ``bottom``: content insets (px, ``"8%"``,
        or a float in ``(0, 1]`` interpreted as a fraction).
      - ``icons``: desktop icon strip (default side ``left``).
      - ``dock``: dock strip (default side ``bottom``).
      - ``panel`` / ``taskbar``: panel/taskbar strip (default side ``bottom``).

    Zones accept a number/percentage or ``{"side": ..., "size": ...}`` and are
    added on top of the per-side inset.  Insets are compressed if they would
    leave less than 20% of either dimension usable.

    ``base_insets`` replaces the default uniform inset (``base_ratio`` of the
    short edge) with per-side pixel values before configuration is applied.
    """
    width = int(width)
    height = int(height)
    if width <= 0 or height <= 0:
        raise ContentError("Canvas dimensions must be positive")

    cfg: Mapping[str, Any] = config or {}
    if not isinstance(cfg, Mapping):
        raise ContentError("Safe area configuration must be an object")

    base = max(min_base, int(round(min(width, height) * base_ratio)))
    insets = {"left": base, "right": base, "top": base, "bottom": base}
    if base_insets is not None:
        for side in SIDES:
            if side in base_insets:
                insets[side] = max(0, int(round(float(base_insets[side]))))

    for side in SIDES:
        if side in cfg and cfg[side] is not None:
            dimension = width if side in ("left", "right") else height
            insets[side] = _parse_length(cfg[side], dimension, side)

    zone_values: dict[str, tuple[str, float]] = {}
    for zone in ZONE_DEFAULTS:
        if zone in cfg and cfg[zone] is not None:
            side, size = _parse_zone(zone, cfg[zone], width, height)
            zone_values[zone] = (side, size)

    # panel and taskbar are aliases for the same strip; use the larger one if
    # both are configured on the same side.
    if "panel" in zone_values and "taskbar" in zone_values:
        p_side, p_size = zone_values["panel"]
        t_side, t_size = zone_values["taskbar"]
        if p_side == t_side:
            zone_values["panel"] = (p_side, max(p_size, t_size))
            zone_values.pop("taskbar", None)

    for side, size in zone_values.values():
        insets[side] += int(round(size))

    # Compress if too much of the canvas would be consumed.
    max_horizontal = width * (1.0 - min_usable_ratio)
    if insets["left"] + insets["right"] > max_horizontal:
        total = insets["left"] + insets["right"]
        factor = max_horizontal / total if total else 0.0
        insets["left"] = int(insets["left"] * factor)
        insets["right"] = int(insets["right"] * factor)
    max_vertical = height * (1.0 - min_usable_ratio)
    if insets["top"] + insets["bottom"] > max_vertical:
        total = insets["top"] + insets["bottom"]
        factor = max_vertical / total if total else 0.0
        insets["top"] = int(insets["top"] * factor)
        insets["bottom"] = int(insets["bottom"] * factor)

    return SafeArea.from_insets(insets, width, height)
