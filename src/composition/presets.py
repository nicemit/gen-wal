"""Visual presets for the Phase 3 composition engine.

A preset describes a complete design system: typography, spacing, alignment,
content markers, background scrim treatment and decorative language. Presets
only describe presentation; content remains in ``ContentDocument``.
"""
from __future__ import annotations

from dataclasses import dataclass

from src.composition.preferences import SUPPORTED_PRESETS, normalize_preset


@dataclass(frozen=True)
class PresetSpec:
    name: str
    label: str
    display_family: str
    body_family: str
    label_family: str
    display_weight: str
    body_weight: str
    label_weight: str
    display_italic: bool
    body_italic: bool
    label_italic: bool
    display_transform: str
    body_transform: str
    label_transform: str
    display_tracking: float
    body_tracking: float
    label_tracking: float
    line_height: float
    base_size: float
    title_role: str
    title_size_ratio: float
    label_size_ratio: float
    quote_size_ratio: float
    quote_role: str
    quote_weight: str
    quote_italic: bool
    quote_transform: str
    quotes_italic: bool
    item_gap: float
    align: str
    valign: str
    marker: str
    item_rule: bool
    max_column_ratio: float
    max_column_design_width: float
    multi_column_width_ratio: float
    allow_columns: bool
    header_rule: str
    header_rule_thickness: float
    header_rule_width: float
    header_rule_gap: float
    header_gap: float
    scrim_style: str
    scrim_tone: str
    scrim_strength: float
    shadow_default: bool
    accent_style: str
    # Adaptive layout system (design_version 2). Sizes are reference pixels on
    # a 1080p canvas; measures are line lengths in item-size ems.
    item_size: float = 30.0
    heading_size: float = 15.0
    secondary_size: float = 14.0
    measure: float = 26.0
    column_measure: float = 19.0
    margin_x: float = 0.07
    margin_y: float = 0.085
    item_spacing: float = 0.9
    section_spacing: float = 1.1


