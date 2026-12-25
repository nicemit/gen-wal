"""Shared rendering core for legacy generation, direct creation and compose.

The implementation deliberately separates *content selection* (handled by
services) from *background acquisition* and *composition*.  The composition
engine only ever receives a Pillow image, a ContentDocument and preferences, so
generated backgrounds, user files and the current desktop wallpaper all follow
the same render path.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Mapping

from PIL import Image

from src.backgrounds import (
    BackgroundError,
    BackgroundSource,
    file_fingerprint,
    load_background_image,
    resolve_local_background,
    resolve_user_file,
)
from src.composition.preferences import CompositionPreferences, normalize_preset
from src.content.models import (
    ContentDocument,
    ContentError,
    ContentItem,
    normalize_type,
    parse_bool,
)

MAX_DIMENSION = 16384
MAX_CANVAS_PIXELS = 100_000_000
CONTENT_PLAN_VERSION = 1
RENDER_CONTEXT_VERSION = 1


class ContentPlanError(ValueError):
    """Structured error for a missing, legacy or malformed content plan."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def normalize_resolution(value: Any) -> tuple[int, int] | None:
    """Normalize ``{"width": w, "height": h}``, ``[w, h]`` or ``"WxH"``."""
    if value is None:
        return None
    width = height = None
    if isinstance(value, Mapping):
        width = value.get("width")
        height = value.get("height")
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        width, height = value
    elif isinstance(value, str):
        text = value.strip().lower().replace("×", "x")
        if "x" in text:
            parts = text.split("x", 1)
            try:
                width, height = int(parts[0]), int(parts[1])
            except ValueError as exc:
                raise ContentError(f"Invalid resolution: {value!r}") from exc
    if width is None or height is None:
        raise ContentError(f"Invalid resolution: {value!r}")
    if isinstance(width, bool) or isinstance(height, bool):
        raise ContentError(f"Invalid resolution: {value!r}")
    try:
        width = int(width)
        height = int(height)
    except (TypeError, ValueError) as exc:
        raise ContentError(f"Invalid resolution: {value!r}") from exc
    if width <= 0 or height <= 0:
        raise ContentError("Resolution width and height must be positive")
    if width > MAX_DIMENSION or height > MAX_DIMENSION:
        raise ContentError(
            f"Resolution exceeds maximum dimension of {MAX_DIMENSION} pixels"
        )
    if width * height > MAX_CANVAS_PIXELS:
        raise ContentError(
            f"Resolution exceeds maximum canvas size of {MAX_CANVAS_PIXELS} pixels"
        )
    return width, height


def coerce_content_document(
    *,
    title: str = "",
    items: Any = None,
    types: Any = None,
) -> ContentDocument:
    """Build a transient in-memory ContentDocument from agent input.

    Nothing is read from or written to the saved content store.
    """
    if items is None:
        raw_items: list[Any] = []
    elif isinstance(items, str):
        raw_items = [items]
    elif isinstance(items, (list, tuple)):
        raw_items = list(items)
    else:
        raise ContentError("Content items must be a list")

    if isinstance(types, str):
        type_list: list[Any] = [types]
    elif isinstance(types, (list, tuple)):
        type_list = list(types)
    elif types is None:
        type_list = []
    else:
        raise ContentError("Content types must be a string or list")

    normalized: list[ContentItem] = []
    for index, raw in enumerate(raw_items):
        if isinstance(raw, str):
            item_type = (
                type_list[index]
                if index < len(type_list)
                else (type_list[0] if type_list else "goal")
            )
            normalized.append(
                ContentItem(id=f"transient-{index + 1}", type=item_type, text=raw)
            )
        elif isinstance(raw, Mapping):
            data = dict(raw)
            data.setdefault("type", "goal")
            data.setdefault("id", f"transient-{index + 1}")
            if "text" not in data and "content" in data:
                data["text"] = data["content"]
            normalized.append(ContentItem.from_dict(data))
        else:
            raise ContentError(
                f"Content item at index {index} must be text or an object"
            )
    if not normalized:
        raise ContentError("At least one content item is required")
    if not isinstance(title, str):
        raise ContentError("Content title must be a string")
    return ContentDocument(title=title, items=normalized)


def content_summary(
    document: ContentDocument,
    *,
    mode: str,
    providers: list[str] | None = None,
    quote: str | None = None,
) -> dict[str, Any]:
    by_type: dict[str, int] = {}
    for item in document.items:
        by_type[item.type] = by_type.get(item.type, 0) + 1
    summary: dict[str, Any] = {
        "mode": mode,
        "title": document.title,
        "item_count": len(document.items),
        "active_item_count": sum(1 for item in document.items if not item.done),
        "types": by_type,
    }
    if providers:
        summary["providers"] = list(providers)
    if not document.items and quote:
        summary["quote_preview"] = str(quote)[:160]
    return summary


