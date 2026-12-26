"""Adaptive composition engine for Gen-Wal wallpapers.

The engine consumes a :class:`~src.content.models.ContentDocument` and
:class:`~src.composition.preferences.CompositionPreferences`, applies a visual
preset, measures real glyph widths with per-character Unicode fallback, resolves
safe areas, handles automatic contrast/scrimming and draws every content item
individually. It is pure Pillow + Python and completely independent of image
generation providers.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Sequence

from PIL import Image, ImageDraw, ImageOps

from src.composition import fonts as fontlib
from src.composition.color import (
    RGB,
    adjust_luminance,
    apply_color_mask,
    apply_local_veil,
    apply_uniform_veil,
    average_gray,
    blend_gray,
    boost_vibrancy,
    contrast_against_gray,
    contrast_after_uniform_veil,
    ensure_accent_contrast,
    make_linear_mask,
    make_radial_mask,
    make_uniform_mask,
    mix,
    parse_color,
    relative_luminance,
    solve_veil_alpha,
    with_alpha,
    worst_case_gray,
)
from src.composition.preferences import (
    ALIGNMENTS,
    CompositionPreferences,
    ContrastPreferences,
    TypographyPreferences,
    anchor_fraction,
    resolve_length,
)
from src.composition.presets import PresetSpec, get_preset
from src.composition.safe_areas import SafeArea, resolve_safe_area
from src.content.models import ContentDocument, ContentItem

_MARKUP_RE = re.compile(r"(\*\*|__|[*_])")


def clean_display_text(text: Any) -> str:
    """Apply the legacy light markdown/outer-quote cleanup for display."""
    raw = "" if text is None else str(text)
    cleaned = _MARKUP_RE.sub("", raw).strip()
    if (
        len(cleaned) >= 2
        and cleaned[0] == cleaned[-1]
        and cleaned[0] in ("'", '"')
    ):
        cleaned = cleaned[1:-1].strip()
    return cleaned or raw.strip()


def apply_transform(text: str, transform: str) -> str:
    if transform == "uppercase":
        return text.upper()
    if transform == "lowercase":
        return text.lower()
    if transform == "capitalize":
        return text.title()
    return text


@dataclass(frozen=True)
class TextStyleSpec:
    family: str
    weight: str
    italic: bool
    transform: str
    tracking_em: float


@dataclass(frozen=True)
class RoleStyles:
    display: TextStyleSpec
    body: TextStyleSpec
    label: TextStyleSpec
    quote: TextStyleSpec
    title: TextStyleSpec
    item_quote: TextStyleSpec
    align: str
    wrap: str
    line_height: float
    res_scale: float


@dataclass
class CompositionResult:
    image: Image.Image
    metadata: dict[str, Any]


@dataclass
class StyledLine:
    text: str
    width: float


@dataclass
class StyledText:
    lines: list[StyledLine]
    stack: Any
    size: int
    tracking_px: float
    line_height_px: float
    width: float
    height: float
    ascent: int
    descent: int
    baseline_offset: float
    truncated: bool = False


@dataclass
class MarkerGeometry:
    kind: str
    gutter: float
    size: float = 0.0
    diameter: float = 0.0
    font_size: int = 0
    text: str = ""
    stack: Any = None
    tracking_px: float = 0.0
    glyph_width: float = 0.0


@dataclass
class ItemLayout:
    index: int
    item: ContentItem
    text: StyledText
    marker: MarkerGeometry
    height: float
    done: bool


@dataclass
class HeaderLayout:
    title: StyledText | None
    rule_kind: str
    rule_thickness: float
    rule_gap_px: float
    gap_px: float
    height: float


@dataclass
class PositionedLine:
    line: StyledLine
    x: float
    top: float
    baseline: float


@dataclass
class PositionedTitle:
    text: StyledText
    lines: list[PositionedLine]
    box: tuple[int, int, int, int]


@dataclass
class PositionedHeader:
    title: PositionedTitle | None
    rule_kind: str
    rule_rect: tuple[float, float, float, float] | None
    rule_thickness: float
    top: float
    height: float
    gap_px: float


@dataclass
class PositionedItem:
    layout: ItemLayout
    box: tuple[int, int, int, int]
    lines: list[PositionedLine]
    marker_x: float = 0.0
    marker_baseline: float = 0.0
    marker_center_x: float = 0.0
    marker_center_y: float = 0.0
    gap_after_px: float = 0.0
    column: int = 0
    text_x: float = 0.0
    text_width: float = 0.0


@dataclass
class PositionedColumn:
    x: float
    width: float
    items: list[PositionedItem]
    height: float


@dataclass
class LayoutPlan:
    spec: PresetSpec
    safe: SafeArea
    width: int
    height: int
    body_size: int
    title_size: int
    label_size: int
    quote_size: int
    columns_count: int
    content_x: float
    content_width: float
    col_width: float
    col_gap: float
    header: PositionedHeader | None
    columns: list[PositionedColumn]
    block_rect: tuple[float, float, float, float]
    items_total: int
    items_rendered: int
    dropped_items: list[ContentItem] = field(default_factory=list)
    truncated: bool = False
    title_omitted: bool = False
    fits: bool = False
    horizontal_ok: bool = True
    within_fill: bool = True

    def content_boxes(self) -> list[tuple[int, int, int, int]]:
        boxes: list[tuple[int, int, int, int]] = []
        if self.header and self.header.title:
            boxes.append(self.header.title.box)
        for column in self.columns:
            for item in column.items:
                boxes.append(item.box)
        return boxes


def _resolve_roles(
    spec: PresetSpec,
    typo: TypographyPreferences,
    *,
    width: int,
    height: int,
) -> RoleStyles:
    base_family = typo.family
    display_family = typo.display_family or base_family or spec.display_family
    body_family = typo.body_family or base_family or spec.body_family
    label_family = typo.label_family or base_family or spec.label_family
    display_weight = typo.display_weight or typo.weight or spec.display_weight
    body_weight = typo.body_weight or typo.weight or spec.body_weight
    label_weight = typo.label_weight or typo.weight or spec.label_weight

    display_tracking = (
        typo.title_letter_spacing
        if typo.title_letter_spacing is not None
        else spec.display_tracking
    )
    body_tracking = (
        typo.letter_spacing
        if typo.letter_spacing is not None
        else spec.body_tracking
    )
    label_tracking = (
        typo.label_letter_spacing
        if typo.label_letter_spacing is not None
        else spec.label_tracking
    )
    display = TextStyleSpec(
        display_family,
        display_weight,
        spec.display_italic,
        spec.display_transform,
        display_tracking,
    )
    body = TextStyleSpec(
        body_family,
        body_weight,
        spec.body_italic,
        spec.body_transform,
        body_tracking,
    )
    label = TextStyleSpec(
        label_family,
        label_weight,
        spec.label_italic,
        spec.label_transform,
        label_tracking,
    )
    quote_family = display_family if spec.quote_role == "display" else body_family
    quote = TextStyleSpec(
        quote_family,
        spec.quote_weight,
        spec.quote_italic,
        spec.quote_transform,
        display_tracking if spec.quote_role == "display" else body_tracking,
    )
    if spec.title_role == "label":
        title_tracking = (
            typo.title_letter_spacing
            if typo.title_letter_spacing is not None
            else label_tracking
        )
        title = TextStyleSpec(
            label.family,
            label.weight,
            label.italic,
            label.transform,
            title_tracking,
        )
    else:
        title = display
    item_quote = TextStyleSpec(
        display_family,
        spec.quote_weight,
        spec.quote_italic,
        spec.quote_transform,
        display_tracking,
    )
    return RoleStyles(
        display=display,
        body=body,
        label=label,
        quote=quote,
        title=title,
        item_quote=item_quote,
        align=typo.alignment or spec.align,
        wrap=typo.wrap,
        line_height=typo.line_height if typo.line_height is not None else spec.line_height,
        res_scale=max(0.06, min(width, height) / 1080.0),
    )


class _Planner:
    """Builds a fitted, positioned layout plan for one render."""

    def __init__(
        self,
        document: ContentDocument,
        prefs: CompositionPreferences,
        spec: PresetSpec,
        width: int,
        height: int,
    ) -> None:
        self.document = document
        self.prefs = prefs
        self.spec = spec
        self.typo = prefs.typography
        self.width = width
        self.height = height
        self.adaptive = prefs.design_version >= 2
        short_edge = max(1, min(width, height))
        # Lengths follow the short edge; type grows more slowly than the
        # display so large panels do not get billboard-sized text.
        self.layout_scale = short_edge / 1080.0
        self.type_scale = self.layout_scale ** 0.85
        self.focus_band = 0.0
        if self.adaptive:
            self.safe = resolve_safe_area(
                prefs.safe_area, width, height, base_insets=self._adaptive_insets()
            )
        else:
            self.safe = resolve_safe_area(prefs.safe_area, width, height)
        self.styles = _resolve_roles(spec, self.typo, width=width, height=height)
        if self.adaptive:
            self.styles = replace(self.styles, align=self._adaptive_alignment())
        self.item_gap_em = spec.item_gap
        self.section_gap_em = spec.header_gap
        if self.adaptive:
            spacing = prefs.spacing
            self.item_gap_em = spacing.item if spacing.item is not None else spec.item_spacing
            self.section_gap_em = (
                spacing.section if spacing.section is not None else spec.section_spacing
            )

        items = list(document.items)
        if not prefs.include_done:
            items = [item for item in items if not item.done]
        if prefs.max_items is not None:
            items = items[: prefs.max_items]
        self.items = items
        self.title_text = (
            clean_display_text(document.title)
            if prefs.show_title and document.title and str(document.title).strip()
            else ""
        )
        if not self.title_text:
            self.title_text = ""
        self._single_quote = (
            len(self.items) == 1 and self.items[0].type == "quote"
        )

        if self.adaptive:
            self._init_adaptive_sizes()
            return
        design_base = (
            self.typo.base_size
            if self.typo.base_size is not None
            else spec.base_size
        )
        overall = design_base * self.styles.res_scale * self.typo.scale
        count = len(self.items)
        if count <= 3:
            count_factor = 1.08
        elif count <= 5:
            count_factor = 1.04
        else:
            count_factor = 1.0
        self.max_body = max(5, int(round(overall * self.typo.body_scale * count_factor)))
        readable = max(4, int(round(16 * self.styles.res_scale)))
        self.min_body = min(
            self.max_body,
            max(4, min(readable, max(4, int(round(self.max_body * 0.5))))),
        )

    # -------------------------------------------------------- adaptive system
    def _adaptive_insets(self) -> dict[str, float]:
        """Default margins, including a centered focus zone on ultrawide panels.

        Text placed at the far edge of a 21:9 or 32:9 display sits outside the
        natural field of view, so on displays wider than 2:1 the side margins
        start from a 2:1 focus zone instead of the physical edge.
        """
        width, height = self.width, self.height
        spec = self.spec
        spacing = self.prefs.spacing
        focus_width = min(float(width), 2.0 * height)
        self.focus_band = max(0.0, (width - focus_width) / 2.0)
        if spacing.margin_x is not None:
            horizontal = resolve_length(spacing.margin_x, width, self.layout_scale)
        else:
            horizontal = self.focus_band + focus_width * spec.margin_x
        if spacing.margin_y is not None:
            vertical = resolve_length(spacing.margin_y, height, self.layout_scale)
        else:
            vertical = height * spec.margin_y
        return {"left": horizontal, "right": horizontal, "top": vertical, "bottom": vertical}

    def _adaptive_alignment(self) -> str:
        if self.typo.alignment:
            return self.typo.alignment
        horizontal = self.prefs.position.horizontal
        if horizontal in ALIGNMENTS:
            return horizontal
        return self.spec.align

    def _role_target(self, preferred: Any, design: float, role_scale: float) -> float:
        """Resolve a preferred role size into device pixels."""
        if isinstance(preferred, str) and preferred.endswith("px"):
            return float(preferred[:-2]) * role_scale
        value = float(preferred) if preferred is not None else design
        return value * self.type_scale * self.typo.scale * role_scale

    def _init_adaptive_sizes(self) -> None:
        typo = self.typo
        spec = self.spec
        item_pref = typo.item_size if typo.item_size is not None else typo.base_size
        item_target = self._role_target(item_pref, spec.item_size, typo.body_scale)
        heading_target = self._role_target(
            typo.heading_size, spec.heading_size, typo.title_scale
        )
        secondary_target = self._role_target(
            typo.secondary_size, spec.secondary_size, typo.label_scale
        )
        item_target = max(5.0, item_target)
        self.title_ratio = max(0.2, heading_target / item_target)
        self.label_ratio = max(0.2, secondary_target / item_target)

        count = len(self.items)
        total_chars = sum(len(item.text or "") for item in self.items)
        average_chars = total_chars / count if count else 0.0
        explicit_px = isinstance(item_pref, str)
        if explicit_px:
            count_factor = 1.0
        elif count <= 2:
            count_factor = 1.12
        elif count <= 4:
            count_factor = 1.05
        elif count <= 7:
            count_factor = 1.0
        else:
            count_factor = 0.94
        if not explicit_px and average_chars > 70:
            count_factor *= 0.94
        self.max_body = max(5, int(round(item_target * count_factor)))
        readable = max(10, int(round(14 * self.type_scale)))
        self.min_body = min(
            self.max_body,
            max(readable, int(round(self.max_body * 0.45))),
        )
        # Never let the block fill the whole safe area; a little air above and
        # below keeps compositions from looking cramped.
        self.fill_limit = 0.86

        position = self.prefs.position
        horizontal = position.horizontal or self.typo.alignment or spec.align
        vertical = position.vertical or spec.valign
        self.h_fraction = anchor_fraction(horizontal)
        # Named "center" uses the optical center, slightly above geometric.
        self.v_fraction = 0.46 if vertical == "center" else anchor_fraction(vertical)
        self.offset_x = resolve_length(position.offset_x, self.width, self.layout_scale)
        self.offset_y = resolve_length(position.offset_y, self.height, self.layout_scale)
        self.max_width_px = (
            resolve_length(self.prefs.max_width, self.width, self.layout_scale)
            if self.prefs.max_width is not None
            else None
        )

    # -------------------------------------------------------------- text utils
    def _sizes(self, body_size: int) -> tuple[int, int, int]:
        if self.adaptive:
            floor = min(body_size, max(9, int(round(11 * self.type_scale))))
            title = max(floor, int(round(body_size * self.title_ratio)))
            label = max(floor, int(round(body_size * self.label_ratio)))
            quote = max(4, int(round(body_size * self.spec.quote_size_ratio)))
            return title, label, quote
        body_scale = max(1e-6, self.typo.body_scale)
        title = max(
            4,
            int(
                round(
                    body_size
                    * self.spec.title_size_ratio
                    * (self.typo.title_scale / body_scale)
                )
            ),
        )
        label = max(
            4,
            int(
                round(
                    body_size
                    * self.spec.label_size_ratio
                    * (self.typo.label_scale / body_scale)
                )
            ),
        )
        quote = max(4, int(round(body_size * self.spec.quote_size_ratio)))
        return title, label, quote

    def _style_text(
        self,
        raw: str,
        style: TextStyleSpec,
        size: int,
        max_width: float,
        *,
        line_height: float | None = None,
        max_lines: int | None = None,
        wrap: str | None = None,
        tracking_em: float | None = None,
        cleanup: bool = True,
    ) -> StyledText:
        source_text = clean_display_text(raw) if cleanup else str(raw or "").strip()
        text = apply_transform(source_text, style.transform)
        if not text.strip():
            text = source_text or " "
        size = max(1, int(size))
        stack = fontlib.get_font_stack(
            style.family, style.weight, style.italic, size
        )
        tracking_em = style.tracking_em if tracking_em is None else tracking_em
        tracking_px = tracking_em * size
        width_limit = max(1.0, float(max_width))
        wrap_mode = self.styles.wrap if wrap is None else wrap
        line_height_value = (
            self.styles.line_height if line_height is None else line_height
        )
        lines = fontlib.wrap_text(text, stack, width_limit, tracking=tracking_px)
        if not lines:
            lines = [""]
        truncated = False
        if max_lines is not None and len(lines) > max_lines:
            lines = lines[:max_lines]
            last = lines[-1].rstrip() + "…"
            lines[-1] = fontlib.truncate_to_width(
                stack, last, width_limit, tracking=tracking_px
            )
            truncated = True
        if wrap_mode == "balanced" and 1 < len(lines) <= 4:
            lines = self._balance_lines(text, stack, width_limit, tracking_px, len(lines))
        line_objs: list[StyledLine] = []
        max_line_width = 0.0
        for line in lines:
            width_px = stack.measure(line, tracking_px)
            max_line_width = max(max_line_width, width_px)
            line_objs.append(StyledLine(line, width_px))
        ascent, descent = stack.metrics()
        line_height_px = max(1.0, line_height_value * size)
        leading = max(0.0, (line_height_px - (ascent + descent)) / 2.0)
        baseline_offset = leading + ascent
        line_count = max(1, len(line_objs))
        total_height = (
            baseline_offset + (line_count - 1) * line_height_px + descent
        )
        return StyledText(
            lines=line_objs,
            stack=stack,
            size=size,
            tracking_px=tracking_px,
            line_height_px=line_height_px,
            width=max_line_width,
            height=total_height,
            ascent=ascent,
            descent=descent,
            baseline_offset=baseline_offset,
            truncated=truncated,
        )

    @staticmethod
    def _balance_lines(
        text: str,
        stack: Any,
        max_width: float,
        tracking_px: float,
        target_lines: int,
    ) -> list[str]:
        best = fontlib.wrap_text(text, stack, max_width, tracking=tracking_px)
        low = 1.0
        high = max_width
        for _ in range(14):
            mid = (low + high) / 2.0
            candidate = fontlib.wrap_text(text, stack, mid, tracking=tracking_px)
            if len(candidate) <= target_lines:
                if len(candidate) == target_lines:
                    best = candidate
                high = mid
            else:
                low = mid
        return best

    def _header_style(self) -> TextStyleSpec:
        style = self.styles.title
        return style

    # ----------------------------------------------------------------- markers
    def _marker_for(
        self,
        index: int,
        count: int,
        body_size: int,
        label_size: int,
    ) -> MarkerGeometry:
        kind = self.spec.marker
        if kind == "shape":
            size = max(4.0, round(body_size * 0.22))
            gap = max(3.0, round(body_size * 0.42))
            return MarkerGeometry(kind=kind, gutter=size + gap, size=size)
        label_style = self.styles.label
        if kind in ("index", "bracket"):
            font_size = max(4, int(label_size))
            stack = fontlib.get_font_stack(
                label_style.family, label_style.weight, label_style.italic, font_size
            )
            tracking_px = label_style.tracking_em * font_size
            digits = max(2, len(str(max(1, count))))
            if kind == "index":
                text = f"{index:0{digits}d}"
                template = "0" * digits
                gap = max(4.0, round(body_size * 0.55))
            else:
                text = f"[{index:0{digits}d}]"
                template = "[" + ("0" * digits) + "]"
                gap = max(4.0, round(body_size * 0.48))
            max_width = stack.measure(template, tracking_px)
            glyph_width = stack.measure(text, tracking_px)
            return MarkerGeometry(
                kind=kind,
                gutter=max_width + gap,
                font_size=font_size,
                text=text,
                stack=stack,
                tracking_px=tracking_px,
                glyph_width=glyph_width,
            )
        if kind == "badge":
            diameter = max(9.0, round(body_size * 0.48))
            gap = max(4.0, round(body_size * 0.42))
            font_size = max(4, int(round(diameter * 0.56)))
            stack = fontlib.get_font_stack(
                label_style.family, label_style.weight, label_style.italic, font_size
            )
            tracking_px = 0.0
            text = str(index)
            while font_size > 4 and stack.measure(text, tracking_px) > diameter * 0.80:
                font_size -= 1
                stack = fontlib.get_font_stack(
                    label_style.family, label_style.weight, label_style.italic, font_size
                )
            max_width = max(diameter * 0.62, stack.measure(text, tracking_px))
            glyph_width = stack.measure(text, tracking_px)
            return MarkerGeometry(
                kind=kind,
                gutter=diameter + gap,
                diameter=diameter,
                font_size=font_size,
                text=text,
                stack=stack,
                tracking_px=tracking_px,
                glyph_width=glyph_width,
            )
        return MarkerGeometry(kind="none", gutter=0.0)

    # ---------------------------------------------------------------- geometry
    def _candidate_columns(self) -> list[int]:
        count = len(self.items)
        if self.adaptive:
            requested = self.prefs.columns
            if requested != "auto":
                return [max(1, min(int(requested), max(1, count)))]
            if count <= 1 or not self.spec.allow_columns:
                return [1]
            candidates = [1]
            min_col = self.spec.column_measure * self.min_body
            gap = self.min_body * 1.75
            if count >= 6 and self.safe.width >= min_col * 2 + gap:
                candidates.append(2)
            if count >= 12 and self.safe.width >= min_col * 3 + gap * 2:
                candidates.append(3)
            return candidates
        if count <= 1 or not self.spec.allow_columns:
            return [1]
        candidates = [1]
        res_scale = self.styles.res_scale
        min_col = 250.0 * res_scale
        gap_min = 24.0 * res_scale
        if count >= 7 and self.safe.width >= min_col * 2 + gap_min:
            candidates.append(2)
        if (
            count >= 14
            and self.safe.width >= min_col * 3 + gap_min * 2
            and self.width >= 2100.0 * res_scale
        ):
            candidates.append(3)
        return candidates

    def _geometry(self, body_size: int, columns: int) -> tuple[float, float, float, float, float]:
        """Return (content_x, content_width, col_width, col_gap, item_gap)."""
        if self.adaptive:
            return self._adaptive_geometry(body_size, columns)
        align = self.styles.align
        if columns <= 1:
            content_width = min(
                self.safe.width,
                self.width * self.spec.max_column_ratio,
                self.spec.max_column_design_width * self.styles.res_scale,
            )
        else:
            content_width = min(
                self.safe.width, self.width * self.spec.multi_column_width_ratio
            )
        content_width = max(1.0, float(content_width))
        if align == "center":
            content_x = self.safe.left + (self.safe.width - content_width) / 2.0
        elif align == "right":
            content_x = self.safe.right - content_width
        else:
            content_x = float(self.safe.left)
        if columns > 1:
            col_gap = max(
                float(round(body_size * 1.75)),
                float(round(18.0 * self.styles.res_scale)),
            )
            col_width = max(
                1.0,
                (content_width - col_gap * (columns - 1)) / float(columns),
            )
        else:
            col_gap = 0.0
            col_width = content_width
        item_gap = max(1.0, body_size * self.item_gap_em)
        return content_x, content_width, col_width, col_gap, item_gap

    def _adaptive_geometry(
        self, body_size: int, columns: int
    ) -> tuple[float, float, float, float, float]:
        """Width follows a readable line length, not the canvas width."""
        safe_width = float(self.safe.width)
        if columns <= 1:
            col_gap = 0.0
            content_width = self.spec.measure * body_size
            col_width_target = content_width
        else:
            col_gap = float(round(body_size * 1.75))
            col_width_target = self.spec.column_measure * body_size
            content_width = col_width_target * columns + col_gap * (columns - 1)
        if self.max_width_px is not None:
            content_width = min(content_width, self.max_width_px)
        content_width = max(1.0, min(safe_width, content_width))
        if columns > 1:
            col_width = max(1.0, (content_width - col_gap * (columns - 1)) / float(columns))
        else:
            col_width = content_width
        content_x = self._place_x(content_width)
        item_gap = max(1.0, body_size * self.item_gap_em)
        return content_x, content_width, col_width, col_gap, item_gap

    def _place_x(self, content_width: float) -> float:
        free = max(0.0, self.safe.width - content_width)
        x = self.safe.left + free * self.h_fraction + self.offset_x
        return min(max(x, float(self.safe.left)), float(self.safe.right) - content_width)

    def _place_y(self, total_height: float) -> float:
        free = max(0.0, self.safe.height - total_height)
        y = self.safe.top + free * self.v_fraction + self.offset_y
        return min(max(y, float(self.safe.top)), max(float(self.safe.top), self.safe.bottom - total_height))

    # ----------------------------------------------------------------- header
    def _build_header(
        self,
        body_size: int,
        title_size: int,
        content_width: float,
        *,
        title_enabled: bool,
        max_title_lines: int = 3,
    ) -> HeaderLayout:
        if not title_enabled or not self.title_text:
            return HeaderLayout(None, "none", 0.0, 0.0, 0.0, 0.0)
        style = self._header_style()
        title = self._style_text(
            self.title_text,
            style,
            title_size,
            content_width,
            max_lines=max_title_lines,
            tracking_em=style.tracking_em,
            cleanup=False,
        )
        rule_kind = self.spec.header_rule if self.spec.header_rule != "none" else "none"
        thickness = (
            max(1.0, round(self.spec.header_rule_thickness * self.styles.res_scale))
            if rule_kind != "none"
            else 0.0
        )
        rule_gap = body_size * self.spec.header_rule_gap if rule_kind != "none" else 0.0
        gap = body_size * self.section_gap_em
        height = (
            title.height
            + (rule_gap + thickness if rule_kind != "none" else 0.0)
            + gap
        )
        return HeaderLayout(
            title=title,
            rule_kind=rule_kind,
            rule_thickness=thickness,
            rule_gap_px=rule_gap,
            gap_px=gap,
            height=height,
        )

    # ------------------------------------------------------------------ items
    def _build_items(
        self,
        subset: list[ContentItem],
        body_size: int,
        sizes: tuple[int, int, int],
        col_width: float,
        *,
        max_lines_per_item: int | None,
    ) -> list[ItemLayout]:
        title_size, label_size, quote_size = sizes
        item_gap = max(1.0, body_size * self.item_gap_em)
        count = len(subset)
        results: list[ItemLayout] = []
        for idx, item in enumerate(subset, start=1):
            marker = self._marker_for(idx, count, body_size, label_size)
            if self._single_quote:
                style = self.styles.quote
                size = quote_size
            elif item.type == "quote" and self.spec.quotes_italic:
                style = self.styles.item_quote
                size = body_size
            else:
                style = self.styles.body
                size = body_size
            text_width = max(1.0, col_width - marker.gutter)
            text = self._style_text(
                item.text,
                style,
                size,
                text_width,
                max_lines=max_lines_per_item,
                cleanup=(item.type == "quote"),
            )
            marker_font_height = 0.0
            if marker.kind in ("index", "bracket"):
                marker_font_height = marker.font_size
            elif marker.kind == "badge":
                marker_font_height = marker.diameter
            height = max(text.height, marker_font_height)
            results.append(
                ItemLayout(
                    index=idx,
                    item=item,
                    text=text,
                    marker=marker,
                    height=height,
                    done=bool(item.done),
                )
            )
        return results

    @staticmethod
    def _partition_columns(
        heights: Sequence[float], columns: int, gap: float
    ) -> list[list[int]]:
        n = len(heights)
        if n == 0:
            return []
        if columns <= 1 or n == 1:
            return [list(range(n))]
        columns = min(columns, n)
        prefix = [0.0]
        for h in heights:
            prefix.append(prefix[-1] + h)

        def segment_height(start: int, end: int) -> float:
            if end <= start:
                return 0.0
            return (prefix[end] - prefix[start]) + gap * (end - start - 1)

        inf = float("inf")
        dp = [[inf] * (n + 1) for _ in range(columns + 1)]
        split = [[0] * (n + 1) for _ in range(columns + 1)]
        dp[0][0] = 0.0
        for c in range(1, columns + 1):
            for i in range(c, n + 1):
                best = inf
                best_j = c - 1
                for j in range(c - 1, i):
                    previous = dp[c - 1][j]
                    if previous == inf:
                        continue
                    value = max(previous, segment_height(j, i))
                    if value < best - 1e-9:
                        best = value
                        best_j = j
                dp[c][i] = best
                split[c][i] = best_j
        groups: list[list[int]] = []
        i = n
        for c in range(columns, 0, -1):
            j = split[c][i]
            groups.append(list(range(j, i)))
            i = j
        groups.reverse()
        return groups

    def _build_plan_at(
        self,
        body_size: int,
        columns: int,
        *,
        title_enabled: bool = True,
        max_title_lines: int = 3,
        max_lines_per_item: int | None = None,
        item_indexes: list[int] | None = None,
    ) -> LayoutPlan:
        indexes = list(range(len(self.items))) if item_indexes is None else list(item_indexes)
        subset = [self.items[i] for i in indexes]
        actual_columns = max(1, min(columns, max(1, len(subset))))
        title_size, label_size, quote_size = self._sizes(body_size)
        content_x, content_width, col_width, col_gap, item_gap = self._geometry(
            body_size, actual_columns
        )
        align = self.styles.align

        header_layout = self._build_header(
            body_size,
            title_size,
            content_width,
            title_enabled=title_enabled,
            max_title_lines=max_title_lines,
        )
        item_layouts = self._build_items(
            subset,
            body_size,
            (title_size, label_size, quote_size),
            col_width,
            max_lines_per_item=max_lines_per_item,
        )
        if self.adaptive and actual_columns == 1:
            # Shrink-wrap the block to its widest line so the configured
            # position applies to the visible text, not an invisible box.
            natural = 0.0
            if header_layout.title is not None:
                natural = header_layout.title.width
            for layout in item_layouts:
                natural = max(natural, layout.marker.gutter + layout.text.width)
            if 0.0 < natural < content_width:
                content_width = float(math.ceil(natural))
                col_width = content_width
                content_x = self._place_x(content_width)
        horizontal_ok = True
        for layout in item_layouts:
            text_width = max(1.0, col_width - layout.marker.gutter)
            if layout.text.width > text_width + 1.0:
                horizontal_ok = False
            if layout.marker.gutter >= col_width:
                horizontal_ok = False

        heights = [layout.height for layout in item_layouts]
        if actual_columns > 1 and len(heights) > 1:
            groups = self._partition_columns(heights, actual_columns, item_gap)
        elif heights:
            groups = [list(range(len(heights)))]
        else:
            groups = []
        if len(groups) < actual_columns:
            actual_columns = max(1, len(groups)) if groups else 1
            # Keep geometry consistent if an empty column disappeared.
            if actual_columns != columns and actual_columns != (
                max(1, min(columns, max(1, len(subset))))
            ):
                content_x, content_width, col_width, col_gap, item_gap = self._geometry(
                    body_size, actual_columns
                )
                header_layout = self._build_header(
                    body_size,
                    title_size,
                    content_width,
                    title_enabled=title_enabled,
                    max_title_lines=max_title_lines,
                )
                item_layouts = self._build_items(
                    subset,
                    body_size,
                    (title_size, label_size, quote_size),
                    col_width,
                    max_lines_per_item=max_lines_per_item,
                )
                groups = [list(range(len(heights)))]
        col_heights: list[float] = []
        for group in groups:
            if group:
                h = sum(heights[i] for i in group) + item_gap * (len(group) - 1)
            else:
                h = 0.0
            col_heights.append(h)
        items_region_height = max(col_heights) if col_heights else 0.0
        total_height = header_layout.height + items_region_height
        fits = horizontal_ok and total_height <= self.safe.height + 0.5
        within_fill = True
        if self.adaptive:
            within_fill = total_height <= self.safe.height * self.fill_limit + 0.5
            block_top = self._place_y(total_height)
        else:
            if self.spec.valign == "top":
                valign_factor = 0.0
            elif self.spec.valign == "bottom":
                valign_factor = 1.0
            else:
                valign_factor = 0.5
            block_top = self.safe.top + (self.safe.height - total_height) * valign_factor
            if block_top < self.safe.top:
                block_top = float(self.safe.top)

        # Position header.
        positioned_header: PositionedHeader | None = None
        cursor_y = block_top
        if header_layout.title is not None:
            title_layout = header_layout.title
            title_lines: list[PositionedLine] = []
            text_left = math.inf
            text_right = -math.inf
            for i, line in enumerate(title_layout.lines):
                line_top = cursor_y + i * title_layout.line_height_px
                baseline = line_top + title_layout.baseline_offset
                if align == "center":
                    line_x = content_x + (content_width - line.width) / 2.0
                elif align == "right":
                    line_x = content_x + content_width - line.width
                else:
                    line_x = content_x
                title_lines.append(PositionedLine(line, line_x, line_top, baseline))
                text_left = min(text_left, line_x)
                text_right = max(text_right, line_x + line.width)
            if not title_lines:
                text_left = content_x
                text_right = content_x
            title_box = (
                int(math.floor(text_left)),
                int(math.floor(cursor_y)),
                int(math.ceil(text_right)),
                int(math.ceil(cursor_y + title_layout.height)),
            )
            rule_rect: tuple[float, float, float, float] | None = None
            if header_layout.rule_kind != "none":
                thickness = header_layout.rule_thickness
                rule_y = cursor_y + title_layout.height + header_layout.rule_gap_px
                if header_layout.rule_kind in ("full", "hud"):
                    rule_width = content_width
                else:
                    rule_width = min(
                        content_width,
                        max(
                            thickness * 2.0,
                            self.spec.header_rule_width * self.styles.res_scale,
                        ),
                    )
                if align == "center":
                    rule_x = content_x + (content_width - rule_width) / 2.0
                elif align == "right":
                    rule_x = content_x + content_width - rule_width
                else:
                    rule_x = content_x
                rule_rect = (rule_x, rule_y, rule_x + rule_width, rule_y + thickness)
            positioned_header = PositionedHeader(
                title=PositionedTitle(title_layout, title_lines, title_box),
                rule_kind=header_layout.rule_kind,
                rule_rect=rule_rect,
                rule_thickness=header_layout.rule_thickness,
                top=block_top,
                height=header_layout.height,
                gap_px=header_layout.gap_px,
            )
            cursor_y = block_top + header_layout.height

        # Position columns and items.
        positioned_columns: list[PositionedColumn] = []
        text_col_top = block_top + header_layout.height
        for col_index, group in enumerate(groups):
            col_x = content_x + col_index * (col_width + col_gap)
            y = text_col_top
            positioned_items: list[PositionedItem] = []
            for g_idx, layout_index in enumerate(group):
                layout = item_layouts[layout_index]
                item_y = y
                text = layout.text
                text_x0 = col_x + layout.marker.gutter
                text_area_width = max(1.0, col_width - layout.marker.gutter)
                lines: list[PositionedLine] = []
                gutter = layout.marker.gutter
                for i, line in enumerate(text.lines):
                    line_top = item_y + i * text.line_height_px
                    baseline = line_top + text.baseline_offset
                    if self.adaptive and align == "center":
                        # Center the marker and text together as one unit.
                        line_x = col_x + (col_width - gutter - line.width) / 2.0 + gutter
                    elif align == "center":
                        line_x = text_x0 + (text_area_width - line.width) / 2.0
                    elif align == "right":
                        line_x = text_x0 + text_area_width - line.width
                    else:
                        line_x = text_x0
                    lines.append(PositionedLine(line, line_x, line_top, baseline))
                first_baseline = lines[0].baseline if lines else item_y
                # Adaptive layouts keep markers next to the first line of text.
                marker_col_x = (
                    lines[0].x - gutter
                    if self.adaptive and lines and align != "left"
                    else col_x
                )
                marker_x = marker_col_x
                marker_baseline = first_baseline
                marker_center_x = marker_col_x
                marker_center_y = first_baseline - text.size * 0.33
                if layout.marker.kind == "shape":
                    marker_center_x = marker_col_x + layout.marker.size / 2.0
                elif layout.marker.kind in ("index", "bracket"):
                    marker_x = marker_col_x
                elif layout.marker.kind == "badge":
                    marker_center_x = marker_col_x + layout.marker.diameter / 2.0
                    marker_center_y = first_baseline - text.size * 0.33
                gap_after = item_gap if g_idx < len(group) - 1 else 0.0
                item_box = (
                    int(math.floor(col_x)),
                    int(math.floor(item_y)),
                    int(math.ceil(col_x + col_width)),
                    int(math.ceil(item_y + layout.height)),
                )
                positioned_items.append(
                    PositionedItem(
                        layout=layout,
                        box=item_box,
                        lines=lines,
                        marker_x=marker_x,
                        marker_baseline=marker_baseline,
                        marker_center_x=marker_center_x,
                        marker_center_y=marker_center_y,
                        gap_after_px=gap_after,
                        column=col_index,
                        text_x=text_x0,
                        text_width=text_area_width,
                    )
                )
                y += layout.height + gap_after
            positioned_columns.append(
                PositionedColumn(
                    x=col_x,
                    width=col_width,
                    items=positioned_items,
                    height=col_heights[col_index] if col_index < len(col_heights) else 0.0,
                )
            )

        block_rect = (
            content_x,
            block_top,
            content_x + content_width,
            block_top + total_height,
        )
        truncated = bool(header_layout.title and header_layout.title.truncated)
        truncated = truncated or any(layout.text.truncated for layout in item_layouts)
        return LayoutPlan(
            spec=self.spec,
            safe=self.safe,
            width=self.width,
            height=self.height,
            body_size=body_size,
            title_size=title_size,
            label_size=label_size,
            quote_size=quote_size,
            columns_count=actual_columns,
            content_x=content_x,
            content_width=content_width,
            col_width=col_width,
            col_gap=col_gap,
            header=positioned_header,
            columns=positioned_columns,
            block_rect=block_rect,
            items_total=len(self.items),
            items_rendered=len(item_layouts),
            truncated=truncated,
            fits=fits,
            horizontal_ok=horizontal_ok,
            within_fill=within_fill,
        )

    # --------------------------------------------------------------- fitting
    def _best_fitting(
        self, columns: int
    ) -> LayoutPlan | None:
        if self.min_body > self.max_body:
            return None
        low_plan = self._build_plan_at(self.min_body, columns)
        if not low_plan.fits:
            return None
        best = low_plan
        if not low_plan.within_fill:
            return best
        low = self.min_body + 1
        high = self.max_body
        while low <= high:
            mid = (low + high) // 2
            plan = self._build_plan_at(mid, columns)
            if plan.fits and plan.within_fill:
                best = plan
                low = mid + 1
            else:
                high = mid - 1
        return best

    def _single_item_trim_plan(
        self, columns: int, dropped: list[ContentItem]
    ) -> LayoutPlan:
        indexes = [0]
        probe = self._build_plan_at(
            self.min_body,
            columns,
            title_enabled=False,
            max_lines_per_item=None,
            item_indexes=indexes,
        )
        if probe.fits:
            probe.dropped_items = dropped
            probe.truncated = True
            return probe
        natural_lines = 1
        if probe.columns and probe.columns[0].items:
            natural_lines = len(probe.columns[0].items[0].layout.text.lines)
        low = 1
        high = max(1, natural_lines - 1)
        best: LayoutPlan | None = None
        while low <= high:
            mid = (low + high) // 2
            plan = self._build_plan_at(
                self.min_body,
                columns,
                title_enabled=False,
                max_lines_per_item=mid,
                item_indexes=indexes,
            )
            if plan.fits:
                best = plan
                low = mid + 1
            else:
                high = mid - 1
        if best is not None:
            best.dropped_items = dropped
            best.truncated = True
            return best
        # Even one line does not fit: render background only.
        empty = self._build_plan_at(
            self.min_body,
            columns,
            title_enabled=False,
            item_indexes=[],
        )
        empty.dropped_items = dropped + [self.items[0]]
        empty.truncated = True
        empty.fits = True
        return empty

    def _truncated_plan(self, columns: int) -> LayoutPlan:
        count = len(self.items)
        cap = None if count == 1 else (4 if count <= 4 else 3)
        # 1. Keep the title if possible with capped item lines.
        for title_enabled in (True, False):
            plan = self._build_plan_at(
                self.min_body,
                columns,
                title_enabled=title_enabled,
                max_title_lines=2,
                max_lines_per_item=cap,
            )
            if plan.fits:
                if not title_enabled and self.title_text:
                    plan.title_omitted = True
                    plan.truncated = True
                return plan
        # 2. Drop trailing items until the remaining content fits.
        dropped_indexes: list[int] = []
        indexes = list(range(count))
        while len(indexes) > 1:
            dropped_indexes.append(indexes.pop())
            plan = self._build_plan_at(
                self.min_body,
                columns,
                title_enabled=False,
                max_title_lines=2,
                max_lines_per_item=cap,
                item_indexes=indexes,
            )
            if plan.fits:
                plan.dropped_items = [self.items[i] for i in reversed(dropped_indexes)]
                plan.title_omitted = bool(self.title_text)
                plan.truncated = True
                return plan
        dropped = [self.items[i] for i in reversed(dropped_indexes)]
        if count >= 1:
            plan = self._single_item_trim_plan(columns, dropped)
            plan.title_omitted = bool(self.title_text)
            return plan
        empty = self._build_plan_at(
            self.min_body, columns, title_enabled=False, item_indexes=[]
        )
        empty.dropped_items = list(self.items)
        empty.truncated = True
        empty.fits = True
        return empty

    def build(self) -> LayoutPlan | None:
        if not self.items and not self.title_text:
            return None
        if not self.items:
            # A document with only a title: build header-only layout.
            columns = 1
            best = self._best_fitting(columns)
            if best is not None:
                return best
            plan = self._build_plan_at(
                self.min_body,
                columns,
                max_title_lines=2,
                item_indexes=[],
            )
            plan.fits = True
            plan.truncated = plan.truncated or bool(self.title_text)
            return plan

        candidates = self._candidate_columns()
        fitting: list[LayoutPlan] = []
        for columns in candidates:
            plan = self._best_fitting(columns)
            if plan is not None:
                fitting.append(plan)
        if fitting:
            if self.adaptive:
                fitting.sort(key=lambda p: (-p.body_size, p.columns_count))
            else:
                fitting.sort(key=lambda p: (-p.body_size, -p.columns_count))
            return fitting[0]

        truncated_plans = [self._truncated_plan(columns) for columns in candidates]
        truncated_plans.sort(
            key=lambda p: (
                -p.items_rendered,
                sum(1 for c in p.columns for it in c.items if it.layout.text.truncated),
                p.columns_count,
                -p.body_size,
            )
        )
        return truncated_plans[0]


# ---------------------------------------------------------------------------
# Background treatment and drawing
# ---------------------------------------------------------------------------


def _tone_for(
    spec: PresetSpec,
    contrast: ContrastPreferences,
    background_rgb: Image.Image,
    boxes: Iterable[tuple[int, int, int, int]],
) -> str:
    if contrast.tone != "auto":
        return contrast.tone
    if spec.scrim_tone != "auto":
        return spec.scrim_tone
    avg = average_gray(background_rgb, boxes)
    return "light" if avg >= 138.0 else "dark"


def _scrim_colors(tone: str) -> tuple[RGB, RGB]:
    """Return (scrim fill color, approximate grayscale level of scrim)."""
    if tone == "light":
        return (250, 248, 243), 248.0
    return (8, 10, 14), 10.0


def _apply_base_treatment(
    canvas: Image.Image,
    spec: PresetSpec,
    palette: dict[str, Any],
    typo_align: str,
    tone: str,
    strength: float,
    *,
    block: tuple[float, float, float, float] | None = None,
) -> Image.Image:
    """Apply the preset's background treatment.

    ``block`` is the text block rectangle. When given (adaptive layouts),
    decorative elements are placed relative to the text instead of at fixed
    canvas positions, so they follow the configured position.
    """
    width, height = canvas.size
    scrim_color, _scrim_gray = _scrim_colors(tone)
    style = spec.scrim_style
    strength = max(0.0, min(1.0, strength))
    if block is not None:
        # Directional washes come from the side the block sits on, which can
        # differ from its text alignment.
        block_center = (block[0] + block[2]) / 2.0 / max(1, width)
        if block_center < 0.4:
            typo_align = "left"
        elif block_center > 0.6:
            typo_align = "right"
        else:
            typo_align = "center"

    if style == "minimal":
        base_color = scrim_color
        # A soft directional wash from the text side plus a light veil.
        if typo_align == "center":
            mask = make_radial_mask(
                (width, height),
                center_alpha=0.42 * strength,
                edge_alpha=0.04 * strength,
                center=(0.5, 0.5),
                radius=0.95,
            )
            canvas = apply_color_mask(canvas, base_color, mask)
        elif typo_align == "right":
            mask = make_linear_mask(
                (width, height),
                0.55 * strength,
                0.02 * strength,
                "horizontal",
                start=0.0,
                end=0.9,
            )
            mask = mask.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            canvas = apply_color_mask(canvas, base_color, mask)
        else:
            mask = make_linear_mask(
                (width, height),
                0.55 * strength,
                0.02 * strength,
                "horizontal",
                start=0.0,
                end=0.9,
            )
            canvas = apply_color_mask(canvas, base_color, mask)
        canvas = apply_uniform_veil(canvas, base_color, 0.10 * strength)
        return canvas

    if style == "editorial":
        if typo_align == "right":
            mask = make_linear_mask(
                (width, height),
                strength,
                0.0,
                "horizontal",
                start=0.0,
                end=0.78,
            ).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            canvas = apply_color_mask(canvas, scrim_color, mask)
        elif typo_align == "center":
            canvas = apply_uniform_veil(canvas, scrim_color, strength * 0.55)
            mask = make_linear_mask(
                (width, height),
                0.0,
                strength * 0.55,
                "vertical",
                start=0.0,
                end=1.0,
            )
            canvas = apply_color_mask(canvas, scrim_color, mask)
        else:
            mask = make_linear_mask(
                (width, height),
                strength,
                0.0,
                "horizontal",
                start=0.0,
                end=0.78,
            )
            canvas = apply_color_mask(canvas, scrim_color, mask)
        return canvas

    if style == "artistic":
        accent = _accent_for_palette(palette, spec)
        wash = mix(scrim_color, accent, 0.18)
        mask = make_linear_mask(
            (width, height),
            strength * 0.92,
            strength * 0.10,
            "diagonal-reverse",
            start=0.0,
            end=1.0,
        )
        canvas = apply_color_mask(canvas, wash, mask)
        # Large geometric accent shapes placed in the background.
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer, "RGBA")
        scale = min(width, height) / 1080.0
        radius = int(round(300 * scale))
        cx = int(round(width * 0.84))
        cy = int(round(height * 0.36))
        if block is not None:
            block_center = (block[0] + block[2]) / 2.0
            if block_center > width * 0.55:
                cx = int(round(width * 0.16))
        draw.ellipse(
            [cx - radius, cy - radius, cx + radius, cy + radius],
            fill=with_alpha(accent, 0.16),
        )
        ring_radius = int(round(390 * scale))
        ring_width = max(1, int(round(4 * scale)))
        draw.ellipse(
            [
                cx - ring_radius,
                cy - ring_radius,
                cx + ring_radius,
                cy + ring_radius,
            ],
            outline=with_alpha(accent, 0.38),
            width=ring_width,
        )
        # Offset translucent pane from the opposite corner.
        pane_w = int(round(width * 0.46))
        pane_h = int(round(height * 0.72))
        pane_x = int(round(-width * 0.14))
        pane_y = int(round(height * 0.18))
        if block is not None:
            # A pane that hugs the text block and bleeds off the side the
            # text is aligned to.
            pad_x = 64 * scale
            pad_y = 56 * scale
            left, top, right, bottom = block
            pane_y = int(round(top - pad_y))
            pane_h = int(round(bottom - top + 2 * pad_y))
            bleed = int(round(48 * scale)) + 1
            if typo_align == "right":
                pane_x = int(round(left - pad_x))
                pane_w = width + bleed - pane_x
            elif typo_align == "center":
                pane_x = int(round(left - pad_x))
                pane_w = int(round(right - left + 2 * pad_x))
            else:
                pane_x = -bleed
                pane_w = int(round(right + pad_x)) - pane_x
        draw.rounded_rectangle(
            [pane_x, pane_y, pane_x + pane_w, pane_y + pane_h],
            radius=int(round(48 * scale)),
            fill=with_alpha(mix(scrim_color, accent, 0.25), 0.30),
        )
        canvas = Image.alpha_composite(canvas.convert("RGBA"), layer)
        return canvas.convert("RGBA")

    if style == "futuristic":
        canvas = apply_uniform_veil(canvas, scrim_color, strength * 0.52)
        mask = make_linear_mask(
            (width, height),
            strength * 0.35,
            0.0,
            "vertical",
            start=0.0,
            end=1.0,
        )
        canvas = apply_color_mask(canvas, scrim_color, mask)
        # Subtle scanline texture.
        scale = min(width, height) / 1080.0
        spacing = max(3, int(round(5 * scale)))
        if height >= spacing * 4:
            scan = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(scan, "RGBA")
            line_color = with_alpha((220, 245, 255), 0.035)
            tile = Image.new("RGBA", (width, spacing), (0, 0, 0, 0))
            ImageDraw.Draw(tile, "RGBA").line(
                [(0, spacing // 2), (width, spacing // 2)],
                fill=line_color,
                width=1,
            )
            for y in range(0, height, spacing):
                scan.paste(tile, (0, y))
            # Faint grid lines.
            grid_color = with_alpha((210, 240, 255), 0.05)
            step = max(80, int(round(120 * scale)))
            for x in range(step, width, step):
                draw.line([(x, 0), (x, height)], fill=grid_color, width=1)
            canvas = Image.alpha_composite(canvas.convert("RGBA"), scan)
        return canvas.convert("RGBA")

    if style == "photography":
        canvas = apply_uniform_veil(canvas, scrim_color, strength * 0.16)
        mask = make_linear_mask(
            (width, height),
            0.0,
            strength,
            "vertical",
            start=0.32,
            end=1.0,
        )
        canvas = apply_color_mask(canvas, scrim_color, mask)
        radial = make_radial_mask(
            (width, height),
            center_alpha=0.0,
            edge_alpha=0.22 * strength,
            center=(0.5, 0.47),
            radius=1.25,
        )
        canvas = apply_color_mask(canvas, scrim_color, radial)
        return canvas

    # Fallback: a plain uniform veil.
    return apply_uniform_veil(canvas, scrim_color, strength * 0.5)


def _accent_for_palette(palette: dict[str, Any], spec: PresetSpec) -> RGB:
    accent = parse_color(
        palette.get("accent", palette.get("accent_color")),
        default=(200, 161, 90),
    )
    style = spec.accent_style
    if style == "warm":
        warm = (214, 172, 118)
        accent = mix(accent, warm, 0.32)
        accent = adjust_luminance(accent, 0.05)
    elif style == "vibrant":
        accent = boost_vibrancy(accent, saturation=0.22, lightness=0.10)
    elif style == "neon":
        accent = boost_vibrancy(accent, saturation=0.35, lightness=0.22)
    return accent


def _lighten_or_darken(
    color: RGB, tone: str, target_luma: float = 0.72
) -> RGB:
    luma = relative_luminance(color)
    if tone == "dark":
        if luma < target_luma:
            return adjust_luminance(color, target_luma - luma)
    else:
        if luma > 1.0 - target_luma:
            return adjust_luminance(color, (1.0 - target_luma) - luma)
    return color


def _prepare_background(
    background: Image.Image,
    plan: LayoutPlan,
    spec: PresetSpec,
    prefs: CompositionPreferences,
    palette: dict[str, Any],
    align: str,
    reference: Mapping[str, Any] | None = None,
) -> tuple[Image.Image, RGB, RGB, float, str, float, dict[str, Any]]:
    """Apply scrim/contrast treatment and return rendered foreground state.

    When *reference* is a prior composition metadata snapshot, its resolved
    tone, text color and accent color are preserved. Only the minimum contrast
    adjustment needed for the new background is applied.
    """
    contrast = prefs.contrast
    base_rgb = background.convert("RGB")
    boxes = plan.content_boxes() or [
        (plan.safe.left, plan.safe.top, plan.safe.right, plan.safe.bottom)
    ]
    reference_meta = reference if isinstance(reference, Mapping) else {}
    reference_contrast = reference_meta.get("contrast")
    if not isinstance(reference_contrast, Mapping):
        reference_contrast = {}
    reference_tone = reference_contrast.get("tone")
    if reference_tone in ("dark", "light"):
        tone = str(reference_tone)
    else:
        tone = _tone_for(spec, contrast, base_rgb, boxes)

    palette_text = parse_color(
        palette.get("text_color", palette.get("text")), default=(245, 245, 240)
    )
    preserved_text: RGB | None = None
    if reference_meta.get("text_color") is not None:
        preserved_text = parse_color(reference_meta.get("text_color"), default=palette_text)
    if reference_meta.get("accent_color") is not None:
        accent = parse_color(
            reference_meta.get("accent_color"),
            default=_accent_for_palette(palette, spec),
        )
    else:
        accent = _accent_for_palette(palette, spec)

    strength = (
        contrast.scrim if contrast.scrim is not None else spec.scrim_strength
    )
    canvas = base_rgb.convert("RGBA")
    block = plan.block_rect if prefs.design_version >= 2 else None
    canvas = _apply_base_treatment(
        canvas, spec, palette, align, tone, strength, block=block
    )

    target_ratio = contrast.min_ratio if contrast.enabled else 1.0
    veil_gray = _scrim_colors(tone)[1]
    veil_color = _scrim_colors(tone)[0]
    high_text: RGB = (247, 245, 240)
    low_text: RGB = (20, 22, 26)
    if tone == "dark":
        standard = high_text
        candidate = (
            palette_text
            if relative_luminance(palette_text) >= 0.35
            else standard
        )
    else:
        standard = low_text
        candidate = (
            palette_text
            if relative_luminance(palette_text) <= 0.35
            else standard
        )
    if preserved_text is not None:
        text_color = preserved_text
    elif not contrast.enabled:
        text_color = palette_text
    else:
        text_color = candidate
        worst = worst_case_gray(
            canvas.convert("RGB"), boxes, for_light_text=(tone == "dark")
        )
        if (
            contrast_after_uniform_veil(
                candidate, worst, veil_gray, 0.92
            )
            < target_ratio
        ):
            text_color = standard

    if block is not None:
        # Darken or lighten only around the text block, never the whole image.
        feather = 0.12 * min(canvas.size)
        margin = 0.01 * min(canvas.size)
        veil_boxes = [
            (
                int(min(block[0], *(b[0] for b in boxes)) - margin),
                int(min(block[1], *(b[1] for b in boxes)) - margin),
                int(max(block[2], *(b[2] for b in boxes)) + margin),
                int(max(block[3], *(b[3] for b in boxes)) + margin),
            )
        ]

        def veil(image: Image.Image, alpha: float) -> Image.Image:
            return apply_local_veil(image, veil_color, alpha, veil_boxes, feather)

    else:

        def veil(image: Image.Image, alpha: float) -> Image.Image:
            return apply_uniform_veil(image, veil_color, alpha)

    applied_veil = 0.0
    if contrast.enabled:
        worst = worst_case_gray(
            canvas.convert("RGB"), boxes, for_light_text=(tone == "dark")
        )
        if contrast_against_gray(text_color, worst) < target_ratio:
            alpha = solve_veil_alpha(
                text_color, worst, veil_gray, target_ratio
            )
            if alpha > 0.0005:
                canvas = veil(canvas, alpha)
                applied_veil += alpha
            # Verify against the rendered result and nudge if needed.
            for _ in range(8):
                worst = worst_case_gray(
                    canvas.convert("RGB"), boxes, for_light_text=(tone == "dark")
                )
                if contrast_against_gray(text_color, worst) >= target_ratio:
                    break
                extra = solve_veil_alpha(text_color, worst, veil_gray, target_ratio)
                extra = max(extra + 0.003, 0.012)
                if applied_veil + extra > 0.98:
                    extra = max(0.0, 0.98 - applied_veil)
                if extra <= 0.0005:
                    break
                canvas = veil(canvas, extra)
                applied_veil += extra
    final_worst = worst_case_gray(
        canvas.convert("RGB"), boxes, for_light_text=(tone == "dark")
    )
    ratio = contrast_against_gray(text_color, final_worst)
    accent_target = max(3.0, min(target_ratio, target_ratio * 0.8))
    accent_before = accent
    if contrast.enabled:
        accent = ensure_accent_contrast(
            accent,
            final_worst,
            accent_target,
            light_text=(tone == "dark"),
        )
    adjustments = {
        "accent_adjusted": tuple(accent) != tuple(accent_before),
        "veil_opacity": float(applied_veil),
        "reference_veil_opacity": float(
            reference_contrast.get("veil_opacity", 0.0) or 0.0
        ),
        "text_color_preserved": preserved_text is not None,
    }
    return canvas, text_color, accent, ratio, tone, applied_veil, adjustments


def plan_alignment(plan: LayoutPlan) -> str:
    """Effective text alignment recorded by the planner's geometry."""
    safe = plan.safe
    content_x = plan.content_x
    content_right = content_x + plan.content_width
    left_gap = content_x - safe.left
    right_gap = safe.right - content_right
    if abs(left_gap - right_gap) < 1.0:
        return "center"
    if right_gap < left_gap:
        return "right"
    return "left"


