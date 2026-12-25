import numpy as np
from PIL import Image
import random
from src.providers.base import ImageProvider, register_provider

class AuroraImageProvider(ImageProvider):
    def __init__(self, config):
        pass
        
    @classmethod
    def name(cls):
        return "aurora"
        
    def generate(self, seed: int, env: dict, theme_hints: dict, width: int = 1920, height: int = 1080) -> Image.Image:
        rng = random.Random(seed)
        
        palette = env.get("palette", {})
        bg_hex = palette.get("background", "#0d1117")
        accent_hex = palette.get("accent", "#58a6ff")
        sec_hex = palette.get("secondary", "#21262d")
        
        def hex_to_rgb(h):
            h = h.lstrip('#')
            return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))
            
        bg_col = hex_to_rgb(bg_hex)
        accent_col = hex_to_rgb(accent_hex)
        sec_col = hex_to_rgb(sec_hex)
        
        # Blend an intermediate color
        third_col = (
            int((bg_col[0] + accent_col[0]) / 2),
            int((bg_col[1] + accent_col[1]) / 2),
            int((bg_col[2] + accent_col[2]) / 2)
        )
        
        colors = [accent_col, sec_col, third_col]

        # Soft colour fields in normalised coordinates, so the composition is
        # the same at every resolution. Fields are evaluated on a coarse grid
        # and upscaled; they contain no detail finer than the grid.
        num_blobs = rng.randint(3, 6)
        aspect = width / height
        blobs = []
        for _ in range(num_blobs):
            blobs.append((
                rng.uniform(-0.15, 1.15) * aspect,
                rng.uniform(-0.15, 1.15),
                rng.uniform(0.25, 0.5),
                rng.choice(colors),
            ))

        grid_h = max(2, min(height, 270))
        grid_w = max(2, round(grid_h * aspect))
        ys = np.linspace(0.0, 1.0, grid_h, dtype=np.float32)[:, None]
        xs = np.linspace(0.0, aspect, grid_w, dtype=np.float32)[None, :]
        base_weight = 0.04
        total = np.full((grid_h, grid_w), base_weight, dtype=np.float32)
        rgb = np.array(bg_col, dtype=np.float32) * total[..., None]
        for bx, by, radius, col in blobs:
            # Squared falloff keeps each field's own hue instead of averaging
            # everything into one mid-tone.
            weight = np.exp(-((xs - bx) ** 2 + (ys - by) ** 2) / (radius * radius))
            total += weight
            rgb += weight[..., None] * np.array(col, dtype=np.float32)
        rgb /= total[..., None]

        img = Image.fromarray(np.clip(rgb + 0.5, 0, 255).astype(np.uint8), "RGB")
        return img.resize((width, height), Image.Resampling.BICUBIC)

register_provider('image', AuroraImageProvider)
