import numpy as np
from PIL import Image
import random
import math
from src.providers.base import ImageProvider, register_provider
from src.seed import derive_seed


class VoronoiImageProvider(ImageProvider):
    def __init__(self, config):
        pass

    @classmethod
    def name(cls):
        return "voronoi"

    def generate(self, seed: int, env: dict, theme_hints: dict, width: int = 1920, height: int = 1080) -> Image.Image:
        rng = random.Random(seed)

        palette = env.get("palette", {})
        bg_hex = palette.get("background", "#0e1116")
        accent_hex = palette.get("accent", "#c8a15a")
        sec_hex = palette.get("secondary", "#2d333b")
        hl_hex = palette.get("highlight", "#ffffff")

        def hex_to_rgb(h):
            h = h.lstrip('#')
            return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))

        base_colors = [hex_to_rgb(bg_hex), hex_to_rgb(accent_hex), hex_to_rgb(sec_hex)]
        edge_color = hex_to_rgb(hl_hex)

        # Generate blended palette variants
        color_rng = random.Random(derive_seed(seed, "voronoi_colors"))
        extended_colors = list(base_colors)
        for _ in range(4):
            c1, c2 = color_rng.sample(base_colors, 2)
            t = color_rng.uniform(0.2, 0.8)
            extended_colors.append((
                int(c1[0] * t + c2[0] * (1 - t)),
                int(c1[1] * t + c2[1] * (1 - t)),
                int(c1[2] * t + c2[2] * (1 - t)),
            ))

        # Seed-derived parameters
        param_rng = random.Random(derive_seed(seed, "voronoi_params"))
        cell_count = param_rng.randint(30, 80)
        edge_width = param_rng.uniform(0.8, 2.0)
        shade_strength = param_rng.uniform(0.1, 0.35)

        # Seed points on a jittered grid to avoid clumping
        grid_dim = max(1, int(math.sqrt(cell_count)))
        cell_w = width / grid_dim
        cell_h = height / grid_dim
        points = []
        colors = []
        for r in range(grid_dim + 1):
            for c in range(grid_dim + 1):
                points.append((
                    cell_w * c + rng.uniform(cell_w * 0.1, cell_w * 0.9),
                    cell_h * r + rng.uniform(cell_h * 0.1, cell_h * 0.9),
                ))
                colors.append(rng.choice(extended_colors))

        return _render_voronoi(
            width,
            height,
            np.array(points, dtype=np.float32),
            np.array(colors, dtype=np.float32),
            np.array(edge_color, dtype=np.float32),
            shade_strength=shade_strength,
            shade_radius=cell_w * 0.5,
            edge_px=edge_width * max(1.0, min(width, height) / 1080.0),
        )


def _render_voronoi(width, height, points, colors, edge_color, *, shade_strength, shade_radius, edge_px):
    """Full-resolution Voronoi with anti-aliased borders of ``edge_px`` width."""
    out = np.empty((height, width, 3), dtype=np.uint8)
    xs = np.arange(width, dtype=np.float32) + 0.5
    rows_per_chunk = max(1, 4_000_000 // max(1, width * len(points)))
    for y0 in range(0, height, rows_per_chunk):
        y1 = min(height, y0 + rows_per_chunk)
        ys = np.arange(y0, y1, dtype=np.float32) + 0.5
        dx = xs[None, None, :] - points[:, 0, None, None]
        dy = ys[None, :, None] - points[:, 1, None, None]
        dist_sq = dx * dx + dy * dy
        nearest_two = np.argpartition(dist_sq, 1, axis=0)[:2]
        first = np.take_along_axis(dist_sq, nearest_two[:1], axis=0)[0]
        second = np.take_along_axis(dist_sq, nearest_two[1:2], axis=0)[0]
        swap = second < first
        i1 = np.where(swap, nearest_two[1], nearest_two[0])
        i2 = np.where(swap, nearest_two[0], nearest_two[1])
        d1_sq = np.minimum(first, second)
        d2_sq = np.maximum(first, second)

        # Exact distance to the bisector between the two nearest sites.
        separation = np.linalg.norm(points[i2] - points[i1], axis=-1)
        border = (d2_sq - d1_sq) / (2.0 * np.maximum(separation, 1e-3))

        shade = 1.0 - shade_strength * (1.0 - np.minimum(np.sqrt(d1_sq) / shade_radius, 1.0))
        rgb = colors[i1] * shade[..., None]
        edge_t = np.clip((edge_px - border) + 0.5, 0.0, 1.0) * 0.45
        rgb = rgb * (1.0 - edge_t[..., None]) + edge_color * edge_t[..., None]
        out[y0:y1] = np.clip(rgb + 0.5, 0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGB")


register_provider('image', VoronoiImageProvider)