def _aligned_x(box_left: float, box_width: float, width: float, align: str) -> float:
    if align == "center":
        return box_left + (box_width - width) / 2.0
    if align == "right":
        return box_left + box_width - width
    return box_left


def _draw_rule(
    draw: ImageDraw.ImageDraw,
    plan: LayoutPlan,
    accent: RGB,
    text_rgb: RGB,
) -> None:
    header = plan.header
    if not header or not header.rule_rect:
        return
    x0, y0, x1, y1 = header.rule_rect
    kind = header.rule_kind
    if kind in ("short", "bar"):
        if kind == "bar":
            radius = max(1, int(round((y1 - y0) / 2.0)))
            draw.rounded_rectangle(
                [x0, y0, x1, y1],
                radius=radius,
                fill=with_alpha(accent, 0.95),
            )
        else:
            draw.rectangle([x0, y0, x1, y1], fill=with_alpha(accent, 0.9))
        return
    if kind == "full":
        draw.rectangle([x0, y0, x1, y1], fill=with_alpha(accent, 0.85))
        return
    if kind == "hud":
        draw.rectangle([x0, y0, x1, y1], fill=with_alpha(text_rgb, 0.28))
        scale = min(plan.width, plan.height) / 1080.0
        seg = min(x1 - x0, max(12.0, 90.0 * scale))
        draw.rectangle([x0, y0, x0 + seg, y1], fill=with_alpha(accent, 0.95))
        tick_w = max(2.0, 8.0 * scale)
        draw.rectangle(
            [x1 - tick_w, max(0.0, y0 - 3.0 * max(1.0, scale)), x1, y1 + 3.0 * max(1.0, scale)],
            fill=with_alpha(accent, 0.85),
        )