def apply_composition_overrides(
    base: CompositionPreferences, updates: Mapping[str, Any] | None
) -> CompositionPreferences:
    """Return preferences with validated visual/content overrides applied."""
    if not updates:
        return base
    if not isinstance(updates, Mapping):
        raise ContentError("Composition preferences must be an object")
    allowed = {
        "preset",
        "show_title",
        "include_done",
        "max_items",
        "typography",
        "safe_area",
        "contrast",
        "layout",
        "theme",
    }
    unknown = sorted(set(updates) - allowed)
    if unknown:
        raise ContentError(
            f"Unknown composition preference(s): {', '.join(unknown)}"
        )
    data = base.to_dict()
    for key, value in updates.items():
        data[key] = value
    return CompositionPreferences.from_dict(data)


def validate_background_preferences(value: Any) -> dict[str, Any]:
    """Validate the explicit background request fields accepted by creation."""
    if value is None:
        return {"kind": "generated"}
    if not isinstance(value, Mapping):
        raise ContentError("background preferences must be an object")
    raw = dict(value)
    kind = str(raw.get("kind") or raw.get("type") or "generated").strip().lower()
    aliases = {
        "provider": "image_provider",
        "generated": "generated",
        "image_provider": "image_provider",
        "generated_provider": "generated",
        "user_file": "user_file",
        "file": "user_file",
        "image_file": "user_file",
        "current_desktop": "current_desktop",
        "current_wallpaper": "current_desktop",
        "desktop": "current_desktop",
    }
    normalized = aliases.get(kind)
    if normalized is None:
        raise ContentError(
            f"Unknown background kind {kind!r}; expected generated, "
            "image_provider, user_file or current_desktop"
        )
    if normalized == "image_provider":
        provider = raw.get("image_provider") or raw.get("provider") or raw.get("name")
        if not isinstance(provider, str) or not provider.strip():
            raise ContentError("background.image_provider is required")
        return {"kind": "image_provider", "image_provider": provider.strip()}
    if normalized == "user_file":
        path = raw.get("path") or raw.get("file")
        if not isinstance(path, str) or not path.strip():
            raise ContentError("background.path is required for a user file")
        return {"kind": "user_file", "path": path.strip()}
    if normalized == "current_desktop":
        return {"kind": "current_desktop"}
    return {"kind": "generated"}


@dataclass
class RenderArtifact:
    image: Image.Image
    width: int
    height: int
    seed: int
    seed_config: Any
    theme: str
    layout: str
    palette_provider: str
    image_provider: str
    quote_provider: str
    color_mode: str
    quote: str
    content_providers: list[str] = field(default_factory=list)
    preset: str = "minimal"
    composition: dict[str, Any] = field(default_factory=dict)
    content_mode: str = "saved"
    content_summary: dict[str, Any] = field(default_factory=dict)
    content_document: dict[str, Any] = field(default_factory=dict)
    composition_preferences: dict[str, Any] = field(default_factory=dict)
    background: dict[str, Any] = field(default_factory=dict)
    image_provider_settings: dict[str, Any] = field(default_factory=dict)
    palette: dict[str, Any] = field(default_factory=dict)


def _json_safe_copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True))


def build_content_plan(artifact: RenderArtifact) -> dict[str, Any]:
    """Build a versioned, self-contained content and render snapshot.

    The plan captures everything needed to regenerate the same foreground
    over a different background: exact content, composition preferences,
    resolved palette and the original resolved composition metadata. Legacy
    generation never calls this function.
    """
    return {
        "version": CONTENT_PLAN_VERSION,
        "document": _json_safe_copy(artifact.content_document),
        "composition": _json_safe_copy(artifact.composition_preferences),
        "resolution": {
            "width": int(artifact.width),
            "height": int(artifact.height),
        },
        "preset": artifact.preset,
        "content_mode": artifact.content_mode,
        "content_providers": list(artifact.content_providers),
        "render_context": {
            "version": RENDER_CONTEXT_VERSION,
            "seed": int(artifact.seed),
            "seed_config": _json_safe_copy(artifact.seed_config),
            "theme": artifact.theme,
            "layout": artifact.layout,
            "palette_provider": artifact.palette_provider,
            "quote_provider": artifact.quote_provider,
            "image_provider": artifact.image_provider,
            "color_mode": artifact.color_mode,
            "palette": _json_safe_copy(artifact.palette),
            "layout_snapshot": _json_safe_copy(artifact.composition),
        },
    }


