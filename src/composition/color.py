"""Color parsing, contrast maths and scrim helpers for composition."""
from __future__ import annotations

import colorsys
from typing import Any, Iterable, Sequence

from PIL import Image

RGB = tuple[int, int, int]


def parse_color(value: Any, default: RGB = (255, 255, 255)) -> RGB:
    """Parse a hex string, RGB tuple/list or named default into an RGB tuple."""
    if value is None:
        return default
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if len(text) == 3:
            text = "".join(ch * 2 for ch in text)
        if len(text) >= 6:
            try:
                return (
                    int(text[0:2], 16),
                    int(text[2:4], 16),
                    int(text[4:6], 16),
                )
            except ValueError:
                return default
        return default
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        try:
            return tuple(max(0, min(255, int(round(float(c))))) for c in value[:3])  # type: ignore[return-value]
        except (TypeError, ValueError):
            return default
    return default


def to_hex(rgb: Sequence[int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(int(rgb[0]), int(rgb[1]), int(rgb[2]))


def with_alpha(rgb: Sequence[int], alpha: float) -> tuple[int, int, int, int]:
    return (
        int(max(0, min(255, round(rgb[0])))),
        int(max(0, min(255, round(rgb[1])))),
        int(max(0, min(255, round(rgb[2])))),
        int(max(0, min(255, round(alpha * 255)))),
    )


def mix(left: Sequence[int], right: Sequence[int], amount: float) -> RGB:
    """Blend left -> right by amount in [0, 1]."""
    amount = max(0.0, min(1.0, float(amount)))
    return tuple(
        int(round(left[i] * (1.0 - amount) + right[i] * amount))
        for i in range(3)
    )  # type: ignore[return-value]


def desaturate(rgb: Sequence[int], amount: float) -> RGB:
    r, g, b = (c / 255.0 for c in rgb[:3])
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    s *= max(0.0, 1.0 - amount)
    nr, ng, nb = colorsys.hls_to_rgb(h, l, s)
    return int(round(nr * 255)), int(round(ng * 255)), int(round(nb * 255))


def adjust_luminance(rgb: Sequence[int], delta: float) -> RGB:
    r, g, b = (c / 255.0 for c in rgb[:3])
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    l = max(0.0, min(1.0, l + delta))
    nr, ng, nb = colorsys.hls_to_rgb(h, l, s)
    return int(round(nr * 255)), int(round(ng * 255)), int(round(nb * 255))


def boost_vibrancy(rgb: Sequence[int], saturation: float = 0.25, lightness: float = 0.12) -> RGB:
    r, g, b = (c / 255.0 for c in rgb[:3])
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    s = max(0.0, min(1.0, s + saturation))
    l = max(0.0, min(1.0, l + lightness))
    nr, ng, nb = colorsys.hls_to_rgb(h, l, s)
    return int(round(nr * 255)), int(round(ng * 255)), int(round(nb * 255))


def _linearize(channel: float) -> float:
    channel = max(0.0, min(1.0, channel / 255.0))
    if channel <= 0.03928:
        return channel / 12.92
    return ((channel + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: Sequence[int]) -> float:
    r, g, b = (_linearize(rgb[i]) for i in range(3))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def gray_relative_luminance(level: float) -> float:
    value = max(0, min(255, float(level)))
    return _linearize(value)


def contrast_ratio(foreground: Sequence[int], background: Sequence[int]) -> float:
    l1 = relative_luminance(foreground[:3])
    l2 = relative_luminance(background[:3])
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def contrast_against_gray(foreground: Sequence[int], gray_level: float) -> float:
    l1 = relative_luminance(foreground[:3])
    l2 = gray_relative_luminance(gray_level)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def blend_gray(level: float, target_level: float, alpha: float) -> float:
    alpha = max(0.0, min(1.0, alpha))
    return level * (1.0 - alpha) + target_level * alpha


def contrast_after_uniform_veil(
    foreground: Sequence[int],
    worst_gray: float,
    veil_gray: float,
    alpha: float,
) -> float:
    return contrast_against_gray(
        foreground, blend_gray(worst_gray, veil_gray, alpha)
    )


def solve_veil_alpha(
    foreground: Sequence[int],
    worst_gray: float,
    veil_gray: float,
    target_ratio: float,
    max_alpha: float = 0.92,
) -> float:
    """Smallest uniform veil alpha that reaches target contrast, or max_alpha."""
    if contrast_after_uniform_veil(foreground, worst_gray, veil_gray, 0.0) >= target_ratio:
        return 0.0
    if contrast_after_uniform_veil(foreground, worst_gray, veil_gray, max_alpha) < target_ratio:
        return max_alpha
    low, high = 0.0, max_alpha
    for _ in range(18):
        mid = (low + high) / 2.0
        if contrast_after_uniform_veil(foreground, worst_gray, veil_gray, mid) >= target_ratio:
            high = mid
        else:
            low = mid
    return high


def _merge_boxes(
    boxes: Iterable[tuple[int, int, int, int]], width: int, height: int
) -> list[tuple[int, int, int, int]]:
    merged: list[tuple[int, int, int, int]] = []
    for left, top, right, bottom in boxes:
        left = max(0, min(width, int(round(left))))
        right = max(0, min(width, int(round(right))))
        top = max(0, min(height, int(round(top))))
        bottom = max(0, min(height, int(round(bottom))))
        if right > left and bottom > top:
            merged.append((left, top, right, bottom))
    return merged


def worst_case_gray(
    image: Image.Image,
    boxes: Iterable[tuple[int, int, int, int]],
    *,
    for_light_text: bool = True,
) -> float:
    """Return a robust worst-case grayscale level (0..255) under the boxes.

    For light text the brightest pixels matter, for dark text the darkest.
    A near-extreme percentile (99.5% / 0.5%) is used so a single grain pixel
    does not force unnecessary scrimming.
    """
    if image.mode != "RGB":
        rgb = image.convert("RGB")
    else:
        rgb = image
    width, height = rgb.size
    rects = _merge_boxes(boxes, width, height)
    if not rects:
        rects = [(0, 0, width, height)]
    gray = rgb.convert("L")
    histogram = [0] * 256
    total = 0
    for rect in rects:
        region_hist = gray.crop(rect).histogram()
        for index, count in enumerate(region_hist):
            histogram[index] += count
        total += sum(region_hist)
    if total == 0:
        return 0.0
    if for_light_text:
        # Brightest robust background: 99.5th percentile.
        threshold = max(1.0, total * 0.005)
        running = 0
        for index in range(255, -1, -1):
            running += histogram[index]
            if running >= threshold:
                return float(index)
        return 255.0
    # Darkest robust background: 0.5th percentile.
    threshold = max(1.0, total * 0.005)
    running = 0
    for index in range(256):
        running += histogram[index]
        if running >= threshold:
            return float(index)
    return 0.0


def average_gray(image: Image.Image, boxes: Iterable[tuple[int, int, int, int]]) -> float:
    if image.mode != "RGB":
        rgb = image.convert("RGB")
    else:
        rgb = image
    width, height = rgb.size
    rects = _merge_boxes(boxes, width, height)
    if not rects:
        rects = [(0, 0, width, height)]
    gray = rgb.convert("L")
    histogram = [0] * 256
    total = 0
    for rect in rects:
        region_hist = gray.crop(rect).histogram()
        for index, count in enumerate(region_hist):
            histogram[index] += count
        total += sum(region_hist)
    if total == 0:
        return 0.0
    return sum(i * count for i, count in enumerate(histogram)) / total


def make_uniform_mask(size: tuple[int, int], alpha: float) -> Image.Image:
    value = int(round(max(0.0, min(1.0, alpha)) * 255))
    return Image.new("L", size, value)


def make_linear_mask(
    size: tuple[int, int],
    alpha_start: float,
    alpha_end: float,
    direction: str = "horizontal",
    *,
    start: float = 0.0,
    end: float = 1.0,
) -> Image.Image:
    """Build a linear gradient mask (horizontal/vertical/diagonal)."""
    width, height = size
    width = max(1, int(width))
    height = max(1, int(height))
    a0 = max(0.0, min(1.0, alpha_start))
    a1 = max(0.0, min(1.0, alpha_end))
    start = max(0.0, min(1.0, start))
    end = max(0.0, min(1.0, end))
    if end <= start:
        end = min(1.0, start + 1e-6)

    def value_at(t: float) -> int:
        t = max(0.0, min(1.0, t))
        local = 0.0 if t <= start else 1.0 if t >= end else (t - start) / (end - start)
        return int(round((a0 + (a1 - a0) * local) * 255))

    if direction == "horizontal":
        row = [value_at(x / max(1, width - 1)) for x in range(width)]
        strip = Image.new("L", (width, 1))
        strip.putdata(row)
        return strip.resize((width, height), Image.Resampling.BILINEAR)
    if direction == "vertical":
        column = [value_at(y / max(1, height - 1)) for y in range(height)]
        strip = Image.new("L", (1, height))
        strip.putdata(column)
        return strip.resize((width, height), Image.Resampling.BILINEAR)
    if direction in ("diagonal", "diagonal-reverse"):
        # Compute a low-resolution diagonal ramp and upscale it smoothly.
        small_w = min(width, 256)
        small_h = min(height, 256)
        data: list[int] = []
        for y in range(small_h):
            ty = y / max(1, small_h - 1)
            for x in range(small_w):
                tx = x / max(1, small_w - 1)
                if direction == "diagonal":
                    t = (tx + ty) / 2.0
                else:
                    t = (tx + (1.0 - ty)) / 2.0
                data.append(value_at(t))
        small = Image.new("L", (small_w, small_h))
        small.putdata(data)
        return small.resize((width, height), Image.Resampling.BILINEAR)
    raise ValueError(f"Unsupported gradient direction: {direction}")


def apply_color_mask(
    canvas: Image.Image,
    color: Sequence[int],
    mask: Image.Image,
) -> Image.Image:
    """Alpha-composite a solid color through a grayscale alpha mask."""
    base = canvas.convert("RGBA")
    fill = Image.new(
        "RGBA",
        base.size,
        (int(color[0]), int(color[1]), int(color[2]), 0),
    )
    fill.putalpha(mask.convert("L").resize(base.size))
    return Image.alpha_composite(base, fill)


def apply_uniform_veil(
    canvas: Image.Image, color: Sequence[int], alpha: float
) -> Image.Image:
    if alpha <= 0:
        return canvas
    mask = make_uniform_mask(canvas.size, alpha)
    return apply_color_mask(canvas, color, mask)


def make_feathered_box_mask(
    size: tuple[int, int],
    boxes: Iterable[tuple[int, int, int, int]],
    alpha: float,
    feather: float,
) -> Image.Image:
    """Close to *alpha* inside *boxes*, fading smoothly to zero over *feather* px.

    The mask has no hard edge anywhere: each box is grown by *feather* and
    blurred so that the original box still receives ~98% of *alpha*.
    """
    from PIL import ImageDraw, ImageFilter

    level = int(round(max(0.0, min(1.0, alpha)) * 255))
    # The mask is smooth, so it is built at quarter resolution and upscaled.
    scale = 0.25
    small = (max(1, round(size[0] * scale)), max(1, round(size[1] * scale)))
    pad = max(1.0, feather * scale)
    mask = Image.new("L", small, 0)
    draw = ImageDraw.Draw(mask)
    for left, top, right, bottom in boxes:
        if right <= left or bottom <= top:
            continue
        draw.rectangle(
            (left * scale - pad, top * scale - pad, right * scale + pad, bottom * scale + pad),
            fill=level,
        )
    mask = mask.filter(ImageFilter.GaussianBlur(pad / 2.0))
    return mask.resize(size, Image.Resampling.BILINEAR)


def apply_local_veil(
    canvas: Image.Image,
    color: Sequence[int],
    alpha: float,
    boxes: Iterable[tuple[int, int, int, int]],
    feather: float,
) -> Image.Image:
    """A veil limited to the text area, feathered so it has no visible edge."""
    if alpha <= 0:
        return canvas
    mask = make_feathered_box_mask(canvas.size, list(boxes), alpha, feather)
    return apply_color_mask(canvas, color, mask)


def ensure_accent_contrast(
    accent: Sequence[int],
    background_gray: float,
    target_ratio: float,
    *,
    light_text: bool,
) -> RGB:
    """Adjust an accent color's lightness until it remains legible."""
    rgb: RGB = (int(accent[0]), int(accent[1]), int(accent[2]))
    if contrast_against_gray(rgb, background_gray) >= target_ratio:
        return rgb
    direction = 0.08 if light_text else -0.08
    for _ in range(12):
        rgb = adjust_luminance(rgb, direction)
        if contrast_against_gray(rgb, background_gray) >= target_ratio:
            return rgb
    return (245, 243, 238) if light_text else (19, 21, 25)


def make_radial_mask(
    size: tuple[int, int],
    center_alpha: float,
    edge_alpha: float,
    *,
    center: tuple[float, float] = (0.5, 0.5),
    radius: float = 0.78,
) -> Image.Image:
    """Radial alpha mask: center_alpha at the center, edge_alpha at radius+."""
    width, height = max(1, int(size[0])), max(1, int(size[1]))
    small_w = min(width, 160)
    small_h = min(height, 160)
    ca = max(0.0, min(1.0, center_alpha))
    ea = max(0.0, min(1.0, edge_alpha))
    cx, cy = center
    data: list[int] = []
    for y in range(small_h):
        ny = (y / max(1, small_h - 1) - cy)
        for x in range(small_w):
            nx = (x / max(1, small_w - 1) - cx)
            # Correct for aspect so the falloff looks circular.
            dx = nx * (width / max(width, height))
            dy = ny * (height / max(width, height))
            dist = (dx * dx + dy * dy) ** 0.5 / max(1e-6, radius * 0.5)
            t = max(0.0, min(1.0, dist))
            alpha = ca + (ea - ca) * t
            data.append(int(round(alpha * 255)))
    small = Image.new("L", (small_w, small_h))
    small.putdata(data)
    return small.resize((width, height), Image.Resampling.BILINEAR)