def _draw_marker(
    draw: ImageDraw.ImageDraw,
    positioned: PositionedItem,
    accent: RGB,
    text_rgb: RGB,
    tone: str,
    *,
    scale: float,
) -> None:
    marker = positioned.layout.marker
    kind = marker.kind
    done = positioned.layout.done
    marker_alpha = 0.55 if done else 0.95
    color = with_alpha(accent, marker_alpha)
    if kind == "none":
        return
    if kind == "shape":
        size = marker.size
        cx, cy = positioned.marker_center_x, positioned.marker_center_y
        left, top, right, bottom = (
            cx - size / 2.0,
            cy - size / 2.0,
            cx + size / 2.0,
            cy + size / 2.0,
        )
        stroke = max(1, int(round(max(1.0, size * 0.14))))
        item_type = positioned.layout.item.type
        if done:
            draw.ellipse(
                [left, top, right, bottom], outline=color, width=stroke
            )
            # Small vector check mark.
            draw.line(
                [
                    (left + size * 0.24, cy + size * 0.02),
                    (cx - size * 0.02, cy + size * 0.24),
                    (right - size * 0.20, top + size * 0.20),
                ],
                fill=color,
                width=stroke,
                joint="curve",
            )
        elif item_type == "goal":
            draw.rounded_rectangle(
                [left, top, right, bottom],
                radius=max(1, int(round(size * 0.16))),
                outline=color,
                width=stroke,
            )
            dot = max(1.0, size * 0.16)
            draw.ellipse(
                [cx - dot, cy - dot, cx + dot, cy + dot],
                fill=with_alpha(accent, 0.9),
            )
        elif item_type == "reminder":
            draw.ellipse([left, top, right, bottom], outline=color, width=stroke)
            dot = max(1.0, size * 0.18)
            draw.ellipse(
                [cx - dot, cy - dot, cx + dot, cy + dot],
                fill=with_alpha(accent, 0.9),
            )
        elif item_type == "intention":
            draw.polygon(
                [(cx, top), (right, cy), (cx, bottom), (left, cy)],
                outline=color,
                width=stroke,
            )
            dot = max(1.0, size * 0.13)
            draw.ellipse(
                [cx - dot, cy - dot, cx + dot, cy + dot],
                fill=with_alpha(accent, 0.9),
            )
        elif item_type == "quote":
            bar_w = max(1.0, size * 0.30)
            draw.rounded_rectangle(
                [cx - bar_w / 2.0, top, cx + bar_w / 2.0, bottom],
                radius=max(1, int(round(bar_w / 2.0))),
                fill=with_alpha(accent, 0.9),
            )
        else:
            draw.ellipse([left, top, right, bottom], fill=with_alpha(accent, 0.9))
        return
    if kind == "badge":
        diameter = marker.diameter
        cx, cy = positioned.marker_center_x, positioned.marker_center_y
        radius = diameter / 2.0
        box = [cx - radius, cy - radius, cx + radius, cy + radius]
        if done:
            draw.ellipse(box, outline=with_alpha(accent, 0.65), width=max(1, int(round(max(1.0, scale)))))
            check_color = with_alpha(accent, 0.8)
            draw.line(
                [
                    (cx - radius * 0.38, cy + radius * 0.02),
                    (cx - radius * 0.06, cy + radius * 0.34),
                    (cx + radius * 0.40, cy - radius * 0.28),
                ],
                fill=check_color,
                width=max(1, int(round(max(1.2, diameter * 0.10)))),
                joint="curve",
            )
        else:
            draw.ellipse(box, fill=with_alpha(accent, 0.95))
            fill = (
                (18, 20, 24)
                if relative_luminance(accent) > 0.45
                else (250, 248, 244)
            )
            stack = marker.stack
            if stack is not None:
                text_w = marker.glyph_width
                text_fill = with_alpha(fill, 0.95)
                try:
                    ascent, descent = stack.metrics()
                    baseline = cy + (ascent - descent) / 2.0
                except Exception:
                    baseline = cy + marker.font_size * 0.35
                stack.draw(
                    draw,
                    cx - text_w / 2.0,
                    baseline,
                    marker.text,
                    text_fill,
                    tracking=marker.tracking_px,
                )
        return
    if kind in ("index", "bracket"):
        stack = marker.stack
        if stack is None:
            return
        fill = with_alpha(accent if kind == "index" else accent, 0.55 if done else 0.95)
        if done and kind == "index":
            fill = with_alpha(accent, 0.55)
        stack.draw(
            draw,
            positioned.marker_x,
            positioned.marker_baseline,
            marker.text,
            fill,
            tracking=marker.tracking_px,
        )
        return