def validate_content_plan(plan: Any) -> dict[str, Any]:
    """Validate a persisted content plan and return typed/normalized parts.

    Raises :class:`ContentPlanError` with ``content_plan_unavailable`` for
    legacy entries that have no versioned plan, and ``invalid_content_plan``
    for malformed or unsupported data.
    """
    if not isinstance(plan, Mapping):
        raise ContentPlanError(
            "invalid_content_plan", "Wallpaper content plan must be an object."
        )
    if "version" not in plan:
        raise ContentPlanError(
            "content_plan_unavailable",
            "Wallpaper has no versioned content plan.",
        )
    version = plan.get("version")
    if version != CONTENT_PLAN_VERSION or isinstance(version, bool):
        raise ContentPlanError(
            "invalid_content_plan",
            f"Unsupported content plan version: {version!r}.",
        )
    for key in (
        "document",
        "composition",
        "resolution",
        "render_context",
    ):
        if key not in plan:
            raise ContentPlanError(
                "invalid_content_plan",
                f"Content plan is missing '{key}'.",
            )
    try:
        document = ContentDocument.from_dict(plan["document"])
    except ContentError as exc:
        raise ContentPlanError(
            "invalid_content_plan", f"Invalid content plan document: {exc}"
        ) from exc
    try:
        composition = CompositionPreferences.from_dict(plan["composition"])
    except ContentError as exc:
        raise ContentPlanError(
            "invalid_content_plan", f"Invalid content plan composition: {exc}"
        ) from exc
    try:
        resolution = normalize_resolution(plan["resolution"])
    except ContentError as exc:
        raise ContentPlanError(
            "invalid_content_plan", f"Invalid content plan resolution: {exc}"
        ) from exc
    if resolution is None:
        raise ContentPlanError(
            "invalid_content_plan", "Content plan resolution is missing."
        )
    raw_preset = plan.get("preset", composition.preset)
    try:
        preset = normalize_preset(raw_preset)
    except ContentError as exc:
        raise ContentPlanError(
            "invalid_content_plan", f"Invalid content plan preset: {exc}"
        ) from exc
    content_mode = plan.get("content_mode", "saved")
    if not isinstance(content_mode, str) or not content_mode.strip():
        raise ContentPlanError(
            "invalid_content_plan", "Content plan content_mode is invalid."
        )
    providers = plan.get("content_providers", [])
    if not isinstance(providers, list) or any(
        not isinstance(item, str) for item in providers
    ):
        raise ContentPlanError(
            "invalid_content_plan",
            "Content plan content_providers must be a list of strings.",
        )
    context = plan.get("render_context")
    if not isinstance(context, Mapping):
        raise ContentPlanError(
            "invalid_content_plan", "Content plan render_context must be an object."
        )
    context_version = context.get("version")
    if (
        context_version != RENDER_CONTEXT_VERSION
        or isinstance(context_version, bool)
    ):
        raise ContentPlanError(
            "invalid_content_plan",
            f"Unsupported render context version: {context_version!r}.",
        )
    seed = context.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ContentPlanError(
            "invalid_content_plan", "Render context seed must be an integer."
        )
    for key in ("theme", "layout", "palette_provider", "color_mode"):
        value = context.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ContentPlanError(
                "invalid_content_plan", f"Render context {key} is invalid."
            )
    palette = context.get("palette")
    if not isinstance(palette, Mapping):
        raise ContentPlanError(
            "invalid_content_plan", "Render context palette must be an object."
        )
    layout_snapshot = context.get("layout_snapshot")
    if not isinstance(layout_snapshot, Mapping):
        raise ContentPlanError(
            "invalid_content_plan",
            "Render context layout_snapshot must be an object.",
        )
    font_sizes = layout_snapshot.get("font_sizes")
    if not isinstance(font_sizes, Mapping):
        raise ContentPlanError(
            "invalid_content_plan",
            "Render context layout_snapshot is missing font sizes.",
        )
    for key in ("body", "title", "label", "quote"):
        value = font_sizes.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ContentPlanError(
                "invalid_content_plan",
                f"Render context layout_snapshot font_sizes.{key} is invalid.",
            )
    views = layout_snapshot.get("items")
    if not isinstance(views, list):
        raise ContentPlanError(
            "invalid_content_plan",
            "Render context layout_snapshot items must be a list.",
        )
    for key in ("text_color", "accent_color"):
        color = layout_snapshot.get(key)
        if not isinstance(color, (list, tuple)) or len(color) < 3:
            raise ContentPlanError(
                "invalid_content_plan",
                f"Render context layout_snapshot {key} is invalid.",
            )
    contrast = layout_snapshot.get("contrast")
    if contrast is not None and not isinstance(contrast, Mapping):
        raise ContentPlanError(
            "invalid_content_plan",
            "Render context layout_snapshot contrast is invalid.",
        )
    return {
        "version": CONTENT_PLAN_VERSION,
        "document": document,
        "composition": composition,
        "resolution": resolution,
        "preset": preset,
        "content_mode": content_mode.strip(),
        "content_providers": list(providers),
        "render_context": _json_safe_copy(dict(context)),
    }


