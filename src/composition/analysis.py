"""Coarse background analysis used to place text on photographs.

The measurement is deliberately simple (edge density and tonal variation in
vertical bands). It only reports a preferred side when the difference is
clear; otherwise callers keep the user's or preset's positioning.
"""
from __future__ import annotations

from typing import Any

from PIL import Image, ImageFilter, ImageStat

_BANDS = {"left": (0.0, 0.42), "center": (0.29, 0.71), "right": (0.58, 1.0)}
_SAMPLE_WIDTH = 320
RELIABLE_CONFIDENCE = 0.3


def _band_scores(gray: Image.Image, edges: Image.Image, left: float, right: float) -> dict[str, float]:
    w, h = gray.size
    box = (int(w * left), int(h * 0.1), max(int(w * left) + 1, int(w * right)), int(h * 0.9))
    tone = ImageStat.Stat(gray.crop(box))
    edge = ImageStat.Stat(edges.crop(box))
    busy = edge.mean[0] / 255.0 + 0.5 * tone.stddev[0] / 128.0
    return {"busyness": round(busy, 4), "luminance": round(tone.mean[0] / 255.0, 4)}


def image_accent(image: Image.Image) -> tuple[int, int, int] | None:
    """A representative accent colour taken from the photo itself.

    Returns None for near-monochrome images, where the palette accent is kept.
    """
    import colorsys

    thumb = image.convert("RGB").resize((96, 54), Image.Resampling.BILINEAR)
    quantized = thumb.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    palette = quantized.getpalette() or []
    counts = quantized.getcolors() or []
    total = sum(count for count, _ in counts) or 1
    best: tuple[float, tuple[int, int, int]] | None = None
    for count, index in counts:
        rgb = tuple(palette[index * 3 : index * 3 + 3])
        if len(rgb) < 3:
            continue
        hue, light, sat = colorsys.rgb_to_hls(*(c / 255.0 for c in rgb))
        if sat < 0.18 or not 0.2 <= light <= 0.85:
            continue
        score = sat * (count / total) ** 0.5
        if best is None or score > best[0]:
            best = (score, (int(rgb[0]), int(rgb[1]), int(rgb[2])))
    return best[1] if best else None


def analyze_background(image: Image.Image) -> dict[str, Any]:
    """Return per-band busyness/luminance and the quieter side, if clear."""
    width, height = image.size
    sample_h = max(1, round(_SAMPLE_WIDTH * height / max(1, width)))
    gray = image.convert("L").resize((_SAMPLE_WIDTH, sample_h), Image.Resampling.BILINEAR)
    edges = gray.filter(ImageFilter.FIND_EDGES)
    bands = {name: _band_scores(gray, edges, *span) for name, span in _BANDS.items()}
    left = bands["left"]["busyness"]
    right = bands["right"]["busyness"]
    quieter = "left" if left <= right else "right"
    busier = max(left, right)
    confidence = (busier - min(left, right)) / busier if busier > 1e-6 else 0.0
    return {
        "bands": bands,
        "quieter_side": quieter,
        "confidence": round(confidence, 3),
        "reliable": confidence >= RELIABLE_CONFIDENCE,
    }