def _draw_item_rule(
    draw: ImageDraw.ImageDraw,
    positioned: PositionedItem,
    accent: RGB,
    text_rgb: RGB,
) -> None:
    if positioned.gap_after_px <= 0:
        return
    y = positioned.box[3] + positioned.gap_after_px / 2.0
    color = with_alpha(
        accent if positioned.layout.item.type == "goal" else text_rgb, 0.22
    )
    draw.line(
        [(positioned.box[0], y), (positioned.box[2], y)],
        fill=color,
        width=1,
    )


def _draw_foreground_frame(
    draw: ImageDraw.ImageDraw,
    plan: LayoutPlan,
    accent: RGB,
    text_rgb: RGB,
) -> None:
    spec = plan.spec
    if spec.name != "futuristic":
        return
    # HUD corner brackets around the content block. They sit in the margin
    # outside the block (clamped to the canvas), so they never cover text.
    scale = min(plan.width, plan.height) / 1080.0
    pad = max(4.0, 22.0 * scale)
    inset = max(2.0, 4.0 * scale)
    left = max(inset, plan.block_rect[0] - pad)
    top = max(inset, plan.block_rect[1] - pad)
    right = min(plan.width - inset, plan.block_rect[2] + pad)
    bottom = min(plan.height - inset, plan.block_rect[3] + pad)
    if right <= left or bottom <= top:
        return
    length = max(4.0, min(20.0 * scale, pad, (right - left) * 0.1, (bottom - top) * 0.18))
    thickness = max(1, int(round(max(1.2, 2.6 * scale))))
    color = with_alpha(accent, 0.88)
    # top-left
    draw.line([(left, top), (left + length, top)], fill=color, width=thickness)
    draw.line([(left, top), (left, top + length)], fill=color, width=thickness)
    # top-right
    draw.line([(right - length, top), (right, top)], fill=color, width=thickness)
    draw.line([(right, top), (right, top + length)], fill=color, width=thickness)
    # bottom-left
    draw.line([(left, bottom), (left + length, bottom)], fill=color, width=thickness)
    draw.line([(left, bottom - length), (left, bottom)], fill=color, width=thickness)
    # bottom-right
    draw.line([(right - length, bottom), (right, bottom)], fill=color, width=thickness)
    draw.line([(right, bottom - length), (right, bottom)], fill=color, width=thickness)
    # Small accent square on the top-left corner of the bracket.
    square = max(2.0, 5.0 * scale)
    draw.rectangle(
        [left - square, top - square, left + square, top + square],
        fill=with_alpha(accent, 0.8),
    )


