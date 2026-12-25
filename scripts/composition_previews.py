#!/usr/bin/env python3
"""Render composition previews for every preset at common display sizes.

Usage:
    python3 scripts/composition_previews.py [--out DIR] [--preset NAME ...]
        [--size WxH ...] [--items N] [--set KEY=JSON ...]

Writes one JPEG per preset and size plus ``contact-sheet.jpg``. ``--set``
applies composition overrides, e.g. ``--set position.horizontal='"center"'``.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PIL import Image, ImageDraw  # noqa: E402

from src.composition.engine import render_document  # noqa: E402
from src.composition.preferences import (  # noqa: E402
    SUPPORTED_PRESETS,
    CompositionPreferences,
    deep_merge,
)
from src.content.models import ContentDocument, ContentItem  # noqa: E402
from src.providers import auto_register, get_provider  # noqa: E402

SIZES = ((1920, 1080), (2560, 1440), (3440, 1440), (2048, 829))
ITEMS = (
    ("goal", "Ship the Gen-Wal release candidate"),
    ("goal", "Write the composition guide and record the demo"),
    ("reminder", "Stand up and stretch every hour"),
    ("goal", "Read twenty pages before bed"),
    ("intention", "Protect two hours of deep work each morning"),
    ("reminder", "Call Mum on Sunday"),
    ("goal", "Run 5 km three times this week"),
    ("intention", "Say no to meetings without an agenda"),
)
PALETTE = {
    "background": "#14161c",
    "primary": "#3b82f6",
    "secondary": "#f97316",
    "accent": "#a855f7",
    "text_color": "#f5f5f5",
}


def background(width: int, height: int, provider: str) -> Image.Image:
    auto_register()
    cfg = {"image_provider": provider}
    env = {"palette": PALETTE}
    image = get_provider("image", provider, cfg).generate(4242, env, cfg, width, height)
    return image.convert("RGB").resize((width, height))


def parse_overrides(pairs: list[str]) -> dict:
    overrides: dict = {}
    for pair in pairs:
        key, _, raw = pair.partition("=")
        value = json.loads(raw)
        node: dict = {}
        cursor = node
        parts = key.split(".")
        for part in parts[:-1]:
            cursor[part] = {}
            cursor = cursor[part]
        cursor[parts[-1]] = value
        overrides = deep_merge(overrides, node)
    return overrides


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="/tmp/genwal-previews")
    parser.add_argument("--preset", action="append", choices=SUPPORTED_PRESETS)
    parser.add_argument("--size", action="append")
    parser.add_argument("--items", type=int, default=5)
    parser.add_argument("--provider", default="mesh")
    parser.add_argument("--set", action="append", default=[], dest="overrides")
    args = parser.parse_args()

    presets = args.preset or list(SUPPORTED_PRESETS)
    sizes = (
        [tuple(int(v) for v in size.lower().split("x")) for size in args.size]
        if args.size
        else list(SIZES)
    )
    os.makedirs(args.out, exist_ok=True)
    document = ContentDocument(
        title="This week",
        items=[
            ContentItem(id=f"item-{index}", type=kind, text=text)
            for index, (kind, text) in enumerate(ITEMS[: args.items], start=1)
        ],
    )
    overrides = parse_overrides(args.overrides)
    thumbs: list[tuple[str, Image.Image]] = []
    for width, height in sizes:
        base = background(width, height, args.provider)
        for preset in presets:
            data = deep_merge(CompositionPreferences(preset=preset).to_dict(), overrides)
            prefs = CompositionPreferences.from_dict(data)
            result = render_document(base, document, PALETTE, prefs, (width, height))
            name = f"{preset}-{width}x{height}.jpg"
            result.image.save(os.path.join(args.out, name), "JPEG", quality=90)
            meta = result.metadata
            rect = meta.get("content_rect", {})
            print(
                f"{name:34} body={meta['font_sizes']['body']:>3} "
                f"title={meta['font_sizes']['title']:>3} cols={meta['columns']} "
                f"block={rect.get('width', 0):.0f}x{rect.get('height', 0):.0f} "
                f"({rect.get('width', 0) / width:.0%} x {rect.get('height', 0) / height:.0%})"
            )
            thumb = result.image.copy()
            thumb.thumbnail((860, 360))
            thumbs.append((name, thumb))

    columns = len(presets)
    cell_w = max(t.width for _, t in thumbs) + 20
    cell_h = max(t.height for _, t in thumbs) + 40
    rows = (len(thumbs) + columns - 1) // columns
    sheet = Image.new("RGB", (cell_w * columns, cell_h * rows), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    for index, (name, thumb) in enumerate(thumbs):
        x = (index % columns) * cell_w + 10
        y = (index // columns) * cell_h + 10
        sheet.paste(thumb, (x, y))
        draw.text((x, y + thumb.height + 6), name, fill=(200, 200, 200))
    sheet.save(os.path.join(args.out, "contact-sheet.jpg"), "JPEG", quality=85)
    print(f"Wrote {len(thumbs)} previews to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
