"""Resolve and validate background image sources without mutating them."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlparse

from PIL import Image, UnidentifiedImageError

from src.backgrounds.models import BackgroundError, BackgroundSource

ALLOWED_IMAGE_FORMATS = ("JPEG", "PNG", "WEBP")
DEFAULT_MAX_IMAGE_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_IMAGE_PIXELS = 50_000_000


@dataclass(frozen=True)
class ValidatedImage:
    path: str
    width: int
    height: int
    format: str
    size_bytes: int


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def canonical_snapshot_fingerprint(snapshot: Any) -> str:
    """Stable hash of a JSON-serializable desktop wallpaper snapshot."""
    payload = json.dumps(_json_safe(snapshot), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def file_fingerprint(path: str) -> str:
    """SHA-256 of a local file, or an empty string when it cannot be read."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def source_fingerprint(snapshot: Any = None, path: str | None = None) -> str:
    """Fingerprint a wallpaper snapshot together with its resolved local file.

    Hashing both the configuration and the file contents detects parameter
    changes as well as an external application replacing a file in place.
    """
    digest = hashlib.sha256()
    if snapshot is not None:
        digest.update(canonical_snapshot_fingerprint(snapshot).encode("ascii"))
    if path:
        digest.update(b"|file|")
        digest.update(os.path.abspath(path).encode("utf-8", "surrogateescape"))
        digest.update(b"|")
        file_digest = file_fingerprint(path)
        digest.update(file_digest.encode("ascii"))
    return digest.hexdigest()


