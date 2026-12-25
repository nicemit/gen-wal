"""Background source resolution and validation shared by services and agents."""
from __future__ import annotations

from src.backgrounds.models import BackgroundError, BackgroundSource
from src.backgrounds.resolver import (
    ALLOWED_IMAGE_FORMATS,
    DEFAULT_MAX_IMAGE_BYTES,
    DEFAULT_MAX_IMAGE_PIXELS,
    canonical_snapshot_fingerprint,
    file_fingerprint,
    load_background_image,
    resolve_desktop_fallback,
    resolve_desktop_snapshot,
    resolve_local_background,
    resolve_user_file,
    source_fingerprint,
    validate_image_file,
)

__all__ = [
    "ALLOWED_IMAGE_FORMATS",
    "DEFAULT_MAX_IMAGE_BYTES",
    "DEFAULT_MAX_IMAGE_PIXELS",
    "BackgroundError",
    "BackgroundSource",
    "canonical_snapshot_fingerprint",
    "file_fingerprint",
    "load_background_image",
    "resolve_desktop_fallback",
    "resolve_desktop_snapshot",
    "resolve_local_background",
    "resolve_user_file",
    "source_fingerprint",
    "validate_image_file",
]
