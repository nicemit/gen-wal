"""Tone helpers for procedural backgrounds.

Palettes can contain saturated, mid-lightness colours that look flat when used
as-is over large areas. These helpers keep a colour's hue but place it at a
controlled lightness and saturation, so a pattern has real tonal depth.
"""
from __future__ import annotations

import colorsys
from typing import Any, Sequence

RGB = tuple[int, int, int]


def parse_rgb(value: Any, default: str) -> RGB:
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return (int(value[0]), int(value[1]), int(value[2]))
    text = str(value or default).strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    try:
        return tuple(int(text[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return parse_rgb(default, default)


def tone(rgb: Sequence[int], lightness: float, saturation_cap: float = 0.75) -> RGB:
    """*rgb*'s hue at *lightness*, with saturation limited to *saturation_cap*."""
    hue, _light, sat = colorsys.rgb_to_hls(*(c / 255.0 for c in rgb[:3]))
    r, g, b = colorsys.hls_to_rgb(hue, max(0.0, min(1.0, lightness)), min(sat, saturation_cap))
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def hue_shift(rgb: Sequence[int], amount: float) -> RGB:
    """Rotate hue by *amount* turns (0.1 = 36 degrees)."""
    hue, light, sat = colorsys.rgb_to_hls(*(c / 255.0 for c in rgb[:3]))
    r, g, b = colorsys.hls_to_rgb((hue + amount) % 1.0, light, sat)
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def mix(left: Sequence[int], right: Sequence[int], amount: float) -> RGB:
    amount = max(0.0, min(1.0, amount))
    return tuple(int(round(a + (b - a) * amount)) for a, b in zip(left[:3], right[:3]))  # type: ignore[return-value]


def is_dark(rgb: Sequence[int]) -> bool:
    return (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255.0 < 0.5
