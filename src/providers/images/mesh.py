import random

import numpy as np
from PIL import Image

from src.color.tones import hue_shift, is_dark, parse_rgb, tone
from src.providers.base import ImageProvider, register_provider


class MeshImageProvider(ImageProvider):
    """Soft, deep colour fields lit from one side."""

    def __init__(self, config):
        pass

    @classmethod
    def name(cls):
        return "mesh"

    def generate(self, seed: int, env: dict, theme_hints: dict, width: int = 1920, height: int = 1080) -> Image.Image:
        rng = random.Random(seed)
        palette = env.get("palette", {})
        bg = parse_rgb(palette.get("background"), "#1e1e2e")
        accent = parse_rgb(palette.get("accent"), "#cba6f7")
        hues = [
            accent,
            parse_rgb(palette.get("secondary"), "#89b4fa"),
            parse_rgb(palette.get("highlight") or palette.get("primary"), "#f38ba8"),
            # Neighbouring hues keep a near-monochrome palette from going flat.
            hue_shift(accent, 0.07),
            hue_shift(accent, -0.09),
        ]
        dark = is_dark(bg)
        base = tone(bg, 0.045 if dark else 0.92, 0.45)
        levels = (0.10, 0.22, 0.36, 0.5) if dark else (0.58, 0.7, 0.8, 0.88)

        # Colour fields are evaluated on a coarse grid in normalised
        # coordinates, so the composition is identical at every resolution.
        aspect = width / height
        grid_h = max(2, min(height, 270))
        grid_w = max(2, round(grid_h * aspect))
        ys = np.linspace(0.0, 1.0, grid_h, dtype=np.float32)[:, None]
        xs = np.linspace(0.0, aspect, grid_w, dtype=np.float32)[None, :]

        total = np.full((grid_h, grid_w), 0.12, np.float32)
        rgb = np.array(base, np.float32) * total[..., None]
        for _ in range(rng.randint(5, 7)):
            colour = tone(rng.choice(hues), rng.choice(levels), 0.68)
            bx = rng.uniform(-0.1, 1.1) * aspect
            by = rng.uniform(-0.1, 1.1)
            rx = rng.uniform(0.18, 0.45) * aspect
            ry = rng.uniform(0.15, 0.4)
            weight = rng.uniform(0.4, 1.0) * np.exp(
                -(((xs - bx) / rx) ** 2 + ((ys - by) / ry) ** 2) ** 1.25
            )
            total += weight
            rgb += weight[..., None] * np.array(colour, np.float32)
        rgb /= total[..., None]

        # One soft key light and a gentle falloff away from it give depth.
        lx, ly = rng.uniform(0.1, 0.9) * aspect, rng.uniform(-0.2, 0.4)
        dist = np.sqrt((xs - lx) ** 2 + (ys - ly) ** 2) / max(aspect, 1.0)
        light = np.clip(1.15 - 0.6 * dist, 0.55, 1.15)
        rgb *= light[..., None]

        image = Image.fromarray(np.clip(rgb + 0.5, 0, 255).astype(np.uint8), "RGB")
        return image.resize((width, height), Image.Resampling.BICUBIC)


register_provider('image', MeshImageProvider)
