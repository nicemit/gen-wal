import math
import random

import numpy as np
from PIL import Image

from src.color.tones import mix, parse_rgb, tone
from src.providers.base import ImageProvider, register_provider


def _smooth_noise(rng: random.Random, xs: np.ndarray, cells: int) -> np.ndarray:
    """1-D value noise in [0, 1] with *cells* control points across *xs*."""
    points = np.array([rng.random() for _ in range(cells + 1)], np.float32)
    grid = np.linspace(xs.min(), xs.max(), cells + 1)
    values = np.interp(xs, grid, points)
    return values


class AuroraImageProvider(ImageProvider):
    """Curtains of aurora light over a dark horizon under a starfield."""

    def __init__(self, config):
        pass

    @classmethod
    def name(cls):
        return "aurora"

    def generate(self, seed: int, env: dict, theme_hints: dict, width: int = 1920, height: int = 1080) -> Image.Image:
        rng = random.Random(seed)
        palette = env.get("palette", {})
        bg = parse_rgb(palette.get("background"), "#0d1117")
        accent = parse_rgb(palette.get("accent"), "#58e6b0")
        secondary = parse_rgb(palette.get("secondary"), "#7a5cff")

        # Work at half resolution: the light has no detail finer than that.
        w = max(64, width // 2)
        h = max(36, height // 2)
        aspect = w / h
        xs = np.linspace(0.0, aspect, w, dtype=np.float32)
        ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]

        sky_top = np.array(tone(bg, 0.035, 0.55), np.float32)
        sky_low = np.array(tone(mix(bg, secondary, 0.4), 0.075, 0.45), np.float32)
        t = ys ** 1.3
        canvas = sky_top * (1 - t)[..., None] + sky_low * t[..., None]
        canvas = np.broadcast_to(canvas, (h, w, 3)).copy()

        star_rng = np.random.default_rng(rng.getrandbits(32))
        count = int(w * h / 700)
        sx = star_rng.integers(0, w, count)
        sy = star_rng.integers(0, int(h * 0.75), count)
        brightness = star_rng.random(count) ** 3 * 150
        canvas[sy, sx] += brightness[:, None]

        low_colour = np.array(tone(accent, 0.58, 0.85), np.float32)
        high_colour = np.array(tone(secondary, 0.52, 0.8), np.float32)
        light = np.zeros((h, w, 3), np.float32)
        for _ in range(rng.randint(2, 3)):
            base = rng.uniform(0.48, 0.66)
            phase_a, phase_b = rng.uniform(0, math.tau), rng.uniform(0, math.tau)
            baseline = (
                base
                + 0.07 * np.sin(xs * rng.uniform(0.6, 1.3) + phase_a)
                + 0.025 * np.sin(xs * rng.uniform(2.5, 4.0) + phase_b)
            )
            reach = rng.uniform(0.22, 0.4)
            rays = 0.62 + 0.38 * _smooth_noise(rng, xs, rng.randint(45, 80)) ** 1.4
            reach_x = reach * (0.55 + 0.7 * _smooth_noise(rng, xs, rng.randint(14, 24)))
            envelope = 0.2 + 0.8 * _smooth_noise(rng, xs, rng.randint(3, 6)) ** 1.3
            above = baseline[None, :] - ys
            curtain = np.where(
                above >= 0,
                np.exp(-above / (reach_x[None, :] * 0.42)),
                np.exp(-(above / 0.035) ** 2),
            )
            strength = curtain * (rays * envelope)[None, :] * rng.uniform(0.55, 0.85)
            blend = np.clip(above / reach, 0.0, 1.0)[..., None]
            colour = low_colour * (1 - blend) + high_colour * blend
            light += strength[..., None] * colour
        canvas += light * 0.9

        ridge_x = xs
        ridge = 0.88 - 0.035 * (
            np.sin(ridge_x * 1.7 + rng.uniform(0, math.tau))
            + 0.5 * np.sin(ridge_x * 4.3 + rng.uniform(0, math.tau))
            + 0.25 * np.sin(ridge_x * 9.1 + rng.uniform(0, math.tau))
        )
        land = np.clip((ys - ridge[None, :]) * h + 0.5, 0.0, 1.0)
        ground = np.array(tone(bg, 0.025, 0.4), np.float32)
        canvas += (ground - canvas) * land[..., None]

        image = Image.fromarray(np.clip(canvas + 0.5, 0, 255).astype(np.uint8), "RGB")
        return image.resize((width, height), Image.Resampling.BICUBIC)


register_provider('image', AuroraImageProvider)
