"""Backwards-compatible wallpaper setter routed through the service layer."""
from __future__ import annotations

import os
import subprocess  # kept for backwards compatibility with callers/tests patching it


def set_wallpaper(image_path: str):
    """Apply *image_path* and record the previous wallpaper for safe restore."""
    from src.services.wallpaper_service import WallpaperService

    service = WallpaperService()
    wallpaper_id = service.catalog_wallpaper_id_for_image(image_path)
    if wallpaper_id:
        result = service.apply_wallpaper(wallpaper_id)
    else:
        result = service.apply_file(image_path)
    if result.applied:
        print(f"✅ OS Wallpaper updated: file://{os.path.abspath(result.path)}")
    elif result.error == "unsupported_desktop":
        print(f"⚠️ {result.message}")
    else:
        print(f"❌ Error setting OS wallpaper: {result.message}")
    return result
