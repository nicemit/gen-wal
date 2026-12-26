import math
import random

import numpy as np
from PIL import Image

from src.color.tones import is_dark, mix, parse_rgb, tone
from src.providers.base import ImageProvider, register_provider
from src.seed import derive_seed


def _ridge_profile(rng: random.Random, xs: np.ndarray, roughness: float) -> np.ndarray:
    """Ridge line in [-1, 1]: broad smooth massifs with finer ridged detail."""
    profile = np.zeros_like(xs)
    amplitude, frequency, total = 1.0, rng.uniform(0.35, 0.7), 0.0
    for octave in range(5):
        phase = rng.uniform(0, math.tau)
        wave = np.sin(xs * frequency * math.tau + phase)
        if octave >= 2:
            wave = (1.0 - np.abs(wave)) * 2.0 - 1.0
        profile += amplitude * wave
        total += amplitude
        amplitude *= roughness
        frequency *= rng.uniform(2.0, 2.6)
    return profile / total


class WavesImageProvider(ImageProvider):
    """Layered ridges fading into atmospheric haze."""

    def __init__(self, config):
        pass

    @classmethod
    def name(cls):
        return "waves"

    def generate(self, seed: int, env: dict, theme_hints: dict, width: int = 1920, height: int = 1080) -> Image.Image:
        rng = random.Random(derive_seed(seed, "wave_params"))
        palette = env.get("palette", {})
        bg = parse_rgb(palette.get("background"), "#0e1116")
        accent = parse_rgb(palette.get("accent"), "#c8a15a")
        secondary = parse_rgb(palette.get("secondary"), "#2d333b")
        dark = is_dark(bg)

        if dark:
            sky_top = tone(bg, 0.06, 0.4)
            horizon = tone(mix(secondary, accent, 0.35), 0.40, 0.28)
            near = tone(secondary, 0.04, 0.3)
            glow_col = tone(accent, 0.66, 0.55)
        else:
            sky_top = tone(secondary, 0.78, 0.3)
            horizon = tone(mix(accent, bg, 0.5), 0.92, 0.25)
            near = tone(secondary, 0.28, 0.3)
            glow_col = tone(accent, 0.94, 0.5)

        aspect = width / height
        xs = np.linspace(0.0, aspect, width, dtype=np.float32)
        ys = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
        horizon_y = rng.uniform(0.42, 0.55)

        t = np.clip(ys / horizon_y, 0.0, 1.0) ** 1.4
        canvas = (
            np.array(sky_top, np.float32) * (1 - t)[..., None]
            + np.array(horizon, np.float32) * t[..., None]
        )
        canvas = np.broadcast_to(canvas, (height, width, 3)).copy()

        sun_x = rng.uniform(0.15, 0.85) * aspect
        sun_y = horizon_y - rng.uniform(0.02, 0.12)
        dist = (xs[None, :] - sun_x) ** 2 + ((ys - sun_y) * 1.6) ** 2
        glow = np.exp(-dist / 0.05) * 0.55 + np.exp(-dist / 0.6) * 0.25
        canvas += (np.array(glow_col, np.float32) - canvas) * glow[..., None]

        layers = rng.randint(5, 7)
        haze = np.array(horizon, np.float32)
        for index in range(layers):
            depth = index / (layers - 1)
            crest = horizon_y - 0.04 + depth ** 1.15 * 0.42
            amplitude = (0.07 + 0.12 * (1 - depth)) * rng.uniform(0.75, 1.15)
            profile = crest - amplitude * (0.5 + 0.5 * _ridge_profile(rng, xs, rng.uniform(0.36, 0.46)))
            colour = np.array(mix(horizon, near, 0.18 + 0.82 * depth ** 0.9), np.float32)
            below = (ys - profile[None, :]) * height
            alpha = np.clip(below / 1.5 + 0.5, 0.0, 1.0)
            fog = np.clip((ys - profile[None, :]) / 0.13, 0.0, 1.0) ** 0.8 * (0.7 * (1 - depth) + 0.15)
            fill = colour + (haze - colour) * fog[..., None]
            canvas += (fill - canvas) * alpha[..., None]

        return Image.fromarray(np.clip(canvas + 0.5, 0, 255).astype(np.uint8), "RGB")


register_provider('image', WavesImageProvider)
