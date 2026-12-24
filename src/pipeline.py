"""Compatibility wrapper around WallpaperService generation/apply."""
from __future__ import annotations

from src.config import load_config, HISTORY_DIR
from src.wallpaper import set_wallpaper
from src.services.wallpaper_service import WallpaperService


def run_pipeline(preview=False, overrides=None):
    """Executes the deterministic wallpaper generation pipeline.

    Generation and preview never modify the desktop wallpaper. Non-preview
    runs apply through the compatibility ``set_wallpaper`` hook, which now
    records the previous wallpaper for safe restore.
    """
    service = WallpaperService(history_dir=HISTORY_DIR)
    result = service.generate(preview=preview, overrides=overrides, log=True)
    if not preview:
        set_wallpaper(result.path)
    else:
        print("👀 Preview mode. OS wallpaper not changed.")
    return result