def load_content_plan(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize the content plan stored on a catalog entry."""
    if not isinstance(entry, Mapping):
        raise ContentPlanError(
            "content_plan_unavailable", "Wallpaper entry is not an object."
        )
    plan = entry.get("content_plan")
    if plan is None:
        raise ContentPlanError(
            "content_plan_unavailable",
            "Wallpaper has no content plan; it cannot be refreshed.",
        )
    if isinstance(plan, Mapping) and "version" not in plan:
        raise ContentPlanError(
            "content_plan_unavailable",
            "Wallpaper has a legacy content plan without versioning.",
        )
    return validate_content_plan(plan)


def merge_composition_preferences(
    base: CompositionPreferences, updates: Mapping[str, Any] | None
) -> CompositionPreferences:
    """Apply optional preset shorthand plus detailed composition overrides."""
    if not updates:
        return base
    if not isinstance(updates, Mapping):
        raise ContentError("Composition preferences must be an object")
    return apply_composition_overrides(base, updates)


def render_wallpaper_asset(
    cfg: Mapping[str, Any],
    preferences: CompositionPreferences,
    *,
    document: ContentDocument | None = None,
    content_mode: str = "saved",
    content_providers: list[str] | None = None,
    background: Mapping[str, Any] | None = None,
    background_source: BackgroundSource | None = None,
    resolution: tuple[int, int] | None = None,
    native_size: tuple[int, int] | None = None,
    fallback_quote: bool = True,
    emit=None,
    render_context: Mapping[str, Any] | None = None,
) -> RenderArtifact:
    """Render a complete wallpaper image without touching the desktop."""
    from src.color.strategies import apply_strategy, compute_color_strategy
    from src.composition.engine import render_document as compose_document
    from src.env import collect_env_signals
    from src.providers import auto_register, get_provider
    from src.renderer import apply_grain, apply_vignette
    from src.seed import derive_seed, generate_daily_seed

    def log(message: str) -> None:
        if emit is not None:
            emit(message)

    cfg = dict(cfg)
    render_prefs = preferences
    context = dict(render_context) if isinstance(render_context, Mapping) else {}
    reference_layout = context.get("layout_snapshot")
    if reference_layout is not None and not isinstance(reference_layout, Mapping):
        reference_layout = None
    theme_name = str(context.get("theme") or preferences.theme)
    env = collect_env_signals()
    seed_cfg = context.get("seed_config", cfg.get("seed", "auto"))
    context_seed = context.get("seed")
    if isinstance(context_seed, int) and not isinstance(context_seed, bool):
        base_seed = int(context_seed)
    else:
        base_seed = generate_daily_seed(theme_name, seed_cfg)
    color_seed = derive_seed(base_seed, "color")
    pattern_seed = derive_seed(base_seed, "pattern")

    auto_register()
    palette_name = str(
        context.get("palette_provider")
        or cfg.get("palette_provider", "system_theme")
    )
    quote_name = str(
        context.get("quote_provider") or cfg.get("quote_provider", "csv")
    )
    image_name = str(
        context.get("image_provider") or cfg.get("image_provider", "gradient")
    )
    color_mode = str(context.get("color_mode") or cfg.get("color_mode", "balanced"))
    layout_name = str(context.get("layout") or preferences.layout)

    if context:
        saved_palette = context.get("palette")
        if not isinstance(saved_palette, Mapping):
            raise ContentError(
                "Render context requires a saved palette snapshot"
            )
        palette = dict(saved_palette)
        log("🎨 Reusing saved palette snapshot...")
    else:
        palette_prov = get_provider("palette", palette_name, cfg)
        log("🎨 Generating Palette...")
        base_palette = palette_prov.generate(base_seed, env, cfg)
        strategy = compute_color_strategy(color_mode, color_seed)
        palette = apply_strategy(base_palette, strategy, color_seed)
    env["palette"] = palette

    quote = None
    if document is None:
        if not fallback_quote:
            raise ContentError("No content document was supplied")
        log("📝 Fetching Quote...")
        quote_prov = get_provider("quote", quote_name, cfg)
        quote = str(quote_prov.generate(base_seed, env, cfg))
        quote_text = quote.strip() or "—"
        document = ContentDocument(
            title="",
            items=[ContentItem(id="legacy-quote", type="quote", text=quote_text)],
        )
        render_prefs = apply_composition_overrides(
            preferences, {"max_items": None, "include_done": True}
        )
        content_mode = "quote"
    else:
        quote = "\n".join(item.text for item in document.items)
        if not document.items and fallback_quote:
            log("📝 Fetching Quote...")
            quote_prov = get_provider("quote", quote_name, cfg)
            quote = str(quote_prov.generate(base_seed, env, cfg))
            quote_text = quote.strip() or "—"
            document = ContentDocument(
                title="",
                items=[ContentItem(id="legacy-quote", type="quote", text=quote_text)],
            )
            render_prefs = apply_composition_overrides(
                preferences, {"max_items": None, "include_done": True}
            )
            content_mode = "quote"

    log(f'    > "{quote}"')

    # Background acquisition. The composition engine receives one Pillow image
    # regardless of where the background came from.
    bg_spec = dict(background or {"kind": "generated"})
    bg_kind = bg_spec.get("kind", "generated")
    bg_description: dict[str, Any]
    if bg_kind == "user_file":
        source = resolve_user_file(bg_spec["path"])
        base_image = load_background_image(source)
        bg_description = source.to_dict()
        effective_resolution = resolution or (
            (source.width, source.height) if source.width and source.height else None
        )
    elif bg_kind == "current_desktop" or bg_kind == "current_background":
        source = background_source
        if source is None and isinstance(bg_spec.get("source"), BackgroundSource):
            source = bg_spec["source"]
        if source is None and bg_spec.get("path"):
            source = resolve_local_background(
                bg_spec["path"], kind="current_desktop", provider="desktop"
            )
        if source is None:
            raise BackgroundError(
                "missing_background_source",
                "Current desktop background could not be resolved.",
            )
        base_image = load_background_image(source)
        bg_description = source.to_dict()
        effective_resolution = resolution or native_size or base_image.size
    else:
        if bg_kind == "image_provider" and bg_spec.get("image_provider"):
            image_name = str(bg_spec["image_provider"])
        if resolution is None:
            if native_size:
                resolution = native_size
            else:
                cfg_resolution = cfg.get("resolution", {}) or {}
                resolution = normalize_resolution(
                    {
                        "width": cfg_resolution.get("width", 1920),
                        "height": cfg_resolution.get("height", 1080),
                    }
                )
        width, height = resolution
        log(f"🖼️  Generating Image ({image_name})...")
        image_prov = get_provider("image", image_name, cfg)
        base_image = image_prov.generate(pattern_seed, env, cfg, width, height)
        log("✨ Applying Post-Processing Enhancements...")
        base_image = apply_vignette(base_image, strength=0.2)
        base_image = apply_grain(base_image, seed=pattern_seed, strength=8)
        bg_description = {
            "kind": "generated",
            "provider": image_name,
            "supported": True,
            "width": int(base_image.width),
            "height": int(base_image.height),
        }
        effective_resolution = resolution

    if resolution is None:
        if native_size and native_size[0] > 0 and native_size[1] > 0:
            effective_resolution = native_size
        else:
            effective_resolution = base_image.size
    else:
        effective_resolution = resolution
    width, height = effective_resolution
    if width <= 0 or height <= 0:
        raise ContentError("Resolved canvas dimensions must be positive")

    log(
        f"📐 Composing Layout: {layout_name} "
        f"(preset: {render_prefs.preset})..."
    )
    composition = compose_document(
        base_image,
        document,
        palette,
        render_prefs,
        (width, height),
        render_context=context or None,
    )
    artifact = RenderArtifact(
        image=composition.image,
        width=int(width),
        height=int(height),
        seed=int(base_seed),
        seed_config=seed_cfg,
        theme=theme_name,
        layout=layout_name,
        palette_provider=palette_name,
        image_provider=image_name,
        quote_provider=quote_name,
        color_mode=color_mode,
        quote=str(quote),
        content_providers=list(content_providers or []),
        preset=render_prefs.preset,
        composition=composition.metadata,
        content_mode=content_mode,
        content_summary=content_summary(
            document,
            mode=content_mode,
            providers=list(content_providers or []),
            quote=None if document.items else str(quote),
        ),
        content_document=document.to_dict(),
        composition_preferences=render_prefs.to_dict(),
        background=bg_description,
        image_provider_settings={"image_provider": image_name},
        palette=dict(palette),
    )
    return artifact