PRESETS: dict[str, PresetSpec] = {
    "minimal": PresetSpec(
        name="minimal",
        label="Minimal",
        display_family="sans",
        body_family="sans",
        label_family="sans",
        display_weight="medium",
        body_weight="regular",
        label_weight="semibold",
        display_italic=False,
        body_italic=False,
        label_italic=False,
        display_transform="none",
        body_transform="none",
        label_transform="uppercase",
        display_tracking=0.0,
        body_tracking=0.0,
        label_tracking=0.18,
        line_height=1.34,
        base_size=48.0,
        title_role="label",
        title_size_ratio=0.46,
        label_size_ratio=0.46,
        quote_size_ratio=1.16,
        quote_role="display",
        quote_weight="light",
        quote_italic=False,
        quote_transform="none",
        quotes_italic=False,
        item_gap=1.02,
        align="left",
        valign="center",
        marker="shape",
        item_rule=False,
        max_column_ratio=0.62,
        max_column_design_width=1040.0,
        multi_column_width_ratio=0.86,
        allow_columns=True,
        header_rule="short",
        header_rule_thickness=2.0,
        header_rule_width=64.0,
        header_rule_gap=0.75,
        header_gap=0.95,
        scrim_style="minimal",
        scrim_tone="auto",
        scrim_strength=0.32,
        shadow_default=False,
        accent_style="palette",
        item_size=30.0,
        heading_size=15.0,
        secondary_size=14.0,
        measure=26.0,
        column_measure=19.0,
        item_spacing=0.95,
        section_spacing=1.2,
    ),
    "editorial": PresetSpec(
        name="editorial",
        label="Editorial",
        display_family="serif",
        body_family="serif",
        label_family="mono",
        display_weight="bold",
        body_weight="regular",
        label_weight="medium",
        display_italic=False,
        body_italic=False,
        label_italic=False,
        display_transform="none",
        body_transform="none",
        label_transform="uppercase",
        display_tracking=0.0,
        body_tracking=0.0,
        label_tracking=0.14,
        line_height=1.32,
        base_size=46.0,
        title_role="display",
        title_size_ratio=1.85,
        label_size_ratio=0.42,
        quote_size_ratio=1.46,
        quote_role="display",
        quote_weight="regular",
        quote_italic=True,
        quote_transform="none",
        quotes_italic=True,
        item_gap=0.82,
        align="left",
        valign="center",
        marker="index",
        item_rule=True,
        max_column_ratio=0.58,
        max_column_design_width=1100.0,
        multi_column_width_ratio=0.88,
        allow_columns=True,
        header_rule="full",
        header_rule_thickness=1.5,
        header_rule_width=0.0,
        header_rule_gap=0.72,
        header_gap=0.95,
        scrim_style="editorial",
        scrim_tone="dark",
        scrim_strength=0.78,
        shadow_default=False,
        accent_style="warm",
        item_size=29.0,
        heading_size=50.0,
        secondary_size=16.0,
        measure=27.0,
        column_measure=19.0,
        item_spacing=0.8,
        section_spacing=0.9,
    ),
    "artistic": PresetSpec(
        name="artistic",
        label="Artistic",
        display_family="rounded",
        body_family="sans",
        label_family="mono",
        display_weight="semibold",
        body_weight="regular",
        label_weight="medium",
        display_italic=False,
        body_italic=False,
        label_italic=False,
        display_transform="none",
        body_transform="none",
        label_transform="uppercase",
        display_tracking=0.0,
        body_tracking=0.0,
        label_tracking=0.12,
        line_height=1.34,
        base_size=46.0,
        title_role="display",
        title_size_ratio=1.5,
        label_size_ratio=0.34,
        quote_size_ratio=1.34,
        quote_role="display",
        quote_weight="medium",
        quote_italic=False,
        quote_transform="none",
        quotes_italic=False,
        item_gap=0.9,
        align="left",
        valign="center",
        marker="badge",
        item_rule=False,
        max_column_ratio=0.58,
        max_column_design_width=1000.0,
        multi_column_width_ratio=0.84,
        allow_columns=True,
        header_rule="bar",
        header_rule_thickness=6.0,
        header_rule_width=72.0,
        header_rule_gap=0.65,
        header_gap=0.95,
        scrim_style="artistic",
        scrim_tone="dark",
        scrim_strength=0.58,
        shadow_default=False,
        accent_style="vibrant",
        item_size=29.0,
        heading_size=42.0,
        secondary_size=15.0,
        measure=25.0,
        column_measure=18.0,
        item_spacing=0.9,
        section_spacing=1.0,
    ),
    "futuristic": PresetSpec(
        name="futuristic",
        label="Futuristic / Cyberpunk",
        display_family="condensed",
        body_family="condensed",
        label_family="mono",
        display_weight="bold",
        body_weight="medium",
        label_weight="medium",
        display_italic=False,
        body_italic=False,
        label_italic=False,
        display_transform="none",
        body_transform="none",
        label_transform="uppercase",
        display_tracking=0.02,
        body_tracking=0.015,
        label_tracking=0.16,
        line_height=1.3,
        base_size=44.0,
        title_role="label",
        title_size_ratio=0.56,
        label_size_ratio=0.42,
        quote_size_ratio=1.18,
        quote_role="display",
        quote_weight="medium",
        quote_italic=False,
        quote_transform="none",
        quotes_italic=False,
        item_gap=0.86,
        align="left",
        valign="center",
        marker="bracket",
        item_rule=True,
        max_column_ratio=0.72,
        max_column_design_width=1280.0,
        multi_column_width_ratio=0.9,
        allow_columns=True,
        header_rule="hud",
        header_rule_thickness=1.5,
        header_rule_width=0.0,
        header_rule_gap=0.78,
        header_gap=0.95,
        scrim_style="futuristic",
        scrim_tone="dark",
        scrim_strength=0.64,
        shadow_default=False,
        accent_style="neon",
        item_size=27.0,
        heading_size=16.0,
        secondary_size=15.0,
        measure=30.0,
        column_measure=21.0,
        item_spacing=0.85,
        section_spacing=1.1,
    ),
    "photography": PresetSpec(
        name="photography",
        label="Photography",
        display_family="serif",
        body_family="serif",
        label_family="sans",
        display_weight="light",
        body_weight="regular",
        label_weight="medium",
        display_italic=True,
        body_italic=False,
        label_italic=False,
        display_transform="none",
        body_transform="none",
        label_transform="uppercase",
        display_tracking=0.0,
        body_tracking=0.0,
        label_tracking=0.26,
        line_height=1.4,
        base_size=48.0,
        title_role="label",
        title_size_ratio=0.42,
        label_size_ratio=0.42,
        quote_size_ratio=1.36,
        quote_role="display",
        quote_weight="light",
        quote_italic=True,
        quote_transform="none",
        quotes_italic=True,
        item_gap=0.92,
        align="center",
        valign="bottom",
        marker="none",
        item_rule=False,
        max_column_ratio=0.68,
        max_column_design_width=1120.0,
        multi_column_width_ratio=0.86,
        allow_columns=True,
        header_rule="short",
        header_rule_thickness=1.5,
        header_rule_width=48.0,
        header_rule_gap=0.72,
        header_gap=0.92,
        scrim_style="photography",
        scrim_tone="dark",
        scrim_strength=0.8,
        shadow_default=True,
        accent_style="warm",
        item_size=29.0,
        heading_size=15.0,
        secondary_size=13.0,
        measure=30.0,
        column_measure=20.0,
        item_spacing=0.85,
        section_spacing=1.0,
    ),
}

assert tuple(PRESETS) == SUPPORTED_PRESETS or set(PRESETS) == set(SUPPORTED_PRESETS)


def get_preset(name: str) -> PresetSpec:
    key = normalize_preset(name)
    return PRESETS[key]


def list_presets() -> tuple[str, ...]:
    return tuple(PRESETS)
