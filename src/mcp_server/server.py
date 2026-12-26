"""Gen-Wal MCP server (official Python MCP SDK v2, stdio transport).

Handlers here stay intentionally thin: they validate transport-level input
limits, delegate to :class:`WallpaperService`/:class:`ContentService`, and shape
structured JSON results. All desktop mutation, catalog persistence, validation
and privacy boundaries live in the application services.
"""
from __future__ import annotations

import contextlib
import functools
import json
import os
import sys
from typing import Annotated, Any, Callable, Mapping

from pydantic import Field

from mcp.server.mcpserver import Image, MCPServer

from src.backgrounds import BackgroundError
from src.composition.preferences import CompositionPreferences
from src.content.models import ContentError, ContentQuery, filter_document
from src.content.service import ContentService
from src.desktop import BackendCapabilityError, BackendError
from src.services.creation import ContentPlanError, normalize_resolution
from src.services.state import StateError
from src.services.wallpaper_catalog import CatalogError, is_valid_wallpaper_id
from src.services.wallpaper_service import WallpaperService

SERVER_NAME = "genwal"
SERVER_VERSION = "0.4.0"

# Input limits for the MCP boundary (the services enforce their own limits too).
MAX_TITLE_LENGTH = 300
MAX_TEXT_LENGTH = 2000
MAX_ITEM_ID_LENGTH = 80
MAX_TYPE_LENGTH = 40
MAX_ITEMS = 100
MAX_TYPES = 20
MAX_DISPLAY_LENGTH = 128
MAX_ID_LENGTH = 128
MAX_PAYLOAD_BYTES = 128 * 1024
MAX_PREFERENCES_BYTES = 64 * 1024

PREFERENCE_OVERRIDES_DESCRIPTION = (
    "Optional composition overrides for this request only (saved preferences "
    "are not changed): preset, show_title, include_done, max_items, "
    "typography {heading_size, item_size, secondary_size, family, weight, "
    "line_height, letter_spacing, alignment}, position {horizontal, vertical, "
    "offset_x, offset_y}, spacing {margin_x, margin_y, item, section}, "
    "max_width, columns, safe_area, contrast, design_version. Nested objects "
    "are merged with the saved preferences. See get_wallpaper_preferences "
    "with include_options=true for valid values."
)
BACKGROUND_PATTERNS = (
    "mesh, gradient, noise, flow, voronoi, aurora, waves, ribbons, reaction"
)
BACKGROUND_DESCRIPTION = (
    "Background request. AI image from a short visual description: "
    "{kind:'generated',prompt:'misty Japanese cedar forest at dawn',"
    "style?:'landscape|architecture|abstract|scifi|minimal',"
    "backend?:'openrouter|pollinations|openai|openai_compatible|ollama',model?:<id>}. "
    "Use this whenever the user asks for an image from a description; the prompt "
    "is expanded, composed and recorded in background.generation.description "
    "(the exact sent text is in background.generation.prompt). "
    "Gen-Wal expands the description, reserves negative space where the text "
    "goes and asks for no text in the image. Describe only the scene, never "
    "the user's goals or reminders. The result's background.generation records "
    "backend, model and prompt; an explicit prompt fails instead of silently "
    "falling back. Other kinds: {kind:'generated'} (configured image provider), "
    "{kind:'image_provider',image_provider:<name>} for a procedural pattern ("
    + BACKGROUND_PATTERNS
    + "), {kind:'user_file',path:'/abs/image.png'} for any local JPEG/PNG/WEBP "
    "(including an image you generated yourself), or {kind:'current_desktop'}. "
    "Unrecognised keys are rejected rather than ignored."
)
LENGTH_DESCRIPTION = (
    "number = reference px on a 1080p canvas (adapted to the display), "
    "'<n>px' = exact pixels, '<n>%' = percent of the canvas"
)
MAX_CONTENT_LIMIT = 1000

_ITEM_DICT_FIELDS = {"id", "type", "text", "content", "done"}