_LAYOUT_COMPARE_KEYS = (
    "preset",
    "canvas",
    "safe_area",
    "content_rect",
    "columns",
    "items_total",
    "items_rendered",
    "items",
    "title_box",
    "title_omitted",
    "truncated",
    "dropped_items",
    "font_sizes",
    "typography",
    "fonts_used",
    "placement",
)


def _placement_metadata(planner: _Planner) -> dict[str, Any]:
    prefs = planner.prefs
    position = prefs.position
    return {
        "design_version": prefs.design_version,
        "horizontal": position.horizontal or planner.spec.align,
        "vertical": position.vertical or planner.spec.valign,
        "offset_px": [round(planner.offset_x, 2), round(planner.offset_y, 2)],
        "alignment": planner.styles.align,
        "max_width_px": (
            round(planner.max_width_px, 2) if planner.max_width_px is not None else None
        ),
        "columns_setting": prefs.columns,
        "item_spacing_em": planner.item_gap_em,
        "section_spacing_em": planner.section_gap_em,
        "focus_band_px": round(planner.focus_band, 2),
        "type_scale": round(planner.type_scale, 4),
    }


def _replay_plan(planner: _Planner, reference: Mapping[str, Any]) -> LayoutPlan | None:
    """Reconstruct the original resolved layout plan when possible."""
    try:
        font_sizes = reference.get("font_sizes")
        if not isinstance(font_sizes, Mapping):
            return None
        body_size = font_sizes.get("body")
        columns = reference.get("columns")
        if (
            isinstance(body_size, bool)
            or not isinstance(body_size, int)
            or body_size <= 0
            or isinstance(columns, bool)
            or not isinstance(columns, int)
            or columns <= 0
        ):
            return None
        reference_items = reference.get("items")
        if not isinstance(reference_items, list):
            return None
        raw_indexes: list[int] = []
        any_truncated = False
        line_caps: list[int] = []
        for item in reference_items:
            if not isinstance(item, Mapping):
                continue
            index = item.get("index")
            if isinstance(index, int) and not isinstance(index, bool) and index >= 1:
                raw_indexes.append(index - 1)
            if item.get("truncated"):
                any_truncated = True
            lines = item.get("lines")
            if isinstance(lines, int) and not isinstance(lines, bool) and lines > 0:
                line_caps.append(lines)
        item_indexes: list[int] | None = None
        if raw_indexes:
            unique = sorted({idx for idx in raw_indexes if 0 <= idx < len(planner.items)})
            if len(unique) < len(planner.items):
                item_indexes = unique
        elif len(planner.items) > 0 and reference.get("items_rendered") == 0:
            item_indexes = []
        max_lines = max(line_caps) if any_truncated and line_caps else None
        title_enabled = not bool(reference.get("title_omitted", False))
        plan = planner._build_plan_at(
            body_size,
            columns,
            title_enabled=title_enabled,
            max_lines_per_item=max_lines,
            item_indexes=item_indexes,
        )
        if reference.get("truncated"):
            plan.truncated = True
        if reference.get("title_omitted"):
            plan.title_omitted = True
        dropped_ids = reference.get("dropped_items")
        if isinstance(dropped_ids, list):
            wanted = {str(item_id) for item_id in dropped_ids}
            if wanted:
                plan.dropped_items = [
                    item for item in planner.items if item.id in wanted
                ]
        return plan
    except Exception:
        return None