def _local_path_from_value(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme == "file":
        return os.path.abspath(unquote(parsed.path))
    if parsed.scheme:
        return None
    if value.startswith("/"):
        return os.path.abspath(unquote(value))
    return None


def validate_image_file(
    path: str,
    *,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> ValidatedImage:
    """Validate a local image path without modifying it."""
    expanded = os.path.abspath(os.path.expanduser(str(path)))
    if not os.path.exists(expanded):
        raise BackgroundError("missing_file", f"Background image does not exist: {expanded}")
    if not os.path.isfile(expanded):
        raise BackgroundError("invalid_file", f"Background path is not a regular file: {expanded}")
    try:
        size = os.path.getsize(expanded)
    except OSError as exc:
        raise BackgroundError("unreadable_file", f"Could not read background image: {exc}") from exc
    if size <= 0:
        raise BackgroundError("invalid_image", "Background image is empty")
    if size > max_bytes:
        raise BackgroundError(
            "image_too_large",
            f"Background image is {size} bytes; maximum allowed is {max_bytes} bytes",
        )
    try:
        with Image.open(expanded) as image:
            fmt = str(image.format or "").upper()
            width, height = image.size
            if fmt not in ALLOWED_IMAGE_FORMATS:
                raise BackgroundError(
                    "unsupported_format",
                    f"Unsupported background image format '{fmt or 'unknown'}'; "
                    f"supported formats: {', '.join(ALLOWED_IMAGE_FORMATS)}",
                )
            if width <= 0 or height <= 0:
                raise BackgroundError("invalid_image", "Background image has invalid dimensions")
            if width * height > max_pixels:
                raise BackgroundError(
                    "image_too_large",
                    f"Background image is {width}x{height}; maximum allowed is {max_pixels} pixels",
                )
            image.verify()
    except BackgroundError:
        raise
    except (OSError, UnidentifiedImageError, ValueError, Image.DecompressionBombError) as exc:
        raise BackgroundError("invalid_image", f"Could not decode background image: {exc}") from exc
    return ValidatedImage(
        path=expanded,
        width=int(width),
        height=int(height),
        format=fmt,
        size_bytes=int(size),
    )


def resolve_local_background(
    path: str,
    *,
    kind: str = "current_desktop",
    provider: str = "",
    snapshot: Any = None,
    display_id: str = "",
    plugin: str | None = None,
    parameters: dict[str, Any] | None = None,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> BackgroundSource:
    """Resolve a local image path into a structured background source.

    Missing/invalid files return an unsupported descriptor rather than
    raising so callers can report clear, structured errors.
    """
    expanded = os.path.abspath(os.path.expanduser(str(path)))
    snapshot_dict = dict(snapshot) if isinstance(snapshot, dict) else {}
    params = dict(parameters or {})
    try:
        validated = validate_image_file(
            expanded, max_bytes=max_bytes, max_pixels=max_pixels
        )
    except BackgroundError as exc:
        return BackgroundSource(
            kind=kind,
            provider=provider,
            path=None,
            display_id=display_id,
            plugin=plugin,
            parameters=params,
            snapshot=snapshot_dict,
            fingerprint=source_fingerprint(snapshot if snapshot is not None else None, None),
            supported=False,
            error=exc.code,
            message=exc.message,
        )
    return BackgroundSource(
        kind=kind,
        provider=provider,
        path=validated.path,
        display_id=display_id,
        plugin=plugin,
        parameters=params,
        snapshot=snapshot_dict,
        fingerprint=source_fingerprint(
            snapshot if snapshot is not None else None, validated.path
        ),
        width=validated.width,
        height=validated.height,
        format=validated.format,
        supported=True,
    )


def resolve_user_file(
    path: str,
    *,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> BackgroundSource:
    """Validate and describe an explicitly user-supplied image file."""
    return resolve_local_background(
        path,
        kind="user_file",
        provider="file",
        max_bytes=max_bytes,
        max_pixels=max_pixels,
    )


def resolve_desktop_fallback(
    backend,
    snapshot: dict[str, Any],
    display=None,
    *,
    provider: str | None = None,
) -> BackgroundSource:
    """Resolve a snapshot using only ``path_from_snapshot``."""
    path = backend.path_from_snapshot(snapshot)
    display_id = getattr(display, "id", "") if display is not None else ""
    plugin = snapshot.get("plugin") if isinstance(snapshot, dict) else None
    provider_name = provider or getattr(backend, "id", "")
    if path:
        return resolve_local_background(
            path,
            kind="current_desktop",
            provider=provider_name,
            snapshot=snapshot,
            display_id=display_id,
            plugin=plugin,
            parameters={},
        )
    return BackgroundSource(
        kind="current_desktop",
        provider=provider_name,
        display_id=display_id,
        plugin=plugin,
        snapshot=dict(snapshot) if isinstance(snapshot, dict) else {},
        fingerprint=canonical_snapshot_fingerprint(snapshot),
        supported=False,
        error="unsupported_source",
        message="The current desktop wallpaper does not expose a local image file.",
    )


def resolve_desktop_snapshot(
    backend,
    snapshot: dict[str, Any],
    display=None,
    *,
    provider: str | None = None,
) -> BackgroundSource:
    """Resolve a desktop snapshot through the backend boundary.

    Capability declarations are enforced before calling backend-specific
    resolution so a backend that cannot resolve local background files never
    silently falls back to treating the snapshot as a plain image.
    """
    from src.desktop.base import CAP_RESOLVE_LOCAL_BACKGROUND

    supports = getattr(backend, "supports", None)
    if callable(supports) and not supports(CAP_RESOLVE_LOCAL_BACKGROUND):
        display_id = getattr(display, "id", "") if display is not None else ""
        snapshot_dict = dict(snapshot) if isinstance(snapshot, dict) else {}
        return BackgroundSource(
            kind="current_desktop",
            provider=provider or getattr(backend, "id", ""),
            display_id=display_id,
            plugin=snapshot_dict.get("plugin"),
            snapshot=snapshot_dict,
            fingerprint=canonical_snapshot_fingerprint(snapshot),
            supported=False,
            error="unsupported_capability",
            message=(
                f"{getattr(backend, 'label', getattr(backend, 'id', 'Desktop'))} "
                f"backend does not support capability "
                f"'{CAP_RESOLVE_LOCAL_BACKGROUND}'."
            ),
        )
    resolver = getattr(backend, "resolve_background", None)
    if callable(resolver):
        return resolver(snapshot, display)
    return resolve_desktop_fallback(
        backend, snapshot, display, provider=provider
    )


def load_background_image(
    source: BackgroundSource | str,
    *,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> Image.Image:
    """Load a resolved background source as an RGB Pillow image."""
    if isinstance(source, BackgroundSource):
        if not source.supported or not source.path:
            raise BackgroundError(
                source.error or "unsupported_source",
                source.message or "Background source is not a supported local image.",
            )
        path = source.path
    else:
        path = str(source)
    validated = validate_image_file(path, max_bytes=max_bytes, max_pixels=max_pixels)
    try:
        with Image.open(validated.path) as image:
            image.load()
            return image.convert("RGB")
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise BackgroundError("invalid_image", f"Could not load background image: {exc}") from exc


__all__ = [
    "ALLOWED_IMAGE_FORMATS",
    "DEFAULT_MAX_IMAGE_BYTES",
    "DEFAULT_MAX_IMAGE_PIXELS",
    "ValidatedImage",
    "canonical_snapshot_fingerprint",
    "file_fingerprint",
    "load_background_image",
    "resolve_desktop_snapshot",
    "resolve_local_background",
    "resolve_user_file",
    "source_fingerprint",
    "validate_image_file",
]