class McpInputError(ValueError):
    """A structured input validation error for the MCP boundary."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _error_payload(code: str, message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "error": str(code or "error"),
        "message": str(message or ""),
    }
    payload.update(extra)
    return payload


def _clean_text(
    value: Any,
    field_name: str,
    *,
    max_length: int,
    required: bool = False,
) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise McpInputError(
            "invalid_input", f"{field_name} must be a string"
        )
    if "\x00" in value:
        raise McpInputError(
            "invalid_input", f"{field_name} must not contain null bytes"
        )
    if len(value) > max_length:
        raise McpInputError(
            "payload_too_large",
            f"{field_name} exceeds the maximum length of {max_length} characters",
        )
    if required and not value.strip():
        raise McpInputError(
            "invalid_input", f"{field_name} must not be empty"
        )
    return value


def _check_mapping(value: Any, field_name: str) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise McpInputError(
            "invalid_input", f"{field_name} must be an object"
        )
    return dict(value)


def _check_payload_size(
    value: Any, field_name: str, *, max_bytes: int = MAX_PAYLOAD_BYTES
) -> None:
    try:
        encoded = json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        raise McpInputError(
            "invalid_input", f"{field_name} is not JSON-serializable: {exc}"
        ) from exc
    if len(encoded) > max_bytes:
        raise McpInputError(
            "payload_too_large",
            f"{field_name} exceeds the maximum size of {max_bytes} bytes",
        )


def _check_limit(limit: int | None) -> int | None:
    if limit is None:
        return None
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise McpInputError("invalid_input", "limit must be an integer")
    if limit < 0 or limit > MAX_CONTENT_LIMIT:
        raise McpInputError(
            "invalid_input",
            f"limit must be between 0 and {MAX_CONTENT_LIMIT}",
        )
    return limit


def _check_wallpaper_id(wallpaper_id: Any) -> str:
    if not isinstance(wallpaper_id, str) or not wallpaper_id.strip():
        raise McpInputError(
            "invalid_wallpaper_id", "wallpaper_id is required"
        )
    if len(wallpaper_id) > MAX_ID_LENGTH or "\x00" in wallpaper_id:
        raise McpInputError(
            "invalid_wallpaper_id", f"Invalid wallpaper ID: {wallpaper_id!r}"
        )
    if not is_valid_wallpaper_id(wallpaper_id):
        raise McpInputError(
            "invalid_wallpaper_id", f"Invalid wallpaper ID: {wallpaper_id!r}"
        )
    return wallpaper_id


def _check_display(display: str | None) -> str | None:
    if display is None:
        return None
    cleaned = _clean_text(
        display, "display", max_length=MAX_DISPLAY_LENGTH
    ).strip()
    return cleaned or None


def _validate_items(items: Any) -> list[Any]:
    if items is None:
        return []
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, (list, tuple)):
        raise McpInputError("invalid_input", "items must be a list")
    if len(items) > MAX_ITEMS:
        raise McpInputError(
            "payload_too_large",
            f"items may contain at most {MAX_ITEMS} entries",
        )
    normalized: list[Any] = []
    for index, raw in enumerate(items):
        label = f"items[{index}]"
        if isinstance(raw, str):
            text = _clean_text(
                raw, label, max_length=MAX_TEXT_LENGTH, required=True
            )
            normalized.append(text.strip())
        elif isinstance(raw, Mapping):
            item = dict(raw)
            unknown = sorted(set(item) - _ITEM_DICT_FIELDS)
            if unknown:
                raise McpInputError(
                    "invalid_input",
                    f"{label} has unknown field(s): {', '.join(unknown)}",
                )
            if "text" not in item and "content" in item:
                item["text"] = item["content"]
                item.pop("content", None)
            if "text" not in item:
                raise McpInputError(
                    "invalid_input", f"{label} requires text"
                )
            item["text"] = _clean_text(
                item.get("text"),
                f"{label}.text",
                max_length=MAX_TEXT_LENGTH,
                required=True,
            ).strip()
            if "id" in item and item["id"] is not None:
                item["id"] = _clean_text(
                    item["id"],
                    f"{label}.id",
                    max_length=MAX_ITEM_ID_LENGTH,
                ).strip()
                if not item["id"]:
                    item.pop("id", None)
            if "type" in item and item["type"] is not None:
                item["type"] = _clean_text(
                    item["type"],
                    f"{label}.type",
                    max_length=MAX_TYPE_LENGTH,
                    required=True,
                ).strip()
            normalized.append(item)
        else:
            raise McpInputError(
                "invalid_input",
                f"{label} must be text or an object",
            )
    return normalized


def _validate_types(types: Any) -> list[str] | None:
    if types is None:
        return None
    if isinstance(types, str):
        types = [types]
    if not isinstance(types, (list, tuple)):
        raise McpInputError("invalid_input", "types must be a list or string")
    if len(types) > MAX_TYPES:
        raise McpInputError(
            "payload_too_large",
            f"types may contain at most {MAX_TYPES} entries",
        )
    normalized: list[str] = []
    for index, value in enumerate(types):
        cleaned = _clean_text(
            value,
            f"types[{index}]",
            max_length=MAX_TYPE_LENGTH,
            required=True,
        ).strip()
        normalized.append(cleaned)
    return normalized


def _request_resolution(
    resolution: Any, width: int | None, height: int | None
) -> dict[str, int] | None:
    if resolution is not None and not isinstance(resolution, (str, Mapping, list, tuple)):
        raise McpInputError(
            "invalid_input",
            "resolution must be an object, 'WxH' string or [width, height]",
        )
    if resolution is not None and (width is not None or height is not None):
        raise McpInputError(
            "invalid_input",
            "Provide either resolution or width/height, not both",
        )
    if width is not None or height is not None:
        if width is None or height is None:
            raise McpInputError(
                "invalid_input", "Both width and height are required"
            )
        if isinstance(width, bool) or isinstance(height, bool):
            raise McpInputError(
                "invalid_input", "width and height must be integers"
            )
        resolution = {"width": width, "height": height}
    if resolution is None:
        return None
    try:
        parsed = normalize_resolution(resolution)
    except ContentError as exc:
        raise McpInputError("invalid_resolution", str(exc)) from exc
    assert parsed is not None
    return {"width": int(parsed[0]), "height": int(parsed[1])}


def _prepare_content_request(
    *,
    title: Any = "",
    items: Any = None,
    types: Any = None,
    content_mode: str | None = None,
) -> tuple[str, dict[str, Any] | None]:
    title_text = _clean_text(title, "title", max_length=MAX_TITLE_LENGTH)
    validated_items = _validate_items(items) if items is not None else None
    validated_types = _validate_types(types)
    has_transient_fields = bool(
        title_text.strip()
        or validated_items is not None
        or validated_types is not None
    )
    if content_mode is None:
        mode = "transient" if has_transient_fields else "saved"
    else:
        mode = _clean_text(
            content_mode, "content_mode", max_length=20, required=True
        ).strip().lower()
        if mode not in ("saved", "transient"):
            raise McpInputError(
                "invalid_input", "content_mode must be 'saved' or 'transient'"
            )
    if mode == "saved":
        if has_transient_fields:
            raise McpInputError(
                "invalid_input",
                "Transient fields title/items/types cannot be combined with "
                "content_mode='saved'",
            )
        return mode, None
    if validated_items is None:
        raise McpInputError(
            "invalid_input", "Transient content requires a non-empty items list"
        )
    payload: dict[str, Any] = {
        "title": title_text,
        "items": validated_items,
    }
    if validated_types is not None:
        payload["types"] = validated_types
    _check_payload_size(payload, "content", max_bytes=MAX_PAYLOAD_BYTES)
    return mode, payload


def _check_preferences(preferences: Any) -> dict[str, Any] | None:
    checked = _check_mapping(preferences, "preferences")
    if checked is not None:
        _check_payload_size(
            checked, "preferences", max_bytes=MAX_PREFERENCES_BYTES
        )
    return checked


def _check_background(background: Any) -> dict[str, Any] | None:
    checked = _check_mapping(background, "background")
    if checked is not None:
        _check_payload_size(
            checked, "background", max_bytes=MAX_PREFERENCES_BYTES
        )
        path = checked.get("path") or checked.get("file")
        if path is not None:
            _clean_text(path, "background.path", max_length=4096, required=True)
    return checked


def _image_uri(wallpaper_id: str) -> str:
    return f"genwal://wallpapers/{wallpaper_id}/image"


def _metadata_uri(wallpaper_id: str) -> str:
    return f"genwal://wallpapers/{wallpaper_id}/metadata"


def _payload_from_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    wallpaper_id = str(entry.get("id", ""))
    width = int(entry.get("width", 0) or 0)
    height = int(entry.get("height", 0) or 0)
    image_path = str(entry.get("image_path", ""))
    return {
        "ok": True,
        "wallpaper_id": wallpaper_id,
        "id": wallpaper_id,
        "path": image_path,
        "image_path": image_path,
        "image_uri": _image_uri(wallpaper_id) if wallpaper_id else "",
        "metadata_uri": _metadata_uri(wallpaper_id) if wallpaper_id else "",
        "metadata_path": str(entry.get("metadata_path", "")),
        "resolution": {"width": width, "height": height},
        "width": width,
        "height": height,
        "preset": str(entry.get("preset", "minimal")),
        "content_mode": str(entry.get("content_mode", "")),
        "content_providers": list(entry.get("content_providers") or []),
        "content_summary": dict(entry.get("content_summary") or {}),
        "background": dict(entry.get("background") or {}),
        "generation_status": str(entry.get("generation_status", "completed")),
        "application_status": str(entry.get("application_status", "not_applied")),
        "preview": bool(entry.get("preview", False)),
        "created_at": str(entry.get("created_at", "")),
        "metadata": dict(entry),
    }


def _payload_from_result(service: WallpaperService, result) -> dict[str, Any]:
    entry: dict[str, Any] = {}
    if result.wallpaper_id:
        try:
            entry = service.get_wallpaper(result.wallpaper_id)
        except CatalogError:
            entry = {}
    if entry:
        payload = _payload_from_entry(entry)
        payload["preview"] = bool(result.preview)
        payload["quote"] = str(result.quote)
        return payload
    width = int(result.width or 0)
    height = int(result.height or 0)
    wallpaper_id = str(result.wallpaper_id or "")
    return {
        "ok": True,
        "wallpaper_id": wallpaper_id,
        "id": wallpaper_id,
        "path": str(result.path),
        "image_path": str(result.path),
        "image_uri": _image_uri(wallpaper_id) if wallpaper_id else "",
        "metadata_uri": _metadata_uri(wallpaper_id) if wallpaper_id else "",
        "metadata_path": "",
        "resolution": {"width": width, "height": height},
        "width": width,
        "height": height,
        "preset": str(result.preset),
        "content_mode": str(result.content_mode),
        "content_providers": list(result.content_providers or []),
        "content_summary": dict(result.content_summary or {}),
        "background": dict(result.background or {}),
        "generation_status": str(result.generation_status),
        "application_status": str(result.application_status),
        "preview": bool(result.preview),
        "created_at": str(result.created_at),
        "quote": str(result.quote),
        "metadata": {},
    }


def create_server(
    *,
    wallpaper_service: WallpaperService | None = None,
    content_service_factory: Callable[[], ContentService] | None = None,
) -> MCPServer:
    """Build the Gen-Wal MCP server with all tools and resources registered."""
    service = wallpaper_service or WallpaperService()

    def content_service() -> ContentService:
        if content_service_factory is not None:
            return content_service_factory()
        return ContentService(config=service._load_config())

    server = MCPServer(
        name=SERVER_NAME,
        version=SERVER_VERSION,
        instructions=(
            "Local wallpaper generation, composition, background-only refresh "
            "and desktop management. Generation/preview/composition/refresh never "
            "apply; use set_wallpaper with "
            "a wallpaper_id to apply and unset_wallpaper to restore the original "
            "desktop configuration. All operations run locally over stdio. "
            "Text-to-image: create_wallpaper (or preview_wallpaper) with "
            "background {kind:'generated', prompt:'<short scene description>'} "
            "generates a new AI image from that prompt, records it in "
            "background.generation.description, and composes your items over it; "
            "then set_wallpaper with the returned wallpaper_id. Add "
            "background.style, backend or model to steer it. A prompt that "
            "cannot be generated returns an error instead of falling back."
        ),
    )

    def guarded(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                with contextlib.redirect_stdout(sys.stderr):
                    return fn(*args, **kwargs)
            except McpInputError as exc:
                return _error_payload(exc.code, exc.message)
            except CatalogError as exc:
                return _error_payload(exc.code, exc.message)
            except ContentPlanError as exc:
                return _error_payload(exc.code, exc.message)
            except BackgroundError as exc:
                extra = {"details": exc.details} if getattr(exc, "details", None) else {}
                return _error_payload(exc.code, exc.message, **extra)
            except ContentError as exc:
                message = str(exc)
                code = (
                    "content_not_found"
                    if "not found" in message.lower()
                    else "invalid_content"
                )
                return _error_payload(code, message)
            except BackendCapabilityError as exc:
                return _error_payload(
                    exc.code,
                    str(exc),
                    capability=exc.capability,
                    backend=exc.backend,
                )
            except BackendError as exc:
                return _error_payload("backend_error", str(exc))
            except StateError as exc:
                return _error_payload("state_error", str(exc))
            except OSError as exc:
                return _error_payload("io_error", str(exc))
            except Exception as exc:  # pragma: no cover - last-resort guard
                print(
                    f"genwal mcp: unexpected error in {getattr(fn, '__name__', 'handler')}: "
                    f"{type(exc).__name__}: {exc}",
                    file=sys.stderr,
                )
                return _error_payload(
                    "internal_error",
                    f"Unexpected server error: {type(exc).__name__}",
                )

        return wrapper

    # ------------------------------------------------------------ wallpapers
    @server.tool(structured_output=True)
    @guarded
    def get_wallpaper(
        wallpaper_id: Annotated[
            str,
            Field(
                description=(
                    "Catalog wallpaper ID (wp_<16 hex>). Omit to inspect the "
                    "currently active wallpaper and Gen-Wal status."
                )
            ),
        ] = "",
        display: Annotated[
            str | None,
            Field(description="Optional display id, name or index selector"),
        ] = None,
    ) -> dict:
        """Get a cataloged wallpaper by ID, or the current wallpaper status."""
        display = _check_display(display)
        if wallpaper_id:
            checked_id = _check_wallpaper_id(wallpaper_id)
            entry = service.get_wallpaper(checked_id)
            return _payload_from_entry(entry)

        status = service.get_status(display=display)
        current = service.get_current_background(display=display)
        tracked_id = str(current.get("tracked_wallpaper_id") or "")
        width = height = 0
        display_info = status.display or current.get("display") or {}
        if isinstance(display_info, Mapping):
            width = int(display_info.get("width", 0) or 0)
            height = int(display_info.get("height", 0) or 0)
        payload: dict[str, Any] = {
            "ok": True,
            "wallpaper_id": tracked_id,
            "id": tracked_id,
            "path": status.active_path or "",
            "image_path": status.active_path or "",
            "image_uri": _image_uri(tracked_id) if tracked_id else "",
            "metadata_uri": _metadata_uri(tracked_id) if tracked_id else "",
            "metadata_path": "",
            "resolution": {"width": width, "height": height},
            "width": width,
            "height": height,
            "preset": "",
            "content_mode": "",
            "content_providers": [],
            "content_summary": {},
            "background": dict(current.get("source") or {}),
            "generation_status": "applied" if status.applied_by_genwal else "external",
            "application_status": (
                "applied" if status.applied_by_genwal else "not_applied_by_genwal"
            ),
            "preview": False,
            "created_at": "",
            "supported": bool(status.supported or current.get("supported")),
            "backend": status.backend,
            "backend_label": status.backend_label,
            "capabilities": dict(status.capabilities),
            "genwal_owned": bool(current.get("genwal_owned")),
            "status": status.to_dict(),
            "current_background": current,
            "metadata": {},
        }
        if tracked_id and is_valid_wallpaper_id(tracked_id):
            try:
                entry = service.get_wallpaper(tracked_id)
            except CatalogError:
                entry = None
            if entry:
                entry_payload = _payload_from_entry(entry)
                for key in (
                    "preset",
                    "content_mode",
                    "content_providers",
                    "content_summary",
                    "background",
                    "created_at",
                    "metadata_path",
                    "metadata",
                ):
                    payload[key] = entry_payload[key]
                payload["generation_status"] = entry_payload["generation_status"]
                payload["application_status"] = (
                    "applied"
                    if status.applied_by_genwal
                    else entry_payload["application_status"]
                )
        if not current.get("supported"):
            payload["ok"] = False
            payload["error"] = current.get("error") or "unsupported_source"
            if current.get("capability"):
                payload["capability"] = current["capability"]
        return payload

    @server.tool(structured_output=True)
    @guarded
    def create_wallpaper(
        title: Annotated[
            str,
            Field(
                description=(
                    "Title for transient content. Providing title/items/types "
                    "uses transient content without modifying saved content."
                )
            ),
        ] = "",
        items: Annotated[
            list[str | dict[str, Any]] | None,
            Field(
                description=(
                    "Transient content items (strings or {text,type,id,done} "
                    "objects). Max 100 items, 2000 characters each."
                )
            ),
        ] = None,
        types: Annotated[
            list[str] | None,
            Field(description="Optional content types for transient items"),
        ] = None,
        content_mode: Annotated[
            str | None,
            Field(description="'saved' (configured/local content) or 'transient'"),
        ] = None,
        preset: Annotated[
            str | None,
            Field(description="Composition preset name (see list_presets)"),
        ] = None,
        preferences: Annotated[
            dict[str, Any] | None,
            Field(description=PREFERENCE_OVERRIDES_DESCRIPTION),
        ] = None,
        background: Annotated[
            dict[str, Any] | None,
            Field(description=BACKGROUND_DESCRIPTION),
        ] = None,
        width: Annotated[
            int | None, Field(description="Explicit canvas width in pixels")
        ] = None,
        height: Annotated[
            int | None, Field(description="Explicit canvas height in pixels")
        ] = None,
        resolution: Annotated[
            dict[str, int] | str | None,
            Field(description="Resolution as {width,height} or 'WxH'"),
        ] = None,
        display: Annotated[
            str | None,
            Field(description="Optional display selector; uses its native resolution"),
        ] = None,
    ) -> dict:
        """Create and catalog a wallpaper without applying it to the desktop."""
        mode, transient = _prepare_content_request(
            title=title, items=items, types=types, content_mode=content_mode
        )
        checked_preset = (
            _clean_text(
                preset, "preset", max_length=40, required=True
            ).strip()
            if preset is not None
            else None
        )
        checked_preferences = _check_preferences(preferences)
        checked_background = _check_background(background)
        checked_resolution = _request_resolution(resolution, width, height)
        display = _check_display(display)
        result = service.create_wallpaper(
            transient_content=transient,
            content_mode=mode,
            preset=checked_preset,
            preferences=checked_preferences,
            background=checked_background,
            resolution=checked_resolution,
            display=display,
            log=False,
        )
        return _payload_from_result(service, result)

    @server.tool()
    @guarded
    def preview_wallpaper(
        wallpaper_id: Annotated[
            str,
            Field(
                description=(
                    "Existing wallpaper ID to preview. If provided, creation "
                    "parameters must be omitted."
                )
            ),
        ] = "",
        title: Annotated[
            str, Field(description="Title for transient preview content")
        ] = "",
        items: Annotated[
            list[str | dict[str, Any]] | None,
            Field(description="Transient preview items (max 100 items)"),
        ] = None,
        types: Annotated[
            list[str] | None,
            Field(description="Optional content types for transient items"),
        ] = None,
        content_mode: Annotated[
            str | None,
            Field(description="'saved' or 'transient'"),
        ] = None,
        preset: Annotated[
            str | None, Field(description="Composition preset name")
        ] = None,
        preferences: Annotated[
            dict[str, Any] | None,
            Field(description=PREFERENCE_OVERRIDES_DESCRIPTION),
        ] = None,
        background: Annotated[
            dict[str, Any] | None,
            Field(description=BACKGROUND_DESCRIPTION),
        ] = None,
        width: Annotated[
            int | None, Field(description="Explicit canvas width")
        ] = None,
        height: Annotated[
            int | None, Field(description="Explicit canvas height")
        ] = None,
        resolution: Annotated[
            dict[str, int] | str | None,
            Field(description="Resolution as {width,height} or 'WxH'"),
        ] = None,
        display: Annotated[
            str | None, Field(description="Optional display selector")
        ] = None,
    ) -> list:
        """Preview an existing wallpaper ID or render a new preview with image.

        Never applies the wallpaper. Returns structured JSON plus an MCP image
        content block containing the preview JPEG.
        """
        display = _check_display(display)
        if wallpaper_id:
            has_creation = bool(
                title.strip()
                or items is not None
                or types is not None
                or content_mode is not None
                or preset is not None
                or preferences is not None
                or background is not None
                or width is not None
                or height is not None
                or resolution is not None
                or display is not None
            )
            if has_creation:
                raise McpInputError(
                    "invalid_input",
                    "preview_wallpaper with wallpaper_id cannot be combined "
                    "with creation parameters",
                )
            checked_id = _check_wallpaper_id(wallpaper_id)
            result = service.preview_wallpaper(
                wallpaper_id=checked_id, log=False
            )
        else:
            mode, transient = _prepare_content_request(
                title=title, items=items, types=types, content_mode=content_mode
            )
            checked_preset = (
                _clean_text(
                    preset, "preset", max_length=40, required=True
                ).strip()
                if preset is not None
                else None
            )
            checked_preferences = _check_preferences(preferences)
            checked_background = _check_background(background)
            checked_resolution = _request_resolution(
                resolution, width, height
            )
            result = service.preview_wallpaper(
                transient_content=transient,
                content_mode=mode,
                preset=checked_preset,
                preferences=checked_preferences,
                background=checked_background,
                resolution=checked_resolution,
                display=display,
                log=False,
            )
        payload = _payload_from_result(service, result)
        payload["preview"] = True
        if not os.path.isfile(result.path):
            raise McpInputError(
                "preview_missing", f"Preview image was not created: {result.path}"
            )
        return [payload, Image(path=result.path)]

    @server.tool(structured_output=True)
    @guarded
    def set_wallpaper(
        wallpaper_id: Annotated[
            str, Field(description="Catalog wallpaper ID to apply")
        ],
        display: Annotated[
            str | None,
            Field(description="Optional display selector; defaults to primary"),
        ] = None,
    ) -> dict:
        """Apply an existing cataloged wallpaper by ID without regenerating it."""
        checked_id = _check_wallpaper_id(wallpaper_id)
        display = _check_display(display)
        result = service.apply_wallpaper(
            checked_id, display=display, log=False
        )
        entry: dict[str, Any] = {}
        try:
            entry = service.get_wallpaper(checked_id)
        except CatalogError:
            entry = {}
        if not result.applied:
            error_extra: dict[str, Any] = {
                "applied": False,
                "wallpaper_id": checked_id,
                "path": result.path,
                "image_path": result.path,
                "image_uri": _image_uri(checked_id),
                "resolution": {
                    "width": int(entry.get("width", 0) or 0),
                    "height": int(entry.get("height", 0) or 0),
                },
                "preset": str(entry.get("preset", "")),
                "content_summary": dict(entry.get("content_summary") or {}),
                "background": dict(entry.get("background") or {}),
                "original_background": dict(result.original_background or {}),
                "generation_status": str(entry.get("generation_status", "completed")),
                "application_status": str(
                    entry.get("application_status", "not_applied")
                ),
                "metadata": entry,
            }
            if result.capability:
                error_extra["capability"] = result.capability
            return _error_payload(
                result.error or "apply_failed",
                result.message,
                **error_extra,
            )
        payload = _payload_from_entry(entry) if entry else {
            "ok": True,
            "wallpaper_id": checked_id,
            "path": result.path,
            "image_path": result.path,
            "image_uri": _image_uri(checked_id),
            "metadata": {},
        }
        payload.update(
            {
                "ok": True,
                "applied": True,
                "wallpaper_id": checked_id,
                "id": checked_id,
                "path": result.path,
                "image_path": result.path,
                "image_uri": _image_uri(checked_id),
                "backend": result.backend,
                "display_id": result.display_id,
                "display": result.display,
                "previous_captured": result.previous_captured,
                "preserved_previous": result.preserved_previous,
                "original_background": dict(result.original_background or {}),
                "application_status": "applied",
                "message": result.message,
            }
        )
        return payload

    @server.tool(structured_output=True)
    @guarded
    def unset_wallpaper(
        display: Annotated[
            str | None,
            Field(description="Optional display selector; defaults to primary"),
        ] = None,
    ) -> dict:
        """Safely restore the original desktop wallpaper configuration.

        Restores only while Gen-Wal's tracked wallpaper is still active and
        preserves the original plugin identity and parameters.
        """
        display = _check_display(display)
        result = service.unset(display=display, log=False)
        safe_noop = result.reason in ("no_state", "wallpaper_changed")
        payload: dict[str, Any] = {
            "ok": bool(result.restored or safe_noop),
            "restored": bool(result.restored),
            "restored_path": result.restored_path,
            "path": result.restored_path or "",
            "restored_plugin": result.restored_plugin,
            "restored_snapshot": dict(result.restored_snapshot or {}),
            "backend": result.backend,
            "display_id": result.display_id,
            "reason": result.reason,
            "message": result.message,
        }
        if result.capability:
            payload["capability"] = result.capability
        if not payload["ok"]:
            payload["error"] = result.reason or "restore_failed"
        return payload

    @server.tool(structured_output=True)
    @guarded
    def get_display_info(
        display: Annotated[
            str | None,
            Field(description="Optional display id, name or index selector"),
        ] = None,
    ) -> dict:
        """List connected desktop displays and backend capabilities."""
        display = _check_display(display)
        status = service.get_status(display=display)
        if status.backend == "unsupported":
            return _error_payload(
                "unsupported_desktop",
                status.message,
                supported=False,
                backend=status.backend,
                backend_label=status.backend_label,
                capabilities=dict(status.capabilities),
                display=status.display,
                selected=display,
                displays=[],
                count=0,
            )
        displays = service.get_display_info(display=display)
        if display is not None and not displays:
            raise McpInputError(
                "display_not_found",
                f"No display matched selector {display!r}",
            )
        return {
            "ok": True,
            "supported": bool(status.supported),
            "backend": status.backend,
            "backend_label": status.backend_label,
            "capabilities": dict(status.capabilities),
            "message": status.message,
            "display": status.display,
            "selected": display,
            "displays": displays,
            "count": len(displays),
        }

    @server.tool(structured_output=True)
    @guarded
    def get_wallpaper_preferences(
        include_options: Annotated[
            bool,
            Field(
                description=(
                    "Also return composition_options: every composition field "
                    "with its valid values, units and per-preset defaults"
                )
            ),
        ] = False,
    ) -> dict:
        """Get composition, resolution, background and automation preferences.

        Null composition values mean "use the preset default". Never returns
        provider API keys or other secrets.
        """
        prefs = service.get_wallpaper_preferences(include_options=bool(include_options))
        payload = {"ok": True}
        payload.update(prefs)
        return payload

    @server.tool(structured_output=True)
    @guarded
    def set_wallpaper_preferences(
        updates: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    "Preference fields as one object: any composition field "
                    "(preset, show_title, include_done, max_items, typography, "
                    "position, spacing, max_width, columns, safe_area, contrast, "
                    "design_version, layout, theme) plus resolution and "
                    "background. Nested objects merge with saved values; a "
                    "nested object set to null resets it."
                )
            ),
        ] = None,
        preset: Annotated[
            str | None, Field(description="Composition preset name")
        ] = None,
        position: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    "Text block position: horizontal (left|center|right|'<n>%'), "
                    "vertical (top|center|bottom|'<n>%'), offset_x, offset_y "
                    f"({LENGTH_DESCRIPTION}; positive moves right/down)"
                )
            ),
        ] = None,
        spacing: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    f"margin_x, margin_y ({LENGTH_DESCRIPTION}); item (0-4) and "
                    "section (0-6) spacing in em of the item font size"
                )
            ),
        ] = None,
        max_width: Annotated[
            float | str | None,
            Field(description=f"Maximum text block width ({LENGTH_DESCRIPTION})"),
        ] = None,
        columns: Annotated[
            int | str | None,
            Field(description="'auto', 1, 2 or 3"),
        ] = None,
        design_version: Annotated[
            int | None,
            Field(description="2 = adaptive layout (default); 1 = original layout"),
        ] = None,
        show_title: Annotated[
            bool | None, Field(description="Render the content title")
        ] = None,
        include_done: Annotated[
            bool | None, Field(description="Include completed content items")
        ] = None,
        max_items: Annotated[
            int | None, Field(description="Maximum combined content items")
        ] = None,
        typography: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    "heading_size, item_size, secondary_size (number = px at "
                    "1080p, adapted; '<n>px' exact), family, display_family, "
                    "body_family, weight, line_height (0.7-4), letter_spacing "
                    "(0-1 em), alignment (left|center|right), wrap"
                )
            ),
        ] = None,
        safe_area: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    "Reserved desktop zones, e.g. {dock:{side:'bottom',size:80}, "
                    "panel:{side:'top',size:48}}"
                )
            ),
        ] = None,
        contrast: Annotated[
            dict[str, Any] | None,
            Field(description="Contrast and scrim preferences"),
        ] = None,
        layout: Annotated[
            str | None, Field(description="Legacy layout preference")
        ] = None,
        theme: Annotated[
            str | None, Field(description="Theme name")
        ] = None,
        resolution: Annotated[
            dict[str, int] | str | None,
            Field(
                description=(
                    "Default resolution for generated backgrounds: 'auto' "
                    "(match the primary display, the default), {width,height} "
                    "or 'WxH' for a fixed size"
                )
            ),
        ] = None,
        background: Annotated[
            dict[str, Any] | None,
            Field(description="Default background preference object"),
        ] = None,
    ) -> dict:
        """Validate and persist wallpaper/composition preferences.

        Uses the same validation as `genwal composition set` and the config
        file. Wallpapers already in the catalog keep their own saved
        composition when refreshed.
        """
        merged: dict[str, Any] = {}
        if updates is not None:
            checked = _check_mapping(updates, "updates")
            assert checked is not None
            if "composition" in checked:
                nested = checked.pop("composition")
                if not isinstance(nested, Mapping):
                    raise McpInputError(
                        "invalid_input", "composition must be an object"
                    )
                merged.update(dict(nested))
            merged.update(checked)
        for key, value in (
            ("preset", preset),
            ("show_title", show_title),
            ("include_done", include_done),
            ("max_items", max_items),
            ("typography", typography),
            ("position", position),
            ("spacing", spacing),
            ("max_width", max_width),
            ("columns", columns),
            ("design_version", design_version),
            ("safe_area", safe_area),
            ("contrast", contrast),
            ("layout", layout),
            ("theme", theme),
            ("resolution", resolution),
            ("background", background),
        ):
            if value is not None:
                merged[key] = value
        if not merged:
            raise McpInputError(
                "invalid_input", "No preference fields were provided"
            )
        _check_payload_size(
            merged, "updates", max_bytes=MAX_PREFERENCES_BYTES
        )
        # Normalize resolution at the boundary for clear structured errors.
        if "resolution" in merged and not (
            isinstance(merged["resolution"], str)
            and merged["resolution"].strip().lower() == "auto"
        ):
            parsed = _request_resolution(merged["resolution"], None, None)
            merged["resolution"] = parsed
        if "background" in merged:
            merged["background"] = _check_background(merged["background"])
        result = service.set_wallpaper_preferences(merged)
        payload = {"ok": True}
        payload.update(result)
        return payload

    @server.tool(structured_output=True)
    @guarded
    def reset_wallpaper_preferences(
        fields: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Composition fields or dotted paths to reset to preset "
                    "defaults, e.g. ['position', 'typography.item_size']. "
                    "Omit to reset every composition field."
                )
            ),
        ] = None,
    ) -> dict:
        """Reset saved composition preferences to their preset defaults."""
        if fields is not None:
            if not isinstance(fields, list) or len(fields) > 50:
                raise McpInputError("invalid_input", "fields must be a list of at most 50 names")
            fields = [
                _clean_text(name, "fields", max_length=80, required=True).strip()
                for name in fields
            ]
        result = service.reset_wallpaper_preferences(fields)
        payload = {"ok": True}
        payload.update(result)
        return payload

    @server.tool(structured_output=True)
    @guarded
    def list_presets() -> dict:
        """List available composition presets and their visual settings."""
        return {"ok": True, "presets": service.list_presets()}

    # ------------------------------------------------ current background APIs
    @server.tool(structured_output=True)
    @guarded
    def get_current_background(
        display: Annotated[
            str | None,
            Field(description="Optional display selector"),
        ] = None,
    ) -> dict:
        """Inspect the active desktop background, original source and ownership.

        Read-only. Reports unsupported dynamic wallpaper plugins, remote
        sources, and unsupported backend capabilities as structured errors
        without modifying the wallpaper configuration.
        """
        display = _check_display(display)
        current = service.get_current_background(display=display)
        payload = {"ok": True}
        payload.update(current)
        if not current.get("supported"):
            payload["ok"] = False
            payload["error"] = current.get("error") or "unsupported_source"
        return payload

    @server.tool(structured_output=True)
    @guarded
    def compose_current_wallpaper(
        title: Annotated[
            str, Field(description="Title for transient content")
        ] = "",
        items: Annotated[
            list[str | dict[str, Any]] | None,
            Field(description="Transient content items"),
        ] = None,
        types: Annotated[
            list[str] | None,
            Field(description="Optional content types for transient items"),
        ] = None,
        content_mode: Annotated[
            str | None,
            Field(description="'saved' or 'transient'"),
        ] = None,
        preset: Annotated[
            str | None, Field(description="Composition preset name")
        ] = None,
        preferences: Annotated[
            dict[str, Any] | None,
            Field(description=PREFERENCE_OVERRIDES_DESCRIPTION),
        ] = None,
        width: Annotated[
            int | None, Field(description="Explicit canvas width")
        ] = None,
        height: Annotated[
            int | None, Field(description="Explicit canvas height")
        ] = None,
        resolution: Annotated[
            dict[str, int] | str | None,
            Field(description="Resolution as {width,height} or 'WxH'"),
        ] = None,
        display: Annotated[
            str | None, Field(description="Optional display selector")
        ] = None,
        source_wallpaper_id: Annotated[
            str | None,
            Field(
                description=(
                    "Optional catalog wallpaper ID (wp_<16 hex>) to use as the "
                    "template: its exact background, seed, palette, preset, "
                    "typography, layout, resolution and display are kept and "
                    "only the content is rendered again (saved content, or the "
                    "transient title/items/types override). Cannot be combined "
                    "with preset, preferences, width/height/resolution or display"
                )
            ),
        ] = None,
    ) -> dict:
        """Compose configured content over the current original background.

        With source_wallpaper_id, compose over that catalog wallpaper's exact
        original background and visual settings instead, e.g. after
        update_content. Saves a new wallpaper ID linked by revision_of, never
        changes the source and never applies it; use set_wallpaper to apply.
        Composition never uses Gen-Wal output as a background.
        """
        checked_source = (
            _check_wallpaper_id(source_wallpaper_id)
            if source_wallpaper_id is not None
            else None
        )
        mode, transient = _prepare_content_request(
            title=title, items=items, types=types, content_mode=content_mode
        )
        checked_preset = (
            _clean_text(
                preset, "preset", max_length=40, required=True
            ).strip()
            if preset is not None
            else None
        )
        checked_preferences = _check_preferences(preferences)
        checked_resolution = _request_resolution(resolution, width, height)
        display = _check_display(display)
        composed = service.compose_current_wallpaper(
            transient_content=transient,
            content_mode=mode,
            preset=checked_preset,
            preferences=checked_preferences,
            resolution=checked_resolution,
            display=display,
            source_wallpaper_id=checked_source,
            log=False,
        )
        entry = service.get_wallpaper(composed.wallpaper_id)
        payload = _payload_from_entry(entry)
        payload.update(
            {
                "composed": composed.composed,
                "applied": composed.applied,
                "original_background": dict(composed.original_background or {}),
                "message": composed.message,
            }
        )
        if checked_source is not None:
            payload["revision_of"] = composed.source_wallpaper_id
            payload["revision"] = dict(composed.revision)
        return payload

    @server.tool(structured_output=True)
    @guarded
    def refresh_wallpaper(
        wallpaper_id: Annotated[
            str,
            Field(
                description=(
                    "Catalog wallpaper ID (wp_<16 hex>) whose exact saved content, "
                    "palette and layout should be preserved"
                )
            ),
        ],
        background: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    "Optional new background request. Defaults to the current "
                    "original desktop background. Same forms as create_wallpaper: "
                    "{kind:'current_desktop'}, {kind:'user_file',path:...}, "
                    "{kind:'generated',prompt?:...} for a new AI image, or "
                    "{kind:'image_provider',image_provider:...} with one of: "
                    + BACKGROUND_PATTERNS
                )
            ),
        ] = None,
        display: Annotated[
            str | None,
            Field(description="Optional display id, name or index selector"),
        ] = None,
    ) -> dict:
        """Refresh a catalog wallpaper's saved content over a new background.

        Creates a new catalog wallpaper ID and never applies it automatically.
        Saved content is rendered from the original content snapshot; saved
        content and the source wallpaper are not mutated.
        """
        checked_id = _check_wallpaper_id(wallpaper_id)
        checked_background = _check_background(background)
        display = _check_display(display)
        result = service.refresh_wallpaper(
            checked_id,
            background=checked_background,
            display=display,
            log=False,
        )
        entry = service.get_wallpaper(result.wallpaper_id)
        payload = _payload_from_entry(entry)
        payload.update(result.to_dict())
        payload["ok"] = True
        payload["refresh"] = dict(entry.get("refresh") or {})
        payload["refreshed_from_background"] = dict(
            entry.get("refreshed_from_background") or {}
        )
        return payload

    # --------------------------------------------------------------- content
    def _content_path(svc: ContentService) -> str:
        return svc.store.path

    def _document_summary(document) -> dict[str, Any]:
        return {
            "title": document.title,
            "item_count": len(document.items),
            "active_item_count": sum(
                1 for item in document.items if not item.done
            ),
        }

    @server.tool(structured_output=True)
    @guarded
    def list_content(
        types: Annotated[
            list[str] | str | None,
            Field(description="Optional content type filter"),
        ] = None,
        include_done: Annotated[
            bool, Field(description="Include items marked done")
        ] = True,
        limit: Annotated[
            int | None, Field(description="Maximum items (0-1000)")
        ] = None,
    ) -> dict:
        """List editable content items from Gen-Wal's local content store."""
        types = _validate_types(types)
        limit = _check_limit(limit)
        svc = content_service()
        items = svc.list_items(
            types=types,
            include_done=include_done,
            limit=limit,
        )
        return {
            "ok": True,
            "items": [item.to_dict() for item in items],
            "count": len(items),
            "types": types or [],
            "include_done": bool(include_done),
            "limit": limit,
            "content_path": _content_path(svc),
        }

    @server.tool(structured_output=True)
    @guarded
    def get_content(
        item_id: Annotated[
            str,
            Field(
                description=(
                    "Optional local item ID. Omit to get the resolved content "
                    "document used for compositions."
                )
            ),
        ] = "",
        include_done: Annotated[
            bool, Field(description="Include items marked done")
        ] = True,
        types: Annotated[
            list[str] | None,
            Field(description="Optional content type filter"),
        ] = None,
        limit: Annotated[
            int | None, Field(description="Maximum items (0-1000)")
        ] = None,
    ) -> dict:
        """Get one local content item or the resolved composition content."""
        svc = content_service()
        if item_id:
            checked_id = _clean_text(
                item_id,
                "item_id",
                max_length=MAX_ITEM_ID_LENGTH,
                required=True,
            ).strip()
            item = svc.get_item(checked_id)
            if item is None:
                raise McpInputError(
                    "content_not_found",
                    f"Content item '{checked_id}' not found",
                )
            return {
                "ok": True,
                "item": item.to_dict(),
                "content_path": _content_path(svc),
            }
        validated_types = _validate_types(types)
        limit = _check_limit(limit)
        prefs = svc.preferences()
        local = svc.local_document()
        query = ContentQuery(
            types=validated_types or (),
            include_done=bool(include_done),
            limit=limit if limit is not None else prefs.max_items,
        )
        if prefs.has_enabled_sources:
            resolved = svc.collect(prefs, query=query)
            source = "configured_sources"
        else:
            resolved = filter_document(local, query)
            source = "local"
        return {
            "ok": True,
            "source": source,
            "configured_sources": bool(prefs.has_enabled_sources),
            "document": resolved.to_dict(),
            "items": [item.to_dict() for item in resolved.items],
            "count": len(resolved.items),
            "summary": _document_summary(resolved),
            "local_summary": _document_summary(local),
            "content_path": _content_path(svc),
        }

    @server.tool(structured_output=True)
    @guarded
    def add_content(
        text: Annotated[
            str, Field(description="Content item text (max 2000 characters)")
        ],
        type: Annotated[
            str, Field(description="Content item type, e.g. goal or reminder")
        ] = "goal",
        id: Annotated[
            str,
            Field(description="Optional explicit item ID"),
        ] = "",
        done: Annotated[
            bool, Field(description="Create the item marked done")
        ] = False,
    ) -> dict:
        """Add an item to the local editable content store."""
        checked_text = _clean_text(
            text, "text", max_length=MAX_TEXT_LENGTH, required=True
        ).strip()
        checked_type = _clean_text(
            type, "type", max_length=MAX_TYPE_LENGTH, required=True
        ).strip()
        checked_id = None
        if id:
            checked_id = _clean_text(
                id, "id", max_length=MAX_ITEM_ID_LENGTH, required=True
            ).strip()
        svc = content_service()
        item = svc.add_item(
            text=checked_text,
            type=checked_type,
            id=checked_id,
            done=bool(done),
        )
        return {
            "ok": True,
            "item": item.to_dict(),
            "content_path": _content_path(svc),
        }

    @server.tool(structured_output=True)
    @guarded
    def update_content(
        item_id: Annotated[
            str, Field(description="Content item ID to update")
        ],
        text: Annotated[
            str | None, Field(description="New item text")
        ] = None,
        type: Annotated[
            str | None, Field(description="New item type")
        ] = None,
        done: Annotated[
            bool | None, Field(description="New done state")
        ] = None,
    ) -> dict:
        """Update text, type or done state of a local content item."""
        if text is None and type is None and done is None:
            raise McpInputError(
                "invalid_input", "No content fields were provided to update"
            )
        checked_id = _clean_text(
            item_id,
            "item_id",
            max_length=MAX_ITEM_ID_LENGTH,
            required=True,
        ).strip()
        checked_text = (
            _clean_text(
                text, "text", max_length=MAX_TEXT_LENGTH, required=True
            ).strip()
            if text is not None
            else None
        )
        checked_type = (
            _clean_text(
                type, "type", max_length=MAX_TYPE_LENGTH, required=True
            ).strip()
            if type is not None
            else None
        )
        svc = content_service()
        item = svc.update_item(
            checked_id,
            text=checked_text,
            type=checked_type,
            done=done,
        )
        return {
            "ok": True,
            "item": item.to_dict(),
            "content_path": _content_path(svc),
        }

    @server.tool(structured_output=True)
    @guarded
    def remove_content(
        item_id: Annotated[
            str, Field(description="Content item ID to remove")
        ],
    ) -> dict:
        """Remove an item from the local editable content store."""
        checked_id = _clean_text(
            item_id,
            "item_id",
            max_length=MAX_ITEM_ID_LENGTH,
            required=True,
        ).strip()
        svc = content_service()
        item = svc.remove_item(checked_id)
        return {
            "ok": True,
            "removed": True,
            "item": item.to_dict(),
            "content_path": _content_path(svc),
        }

    @server.tool(structured_output=True)
    @guarded
    def set_content_done(
        item_id: Annotated[
            str, Field(description="Content item ID")
        ],
        done: Annotated[
            bool, Field(description="True to mark done, false for active")
        ] = True,
    ) -> dict:
        """Mark a local content item done or active (display-only flag)."""
        checked_id = _clean_text(
            item_id,
            "item_id",
            max_length=MAX_ITEM_ID_LENGTH,
            required=True,
        ).strip()
        svc = content_service()
        item = svc.set_done(checked_id, done=bool(done))
        return {
            "ok": True,
            "item": item.to_dict(),
            "content_path": _content_path(svc),
        }

    @server.tool(structured_output=True)
    @guarded
    def list_content_sources() -> dict:
        """List configured content sources and registered content providers.

        Read-only; provider option values are not exposed.
        """
        svc = content_service()
        cfg = service._load_config()
        prefs = CompositionPreferences.from_config(cfg)
        sources = [
            {
                "provider": source.provider,
                "enabled": source.enabled,
                "limit": source.limit,
                "types": list(source.types),
                "option_keys": sorted(source.options.keys()),
            }
            for source in prefs.sources
        ]
        providers = [
            {"name": name, "origin": str(meta.get("origin", "builtin"))}
            for name, meta in sorted(svc.list_providers().items())
        ]
        local = svc.store
        return {
            "ok": True,
            "sources": sources,
            "enabled_count": sum(1 for source in sources if source["enabled"]),
            "providers": providers,
            "local_store": {
                "path": local.path,
                "exists": local.exists(),
            },
        }

    # ------------------------------------------------------------- resources
    def _resource_error(exc: Exception) -> ValueError:
        if isinstance(exc, CatalogError):
            return ValueError(f"{exc.code}: {exc.message}")
        if isinstance(exc, McpInputError):
            return ValueError(f"{exc.code}: {exc.message}")
        return ValueError(str(exc))

    @server.resource(
        "genwal://wallpapers/{wallpaper_id}/image",
        mime_type="image/jpeg",
        description="JPEG image for a cataloged Gen-Wal wallpaper ID",
    )
    def wallpaper_image_resource(wallpaper_id: str) -> bytes:
        try:
            with contextlib.redirect_stdout(sys.stderr):
                checked_id = _check_wallpaper_id(wallpaper_id)
                entry = service.get_wallpaper(checked_id)
                with open(entry["image_path"], "rb") as handle:
                    return handle.read()
        except Exception as exc:
            raise _resource_error(exc) from exc

    @server.resource(
        "genwal://wallpapers/{wallpaper_id}/metadata",
        mime_type="application/json",
        description="JSON metadata for a cataloged Gen-Wal wallpaper ID",
    )
    def wallpaper_metadata_resource(wallpaper_id: str) -> str:
        try:
            with contextlib.redirect_stdout(sys.stderr):
                checked_id = _check_wallpaper_id(wallpaper_id)
                entry = service.get_wallpaper(checked_id)
                return json.dumps(entry, indent=2, sort_keys=True)
        except Exception as exc:
            raise _resource_error(exc) from exc

    return server


__all__ = ["create_server", "SERVER_NAME", "SERVER_VERSION"]