def _layout_deviations(
    reference: Mapping[str, Any], metadata: Mapping[str, Any]
) -> list[str]:
    deviations: list[str] = []
    for key in _LAYOUT_COMPARE_KEYS:
        if reference.get(key) != metadata.get(key):
            deviations.append(key)
    return deviations


class CompositionEngine:
    """Render a ContentDocument onto a background using a visual preset."""

    def render(
        self,
        background: Image.Image,
        document: ContentDocument,
        palette: dict[str, Any] | None,
        preferences: CompositionPreferences,
        resolution: tuple[int, int] | None = None,
        *,
        render_context: Mapping[str, Any] | None = None,
    ) -> CompositionResult:
        palette = dict(palette or {})
        context = dict(render_context) if isinstance(render_context, Mapping) else {}
        reference_layout = context.get("layout_snapshot")
        if not isinstance(reference_layout, Mapping):
            reference_layout = None
        width, height = resolution if resolution is not None else background.size
        width, height = int(width), int(height)
        if width <= 0 or height <= 0:
            raise ValueError("Resolution must be positive")
        if background.size != (width, height):
            background = ImageOps.fit(
                background, (width, height), Image.Resampling.LANCZOS
            )
        base_rgb = background.convert("RGB")

        spec = get_preset(preferences.preset)
        planner = _Planner(document, preferences, spec, width, height)
        plan = None
        if reference_layout is not None:
            plan = _replay_plan(planner, reference_layout)
        if plan is None:
            plan = planner.build()
        if plan is None:
            return CompositionResult(
                image=base_rgb,
                metadata={
                    "preset": spec.name,
                    "canvas": [width, height],
                    "items_total": 0,
                    "items_rendered": 0,
                    "truncated": False,
                    "safe_area": planner.safe.to_dict(),
                },
            )

        # Fix alignment used by background treatment using geometry true align.
        plan_spec = plan.spec
        alignment = planner.styles.align
        (
            canvas,
            text_rgb,
            accent,
            achieved_contrast,
            tone,
            veil,
            adjustments,
        ) = _prepare_background(
            base_rgb,
            plan,
            plan_spec,
            preferences,
            palette,
            alignment,
            reference=reference_layout,
        )

        draw = ImageDraw.Draw(canvas, "RGBA")
        scale = min(width, height) / 1080.0
        shadow_enabled = (
            preferences.contrast.enabled
            and preferences.contrast.shadow
            and plan_spec.shadow_default
        )
        shadow_color = (
            (0, 0, 0, 110) if tone == "dark" else (255, 255, 255, 100)
        )
        shadow_offset = max(1.0, round(2.0 * scale)) if shadow_enabled else 0.0
        text_alpha = 1.0
        text_fill = with_alpha(text_rgb, text_alpha)
        done_fill = with_alpha(text_rgb, 0.68)

        _draw_foreground_frame(draw, plan, accent, text_rgb)

        # Header title and rule.
        if plan.header and plan.header.title:
            title = plan.header.title
            style = title.text.stack
            for line in title.lines:
                if shadow_enabled:
                    style.draw(
                        draw,
                        line.x + shadow_offset,
                        line.baseline + shadow_offset,
                        line.line.text,
                        shadow_color,
                        tracking=title.text.tracking_px,
                    )
                style.draw(
                    draw,
                    line.x,
                    line.baseline,
                    line.line.text,
                    text_fill,
                    tracking=title.text.tracking_px,
                )
        _draw_rule(draw, plan, accent, text_rgb)

        # Items.
        for column in plan.columns:
            for positioned in column.items:
                layout = positioned.layout
                if plan_spec.item_rule:
                    _draw_item_rule(draw, positioned, accent, text_rgb)
                _draw_marker(
                    draw,
                    positioned,
                    accent,
                    text_rgb,
                    tone,
                    scale=scale,
                )
                fill = done_fill if layout.done else text_fill
                style = layout.text.stack
                for line in positioned.lines:
                    if shadow_enabled:
                        style.draw(
                            draw,
                            line.x + shadow_offset,
                            line.baseline + shadow_offset,
                            line.line.text,
                            shadow_color,
                            tracking=layout.text.tracking_px,
                        )
                    style.draw(
                        draw,
                        line.x,
                        line.baseline,
                        line.line.text,
                        fill,
                        tracking=layout.text.tracking_px,
                    )
                    if layout.done:
                        strike_y = line.baseline - layout.text.size * 0.30
                        draw.line(
                            [
                                (line.x, strike_y),
                                (line.x + line.line.width, strike_y),
                            ],
                            fill=with_alpha(text_rgb, 0.45),
                            width=max(1, int(round(max(1.0, 1.6 * scale)))),
                        )

        final_rgb = canvas.convert("RGB")
        metadata = self._metadata(
            plan,
            planner,
            text_rgb,
            accent,
            tone,
            veil,
            preferences,
            final_worst_contrast=achieved_contrast,
        )
        if reference_layout is not None:
            deviations = _layout_deviations(reference_layout, metadata)
            ref_contrast = reference_layout.get("contrast")
            if not isinstance(ref_contrast, Mapping):
                ref_contrast = {}
            reference_veil = float(ref_contrast.get("veil_opacity", 0.0) or 0.0)
            applied_veil = float(adjustments.get("veil_opacity", veil) or 0.0)
            accent_changed = bool(adjustments.get("accent_adjusted"))
            veil_delta = applied_veil - reference_veil
            contrast_adjusted = bool(
                accent_changed or abs(veil_delta) > 0.0005
            )
            metadata["refresh"] = {
                "layout_reused": not deviations,
                "layout_deviations": deviations,
                "palette_reused": True,
                "contrast_adjusted": contrast_adjusted,
                "contrast_adjustment": {
                    "veil_opacity": round(applied_veil, 4),
                    "reference_veil_opacity": round(reference_veil, 4),
                    "veil_delta": round(veil_delta, 4),
                    "accent_changed": accent_changed,
                    "text_color_preserved": bool(
                        adjustments.get("text_color_preserved")
                    ),
                },
            }
        return CompositionResult(image=final_rgb, metadata=metadata)

    @staticmethod
    def _metadata(
        plan: LayoutPlan,
        planner: _Planner,
        text_rgb: RGB,
        accent: RGB,
        tone: str,
        veil: float,
        prefs: CompositionPreferences,
        *,
        final_worst_contrast: float,
    ) -> dict[str, Any]:
        used_paths: set[str] = set()
        fallback_used = False

        def collect(stack: Any, text: str) -> None:
            nonlocal fallback_used
            if stack is None or not text:
                return
            try:
                paths = stack.used_paths(text)
            except Exception:
                return
            used_paths.update(paths)
            primary = getattr(stack, "primary_path", None)
            for path in paths:
                if path and path != primary:
                    fallback_used = True

        if plan.header and plan.header.title:
            collect(
                plan.header.title.text.stack,
                "".join(line.line.text for line in plan.header.title.lines),
            )
        for column in plan.columns:
            for positioned in column.items:
                collect(
                    positioned.layout.text.stack,
                    "".join(line.line.text for line in positioned.lines),
                )
                if positioned.layout.marker.stack is not None:
                    collect(
                        positioned.layout.marker.stack,
                        positioned.layout.marker.text,
                    )

        def rect_dict(rect: tuple[int, int, int, int]) -> dict[str, int]:
            left, top, right, bottom = rect
            return {
                "left": int(left),
                "top": int(top),
                "right": int(right),
                "bottom": int(bottom),
                "width": int(right - left),
                "height": int(bottom - top),
            }

        items: list[dict[str, Any]] = []
        for column in plan.columns:
            for positioned in column.items:
                layout = positioned.layout
                items.append(
                    {
                        "id": layout.item.id,
                        "text": layout.item.text,
                        "type": layout.item.type,
                        "done": layout.done,
                        "index": layout.index,
                        "column": positioned.column,
                        "box": rect_dict(positioned.box),
                        "lines": len(positioned.lines),
                        "font_size": layout.text.size,
                        "truncated": layout.text.truncated,
                    }
                )
        title_box = None
        if plan.header and plan.header.title:
            title_box = rect_dict(plan.header.title.box)
        return {
            "preset": plan.spec.name,
            "canvas": [plan.width, plan.height],
            "safe_area": plan.safe.to_dict(),
            "content_rect": {
                "left": round(plan.block_rect[0], 2),
                "top": round(plan.block_rect[1], 2),
                "right": round(plan.block_rect[2], 2),
                "bottom": round(plan.block_rect[3], 2),
                "width": round(plan.block_rect[2] - plan.block_rect[0], 2),
                "height": round(plan.block_rect[3] - plan.block_rect[1], 2),
            },
            "columns": plan.columns_count,
            "items_total": plan.items_total,
            "items_rendered": plan.items_rendered,
            "items": items,
            "title_box": title_box,
            "title_omitted": plan.title_omitted,
            "truncated": plan.truncated,
            "dropped_items": [item.id for item in plan.dropped_items],
            "font_sizes": {
                "title": plan.title_size,
                "body": plan.body_size,
                "label": plan.label_size,
                "quote": plan.quote_size,
            },
            "typography": {
                "display_family": planner.styles.display.family,
                "body_family": planner.styles.body.family,
                "label_family": planner.styles.label.family,
                "display_weight": planner.styles.display.weight,
                "body_weight": planner.styles.body.weight,
                "label_weight": planner.styles.label.weight,
                "alignment": planner.styles.align,
                "wrap": planner.styles.wrap,
                "line_height": planner.styles.line_height,
            },
            "fonts_used": sorted(
                {
                    path.rsplit("/", 1)[-1]
                    for path in used_paths
                    if path
                }
            ),
            **({"placement": _placement_metadata(planner)} if planner.adaptive else {}),
            "fallback_used": fallback_used,
            "text_color": list(text_rgb),
            "accent_color": list(accent),
            "contrast": {
                "enabled": prefs.contrast.enabled,
                "min_ratio": prefs.contrast.min_ratio,
                "ratio": round(float(final_worst_contrast), 3),
                "tone": tone,
                "veil_opacity": round(float(veil), 4),
            },
        }


def render_document(
    background: Image.Image,
    document: ContentDocument,
    palette: dict[str, Any] | None,
    preferences: CompositionPreferences,
    resolution: tuple[int, int] | None = None,
    *,
    render_context: Mapping[str, Any] | None = None,
) -> CompositionResult:
    """Convenience wrapper around :class:`CompositionEngine`."""
    return CompositionEngine().render(
        background,
        document,
        palette,
        preferences,
        resolution,
        render_context=render_context,
    )
