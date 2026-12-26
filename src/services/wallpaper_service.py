"""Application service layer for generation, application and restoration.

Generation/preview never change the desktop wallpaper. Applying captures the
currently active wallpaper snapshot before changing it, and ``unset`` restores
that snapshot only while Gen-Wal's wallpaper is still the active one.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import replace
from datetime import datetime
from typing import Any, Mapping

from PIL import Image

import src.config as config
from src.backgrounds import (
    BackgroundError,
    BackgroundSource,
    canonical_snapshot_fingerprint,
    file_fingerprint,
    load_background_image,
    resolve_desktop_snapshot,
    source_fingerprint,
)
from src.content.models import ContentDocument, ContentError
from src.desktop import (
    CAP_APPLY_WALLPAPER,
    CAP_DISPLAY_INFO,
    CAP_MULTIPLE_DISPLAYS,
    CAP_READ_CURRENT_WALLPAPER,
    CAP_RESOLVE_LOCAL_BACKGROUND,
    CAP_RESTORE_CONFIGURATION,
    BackendCapabilityError,
    BackendError,
    DisplayInfo,
    detect_backend,
    unavailable_capabilities,
)
from src.services.creation import (
    apply_composition_overrides,
    build_content_plan,
    coerce_content_document,
    content_summary,
    load_content_plan,
    configured_resolution,
    normalize_resolution,
    render_wallpaper_asset,
    template_render_context,
    validate_background_preferences,
)
from src.services.models import (
    ApplyResult,
    ComposeResult,
    GenerationResult,
    RefreshResult,
    UnsetResult,
    WallpaperStatus,
)
from src.services.state import (
    STATE_VERSION,
    StateError,
    StateStore,
    default_state,
    display_key,
)
from src.services.wallpaper_catalog import (
    CatalogError,
    WallpaperCatalog,
    is_valid_wallpaper_id,
)


def _same_path(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    try:
        return os.path.realpath(left) == os.path.realpath(right)
    except OSError:
        return os.path.abspath(left) == os.path.abspath(right)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class WallpaperService:
    """Single application-service entry point for CLI, UI and MCP."""

    def __init__(
        self,
        backend=None,
        state_store: StateStore | None = None,
        history_dir: str | None = None,
        config_loader=None,
        env: Mapping[str, str] | None = None,
        catalog: WallpaperCatalog | None = None,
        config_mutator=None,
    ):
        self._explicit_backend = backend
        self._state_store = state_store
        self._history_dir = history_dir
        self._config_loader = config_loader or config.load_config
        self._env = env
        self._catalog_store = catalog
        self._config_mutator = config_mutator

    # ------------------------------------------------------------------ setup
    def _load_config(self) -> dict[str, Any]:
        return self._config_loader()

    def _desktop_name(self) -> str:
        env = os.environ if self._env is None else self._env
        return env.get("XDG_CURRENT_DESKTOP", "Unknown")

    def _resolve_backend(self, cfg: dict[str, Any] | None = None):
        if self._explicit_backend is not None:
            return self._explicit_backend
        cfg = cfg if cfg is not None else self._load_config()
        preferred = cfg.get("wallpaper_backend", "auto")
        return detect_backend(env=self._env, preferred=preferred)

    def _store(self) -> StateStore:
        return self._state_store or StateStore()

    def _unsupported_message(self, preferred: str = "auto") -> str:
        if preferred and preferred not in ("auto", ""):
            return (
                f"Configured wallpaper backend '{preferred}' is not available "
                f"in this session (desktop: {self._desktop_name()})."
            )
        return f"OS '{self._desktop_name()}' wallpaper setting not fully supported yet."

    def _capabilities(self, backend) -> dict[str, bool]:
        if backend is None:
            return unavailable_capabilities()
        getter = getattr(backend, "get_capabilities", None)
        if callable(getter):
            capabilities = getter()
            if isinstance(capabilities, Mapping):
                return {str(key): bool(value) for key, value in capabilities.items()}
        return unavailable_capabilities()

    def _capability_message(self, backend, capability: str) -> str:
        label = getattr(backend, "label", getattr(backend, "id", "Desktop"))
        return f"{label} backend does not support capability '{capability}'."

    def _capability_error(self, backend, capability: str) -> BackendCapabilityError:
        return BackendCapabilityError(
            getattr(backend, "id", "unsupported"),
            capability,
            self._capability_message(backend, capability),
        )

    def _first_missing_capability(self, backend, required) -> str:
        capabilities = self._capabilities(backend)
        for capability in required:
            if not capabilities.get(capability, False):
                return capability
        return ""

    def _fill_display_resolution(self, displays: list[DisplayInfo], cfg: dict[str, Any]):
        width, height = configured_resolution(cfg) or (0, 0)
        filled: list[DisplayInfo] = []
        for display in displays:
            if (display.width <= 0 or display.height <= 0) and width > 0 and height > 0:
                display = replace(
                    display,
                    width=display.width if display.width > 0 else width,
                    height=display.height if display.height > 0 else height,
                )
            filled.append(display)
        return filled

    # --------------------------------------------------------------- generation
    def _catalog(self) -> WallpaperCatalog:
        return self._catalog_store or WallpaperCatalog()

    def generate(
        self,
        preview: bool = False,
        overrides: dict[str, Any] | None = None,
        log: bool = True,
    ) -> GenerationResult:
        """Generate a wallpaper image without changing the desktop wallpaper.

        Content resolution keeps the legacy CLI semantics. The image is
        cataloged like :meth:`create_wallpaper` output and also exported to the
        history directory or the legacy preview path, which ``path`` points to.
        """
        from src.composition.preferences import CompositionPreferences
        from src.content.service import ContentService

        def emit(message: str) -> None:
            if log:
                print(message)

        emit("🚀 Starting Gen-Wal Pipeline...")
        cfg = self._load_config()
        if overrides:
            for key, value in overrides.items():
                cfg[key] = value
        from src.ai_setup import apply_image_choice, image_source, quote_source, text_source

        apply_image_choice(cfg)

        composition_prefs = CompositionPreferences.from_config(cfg)
        resolution = (
            configured_resolution(cfg)
            or self._detected_display_size(self._resolve_backend(cfg))
            or (1920, 1080)
        )
        width, height = resolution

        emit(f"  ➜ Theme    : {composition_prefs.theme}")
        emit(f"  ➜ Seed     : {cfg.get('seed', 'auto')}")
        emit(f"  ➜ Layout   : {composition_prefs.layout}")
        emit(f"  ➜ Color    : {cfg.get('color_mode', 'balanced')}")
        emit(f"  ➜ Canvas   : {width}×{height}")
        content_sources = [source.provider for source in composition_prefs.enabled_sources]
        emit("  ➜ Providers")
        emit(f"      Image   : {image_source(cfg)}")
        emit(f"      Text    : {text_source(cfg)}")
        emit(f"      Quotes  : {quote_source(cfg)}")
        emit(f"      Content : {', '.join(content_sources) or 'none (a quote is shown)'}")
        emit(f"      Palette : {cfg.get('palette_provider', 'system_theme')}")

        content_document = None
        content_providers: list[str] = []
        if composition_prefs.has_enabled_sources:
            content_service = ContentService(config=cfg)
            from src.seed import generate_daily_seed

            seed_val = generate_daily_seed(
                composition_prefs.theme, cfg.get("seed", "auto")
            )
            emit("📝 Fetching Content...")
            collected = content_service.collect(
                composition_prefs, seed=seed_val
            )
            if collected.items:
                content_document = collected
                content_providers = [
                    source.provider
                    for source in composition_prefs.enabled_sources
                ]
                emit(f"    > Content sources: {', '.join(content_providers)}")
            elif log:
                print(
                    "⚠️  Content sources returned no visible items; "
                    "falling back to the quote provider."
                )

        artifact = render_wallpaper_asset(
            cfg,
            composition_prefs,
            document=content_document,
            content_mode="saved" if content_document else "legacy",
            content_providers=content_providers,
            background={"kind": "generated"},
            resolution=resolution,
            fallback_quote=True,
            emit=emit,
        )

        date_str = datetime.now().strftime("%Y-%m-%d")
        filename = f"{date_str}_{artifact.theme}_{artifact.seed}.jpg"
        if preview:
            output_path = f"/tmp/genwal_preview_{filename}"
        else:
            history_dir = self._history_dir or config.HISTORY_DIR
            os.makedirs(history_dir, exist_ok=True)
            output_path = os.path.join(history_dir, filename)

        # The catalog entry is the canonical record; the legacy history/preview
        # file is a byte-identical export kept for `genwal history` and
        # existing scripts that read those paths.
        entry = self._store_artifact(
            artifact,
            preview=preview,
            extra={"origin": "cli", "legacy_path": output_path},
        )
        shutil.copyfile(entry["image_path"], output_path)
        emit(f"💾 Saved to: {output_path}")
        emit(f"🆔 Wallpaper ID: {entry['id']}")
        result = self._result_from_entry(entry, preview=preview)
        result.path = output_path
        return result

    def catalog_wallpaper_id_for_image(self, path: str | None) -> str:
        """Return the catalog ID for a managed image or a CLI legacy export.

        Legacy history files written before catalog-backed generation have no
        catalog entry and return ``""``.
        """
        if not path:
            return ""
        return self.catalog_wallpaper_ids_for_images([path]).get(str(path), "")

    def catalog_wallpaper_ids_for_images(self, paths) -> dict[str, str]:
        """Batch form of :meth:`catalog_wallpaper_id_for_image` (one catalog scan)."""
        found: dict[str, str] = {}
        pending: dict[str, str] = {}
        for path in paths:
            path = str(path)
            wallpaper_id = self.catalog_wallpaper_id_from_path(path)
            if wallpaper_id:
                found[path] = wallpaper_id
            else:
                pending[os.path.realpath(path)] = path
        if not pending:
            return found
        # Oldest first, so the newest entry for a reused legacy filename wins.
        for entry in self._catalog().list_entries():
            legacy = entry.get("legacy_path")
            if not legacy:
                continue
            original = pending.get(os.path.realpath(str(legacy)))
            if original and os.path.isfile(entry.get("image_path") or ""):
                found[original] = str(entry["id"])
        return found

    # ---------------------------------------------------- catalog-backed create
    def _preferences_for_request(
        self,
        cfg: Mapping[str, Any],
        preferences: Mapping[str, Any] | None = None,
        preset: str | None = None,
    ):
        from src.composition.preferences import CompositionPreferences

        prefs = CompositionPreferences.from_config(cfg)
        updates: dict[str, Any] = {}
        if preferences:
            if not isinstance(preferences, Mapping):
                raise ContentError("Composition preferences must be an object")
            if "composition" in preferences and isinstance(
                preferences.get("composition"), Mapping
            ):
                updates.update(dict(preferences["composition"]))
            else:
                updates.update(dict(preferences))
        if preset is not None:
            updates["preset"] = preset
        if updates:
            prefs = apply_composition_overrides(prefs, updates)
        return prefs

    def _detected_display_size(self, backend) -> tuple[int, int] | None:
        """Native size of the primary display, or None when it can't be read.

        Generated wallpapers match the screen by default; the configured
        ``resolution`` is only the fallback for headless or unsupported setups.
        """
        try:
            display_info, error_code, _message, _capability = (
                self._resolve_backend_display(backend, None)
            )
        except Exception:
            return None
        if error_code or display_info is None:
            return None
        if display_info.width <= 0 or display_info.height <= 0:
            return None
        return (int(display_info.width), int(display_info.height))

    def _resolve_backend_display(self, backend, display):
        """Return (display_info, error_code, message, capability).

        Capability declarations are checked before touching the backend so
        unsupported display access never falls back to a different display.
        """
        if backend is None:
            return None, None, None, ""
        capabilities = self._capabilities(backend)
        if not capabilities.get(CAP_DISPLAY_INFO, False):
            capability = CAP_DISPLAY_INFO
            return (
                None,
                "unsupported_capability",
                self._capability_message(backend, capability),
                capability,
            )
        try:
            if isinstance(display, DisplayInfo):
                display_info = display
            else:
                display_info = backend.find_display(display)
        except BackendCapabilityError as exc:
            return None, exc.code, str(exc), exc.capability
        except BackendError as exc:
            return (
                None,
                getattr(exc, "code", "display_error"),
                str(exc),
                getattr(exc, "capability", ""),
            )
        if display_info is None:
            return None, "display_not_found", "No matching display found.", ""
        if (
            not capabilities.get(CAP_MULTIPLE_DISPLAYS, False)
            and display_info.index != 0
        ):
            capability = CAP_MULTIPLE_DISPLAYS
            return (
                None,
                "unsupported_capability",
                self._capability_message(backend, capability),
                capability,
            )
        return display_info, None, None, ""

    @staticmethod
    def _collect_content(
        cfg: Mapping[str, Any],
        prefs,
        mode: str,
        request: Mapping[str, Any] | None,
        *,
        seed: int | None = None,
    ) -> tuple[ContentDocument | None, list[str]]:
        """Resolve transient or saved content; ``None`` when nothing is saved."""
        from src.content.service import ContentService

        if mode == "transient":
            if not request:
                raise ContentError("transient_content is required for transient mode")
            unknown = sorted(set(request) - {"title", "items", "types"})
            if unknown:
                raise ContentError(
                    f"Unknown transient content field(s): {', '.join(unknown)}"
                )
            document = coerce_content_document(
                title=request.get("title", "") or "",
                items=request.get("items"),
                types=request.get("types"),
            )
            return document, []
        content_service = ContentService(config=dict(cfg))
        if prefs.has_enabled_sources:
            if seed is None:
                from src.seed import generate_daily_seed

                seed = generate_daily_seed(prefs.theme, cfg.get("seed", "auto"))
            document = content_service.collect(prefs, seed=seed)
            if document.items:
                return document, [source.provider for source in prefs.enabled_sources]
            return document, []
        installed = content_service.local_document()
        return (installed if installed.items else None), []

    def _render_request(
        self,
        *,
        transient_content: Mapping[str, Any] | None = None,
        content_mode: str | None = None,
        preset: str | None = None,
        preferences: Mapping[str, Any] | None = None,
        background: Mapping[str, Any] | None = None,
        resolution: Any = None,
        display: Any = None,
        log: bool = False,
    ):
        def emit(message: str) -> None:
            if log:
                print(message)

        cfg = dict(self._load_config())
        request = dict(transient_content or {}) if transient_content else {}
        mode = (content_mode or ("transient" if request else "saved")).strip().lower()
        if mode not in ("saved", "transient"):
            raise ContentError("content_mode must be 'saved' or 'transient'")

        # Allow creation parameters to travel alongside inline content while
        # ensuring transient input never writes to the saved content store.
        if preset is None and request.get("preset") is not None:
            preset = request.pop("preset")
        if preferences is None and isinstance(request.get("preferences"), Mapping):
            preferences = request.pop("preferences")
        if preferences is None and isinstance(request.get("composition"), Mapping):
            preferences = request.pop("composition")
        if background is None and isinstance(request.get("background"), Mapping):
            background = request.pop("background")
        if resolution is None and request.get("resolution") is not None:
            resolution = request.pop("resolution")
        if display is None and request.get("display") is not None:
            display = request.pop("display")

        prefs = self._preferences_for_request(cfg, preferences, preset)
        bg_spec = validate_background_preferences(background)
        if bg_spec.get("image_provider"):
            cfg["image_provider"] = bg_spec["image_provider"]

        backend = self._resolve_backend(cfg)
        preferred = cfg.get("wallpaper_backend", "auto")
        display_info = None
        if display is not None or bg_spec["kind"] == "current_desktop":
            if backend is None:
                if bg_spec["kind"] == "current_desktop":
                    raise BackgroundError(
                        "unsupported_desktop",
                        self._unsupported_message(preferred),
                    )
                raise ContentError(
                    f"Display requested but no wallpaper backend is available: "
                    f"{self._unsupported_message(preferred)}"
                )
            display_info, error_code, error_message, capability = (
                self._resolve_backend_display(backend, display)
            )
            if error_code:
                if capability:
                    raise BackendCapabilityError(
                        backend.id, capability, error_message
                    )
                raise ContentError(error_message)
            if display_info is None:
                raise ContentError("No matching display found for wallpaper creation.")
            cfg_displays = self._fill_display_resolution([display_info], cfg)
            display_info = cfg_displays[0]

        explicit_resolution = normalize_resolution(resolution) if resolution is not None else None
        native_size: tuple[int, int] | None = None
        if display_info is not None and display_info.width > 0 and display_info.height > 0:
            native_size = (display_info.width, display_info.height)
        elif (
            explicit_resolution is None
            and bg_spec["kind"] in ("generated", "image_provider")
            and configured_resolution(cfg) is None
        ):
            native_size = self._detected_display_size(backend)

        content_document, content_providers = self._collect_content(
            cfg, prefs, mode, request
        )

        # --------------------------------------------------------- background
        background_source = None
        original_background: dict[str, Any] = {}
        if bg_spec["kind"] == "current_desktop":
            missing = self._first_missing_capability(
                backend,
                (CAP_READ_CURRENT_WALLPAPER, CAP_RESOLVE_LOCAL_BACKGROUND),
            )
            if missing:
                raise self._capability_error(backend, missing)
            try:
                snapshot = backend.get_snapshot(display_info)
            except BackendCapabilityError as exc:
                raise exc
            background_source, original_background = self._effective_background(
                backend, display_info, snapshot
            )
            bg_spec = {
                "kind": "current_desktop",
                "source": background_source.to_dict(),
                "display_id": display_info.id,
            }
            if not explicit_resolution and background_source.width and background_source.height:
                native_size = (background_source.width, background_source.height)

        artifact = render_wallpaper_asset(
            cfg,
            prefs,
            document=content_document,
            content_mode=mode,
            content_providers=content_providers,
            background=bg_spec,
            background_source=background_source,
            resolution=explicit_resolution,
            native_size=native_size,
            fallback_quote=True,
            emit=emit,
        )
        return artifact, {
            "content_mode": mode,
            "original_background": original_background,
            "display": display_info.to_dict() if display_info else None,
        }

    def _store_artifact(
        self,
        artifact,
        *,
        preview: bool = False,
        original_background: dict[str, Any] | None = None,
        display: dict[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "preview": bool(preview),
            "width": artifact.width,
            "height": artifact.height,
            "seed": artifact.seed,
            "seed_config": artifact.seed_config,
            "theme": artifact.theme,
            "layout": artifact.layout,
            "palette_provider": artifact.palette_provider,
            "image_provider": artifact.image_provider,
            "quote_provider": artifact.quote_provider,
            "color_mode": artifact.color_mode,
            "quote": artifact.quote,
            "content_providers": artifact.content_providers,
            "preset": artifact.preset,
            "composition": artifact.composition,
            "content_mode": artifact.content_mode,
            "content_summary": artifact.content_summary,
            "background": artifact.background,
            "original_background": original_background or {},
            "display": display or {},
            "generation_status": "completed",
            "application_status": "not_applied",
            "content_plan": build_content_plan(artifact),
        }
        refresh_meta = artifact.composition.get("refresh")
        if isinstance(refresh_meta, Mapping):
            metadata["refresh"] = dict(refresh_meta)
        if extra:
            metadata.update(extra)
        # Local file backgrounds are referenced and verified by content hash;
        # anything else (procedural, image providers) cannot be reacquired
        # exactly, so its pre-composition image is stored with the entry.
        snapshot_image = None
        background_path = (artifact.background or {}).get("path")
        if background_path:
            metadata["background_snapshot"] = {
                "kind": "file",
                "path": str(background_path),
                "sha256": file_fingerprint(str(background_path)),
            }
        elif artifact.background_image is not None:
            snapshot_image = artifact.background_image
        return self._catalog().create(
            artifact.image, metadata, background_image=snapshot_image
        )

    @staticmethod
    def _result_from_entry(
        entry: Mapping[str, Any], *, preview: bool | None = None
    ) -> GenerationResult:
        return GenerationResult(
            path=str(entry.get("image_path") or ""),
            preview=bool(entry.get("preview", False)) if preview is None else preview,
            width=int(entry.get("width", 0) or 0),
            height=int(entry.get("height", 0) or 0),
            seed=int(entry.get("seed", 0) or 0),
            seed_config=entry.get("seed_config", "auto"),
            theme=str(entry.get("theme", "minimal")),
            layout=str(entry.get("layout", "minimal")),
            palette_provider=str(entry.get("palette_provider", "system_theme")),
            image_provider=str(entry.get("image_provider", "ai")),
            quote_provider=str(entry.get("quote_provider", "ai")),
            color_mode=str(entry.get("color_mode", "balanced")),
            quote=str(entry.get("quote", "")),
            content_providers=list(entry.get("content_providers") or []),
            preset=str(entry.get("preset", "minimal")),
            composition=dict(entry.get("composition") or {}),
            created_at=str(entry.get("created_at", "")),
            wallpaper_id=str(entry.get("id", "")),
            content_mode=str(entry.get("content_mode", "")),
            content_summary=dict(entry.get("content_summary") or {}),
            background=dict(entry.get("background") or {}),
            generation_status=str(entry.get("generation_status", "completed")),
            application_status=str(entry.get("application_status", "not_applied")),
            refresh_of=str(entry.get("refresh_of", "")),
        )

    def create_wallpaper(
        self,
        *,
        transient_content: Mapping[str, Any] | None = None,
        content_mode: str | None = None,
        preset: str | None = None,
        preferences: Mapping[str, Any] | None = None,
        background: Mapping[str, Any] | None = None,
        resolution: Any = None,
        display: Any = None,
        log: bool = False,
    ) -> GenerationResult:
        """Create and catalog a wallpaper without changing the desktop."""
        artifact, context = self._render_request(
            transient_content=transient_content,
            content_mode=content_mode,
            preset=preset,
            preferences=preferences,
            background=background,
            resolution=resolution,
            display=display,
            log=log,
        )
        entry = self._store_artifact(
            artifact,
            preview=False,
            original_background=context.get("original_background"),
            display=context.get("display"),
        )
        result = self._result_from_entry(entry, preview=False)
        if log:
            print(f"💾 Saved to: {result.path} (id: {result.wallpaper_id})")
        return result

    def preview_wallpaper(
        self,
        *,
        wallpaper_id: str | None = None,
        transient_content: Mapping[str, Any] | None = None,
        content_mode: str | None = None,
        preset: str | None = None,
        preferences: Mapping[str, Any] | None = None,
        background: Mapping[str, Any] | None = None,
        resolution: Any = None,
        display: Any = None,
        log: bool = False,
    ) -> GenerationResult:
        """Preview an existing ID or create a cataloged preview image.

        Preview never touches desktop state or application status.
        """
        if wallpaper_id is not None:
            entry = self._catalog().require(wallpaper_id)
            return self._result_from_entry(entry, preview=True)
        artifact, context = self._render_request(
            transient_content=transient_content,
            content_mode=content_mode,
            preset=preset,
            preferences=preferences,
            background=background,
            resolution=resolution,
            display=display,
            log=log,
        )
        entry = self._store_artifact(
            artifact,
            preview=True,
            original_background=context.get("original_background"),
            display=context.get("display"),
        )
        return self._result_from_entry(entry, preview=True)

    def catalog_wallpaper_id_from_path(self, path: str | None) -> str:
        """Return the catalog ID when *path* is a Gen-Wal managed image."""
        if not path:
            return ""
        try:
            root = os.path.realpath(self._catalog().root)
            candidate = os.path.realpath(str(path))
            if os.path.commonpath([root, candidate]) != root:
                return ""
            relative = os.path.relpath(candidate, root)
            parts = relative.split(os.sep)
            if parts and is_valid_wallpaper_id(parts[0]):
                return parts[0]
        except (OSError, ValueError):
            return ""
        return ""

    def apply_wallpaper_conditional(
        self,
        wallpaper_id: str,
        *,
        expected_fingerprint: str,
        job_id: str = "",
        display=None,
        log: bool = False,
    ) -> ApplyResult:
        """Apply a catalog ID only if the external source is unchanged.

        Used by automation after composing outside the state lock. The source
        fingerprint, job identity and Gen-Wal ownership are rechecked inside the
        lock immediately before applying.
        """
        try:
            entry = self._catalog().require(wallpaper_id)
        except CatalogError as exc:
            return ApplyResult(
                applied=False,
                path="",
                error=exc.code,
                message=exc.message,
                wallpaper_id=wallpaper_id,
            )
        path = entry["image_path"]
        cfg = self._load_config()
        preferred = cfg.get("wallpaper_backend", "auto")
        backend = self._resolve_backend(cfg)
        if backend is None:
            return ApplyResult(
                applied=False,
                path=path,
                backend="unsupported",
                error="unsupported_desktop",
                message=self._unsupported_message(preferred),
                wallpaper_id=wallpaper_id,
            )
        missing = self._first_missing_capability(
            backend,
            (
                CAP_READ_CURRENT_WALLPAPER,
                CAP_APPLY_WALLPAPER,
                CAP_RESTORE_CONFIGURATION,
            ),
        )
        if missing:
            return ApplyResult(
                applied=False,
                path=path,
                backend=backend.id,
                error="unsupported_capability",
                capability=missing,
                message=self._capability_message(backend, missing),
                wallpaper_id=wallpaper_id,
            )
        display_info, error_code, error_message, capability = (
            self._resolve_backend_display(backend, display)
        )
        if error_code or display_info is None:
            return ApplyResult(
                applied=False,
                path=path,
                backend=backend.id,
                error=error_code or "display_not_found",
                capability=capability,
                message=error_message or "No matching display found for wallpaper application.",
                wallpaper_id=wallpaper_id,
            )
        filled = self._fill_display_resolution([display_info], cfg)
        display_info = filled[0]
        store = self._store()
        key = display_key(backend.id, display_info.id)
        try:
            with store.locked():
                try:
                    state = store.load()
                except StateError as exc:
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error="state_error",
                        message=f"Could not read wallpaper state: {exc}",
                        wallpaper_id=wallpaper_id,
                    )
                automation = state.get("automation")
                if job_id and isinstance(automation, dict):
                    pending = automation.get("pending") or {}
                    job = pending.get(key) if isinstance(pending, dict) else None
                    if not isinstance(job, dict) or job.get("id") != job_id:
                        return ApplyResult(
                            applied=False,
                            path=path,
                            backend=backend.id,
                            display_id=display_info.id,
                            display=display_info.to_dict(),
                            error="job_cancelled",
                            message="The pending automation job is no longer current.",
                            wallpaper_id=wallpaper_id,
                        )
                try:
                    snapshot = backend.get_snapshot(display_info)
                    active_path = backend.path_from_snapshot(snapshot)
                except BackendCapabilityError as exc:
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error=exc.code,
                        capability=exc.capability,
                        message=str(exc),
                        wallpaper_id=wallpaper_id,
                    )
                except BackendError as exc:
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error="snapshot_error",
                        message=str(exc),
                        wallpaper_id=wallpaper_id,
                    )
                entry_state = state.get("displays", {}).get(key)
                tracked = (entry_state or {}).get("current", {}).get("path")
                if (
                    _same_path(active_path, tracked)
                    or self.catalog_wallpaper_id_from_path(active_path)
                ):
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error="genwal_active",
                        message=(
                            "A Gen-Wal wallpaper became active before automation "
                            "could apply the candidate."
                        ),
                        wallpaper_id=wallpaper_id,
                    )
                current_source = self._snapshot_source(
                    backend, snapshot, display_info
                )
                if not current_source.supported:
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error=current_source.error or "unsupported_source",
                        message=current_source.message,
                        wallpaper_id=wallpaper_id,
                    )
                if current_source.fingerprint != expected_fingerprint:
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error="source_changed",
                        message=(
                            "The background changed before the composed wallpaper "
                            "could be applied; the candidate was discarded."
                        ),
                        wallpaper_id=wallpaper_id,
                    )
                now = _now_iso()
                original = {
                    "snapshot": snapshot,
                    "captured_at": now,
                    "source_path": active_path,
                    "source": current_source.to_dict(),
                    "fingerprint": current_source.fingerprint,
                    "plugin": current_source.plugin,
                    "provider": current_source.provider,
                }
                try:
                    backend.set_wallpaper(path, display_info)
                except BackendCapabilityError as exc:
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error=exc.code,
                        capability=exc.capability,
                        message=str(exc),
                        wallpaper_id=wallpaper_id,
                    )
                except BackendError as exc:
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error="backend_error",
                        message=str(exc),
                        wallpaper_id=wallpaper_id,
                    )
                state.setdefault("displays", {})[key] = {
                    "backend": backend.id,
                    "display": display_info.to_dict(),
                    "current": {
                        "path": path,
                        "applied_at": now,
                        "wallpaper_id": wallpaper_id,
                        "background": dict(entry.get("background") or {}),
                        "automation_job_id": job_id,
                    },
                    "previous": original,
                    "original_background": original,
                }
                if isinstance(automation, dict):
                    pending = automation.get("pending")
                    if isinstance(pending, dict):
                        pending.pop(key, None)
                    automation.setdefault("completed", {})[key] = {
                        "job_id": job_id,
                        "wallpaper_id": wallpaper_id,
                        "applied_at": now,
                        "source_fingerprint": expected_fingerprint,
                    }
                    observed = automation.setdefault("observed", {})
                    observed[key] = {
                        "genwal_owned": True,
                        "active_path": path,
                        "wallpaper_id": wallpaper_id,
                        "fingerprint": current_source.fingerprint,
                        "observed_at": now,
                    }
                try:
                    store.save(state)
                except (OSError, StateError) as exc:
                    try:
                        backend.restore_snapshot(snapshot, display_info)
                        rolled_back = True
                    except BackendError:
                        rolled_back = False
                    message = f"Could not save wallpaper state: {exc}"
                    if not rolled_back:
                        message += " (wallpaper was applied but could not be rolled back)"
                    return ApplyResult(
                        applied=not rolled_back,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error="state_save_failed",
                        message=message,
                        wallpaper_id=wallpaper_id,
                    )
            try:
                self._catalog().update(
                    wallpaper_id, application_status="applied", applied_at=now
                )
            except (CatalogError, OSError):
                pass
            return ApplyResult(
                applied=True,
                path=path,
                backend=backend.id,
                display_id=display_info.id,
                display=display_info.to_dict(),
                previous_captured=True,
                preserved_previous=False,
                message=f"Wallpaper applied: {path}",
                wallpaper_id=wallpaper_id,
                background=dict(entry.get("background") or {}),
                original_background=original,
            )
        except OSError as exc:
            return ApplyResult(
                applied=False,
                path=path,
                backend=backend.id,
                error="lock_error",
                message=f"Could not lock wallpaper state: {exc}",
                wallpaper_id=wallpaper_id,
            )

    def get_wallpaper(self, wallpaper_id: str) -> dict[str, Any]:
        entry = self._catalog().require(wallpaper_id)
        return dict(entry)

    def list_wallpapers(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        entries = self._catalog().list_entries()
        if limit is not None:
            if limit < 0:
                raise CatalogError("invalid_limit", "limit must not be negative")
            entries = entries[-limit:] if limit else []
        return entries

    def apply_wallpaper(
        self, wallpaper_id: str, display=None, log: bool = False
    ) -> ApplyResult:
        """Apply an already-generated wallpaper by ID without regenerating it."""
        try:
            entry = self._catalog().require(wallpaper_id)
        except CatalogError as exc:
            return ApplyResult(
                applied=False,
                path="",
                error=exc.code,
                message=exc.message,
                wallpaper_id=wallpaper_id,
            )
        result = self.apply_file(
            entry["image_path"],
            display=display,
            log=log,
            wallpaper_id=wallpaper_id,
            background=dict(entry.get("background") or {}),
            original_background=dict(entry.get("original_background") or {}),
        )
        if result.applied:
            try:
                self._catalog().update(
                    wallpaper_id,
                    application_status="applied",
                    applied_at=_now_iso(),
                )
            except (CatalogError, OSError):
                pass
        return result

    def get_wallpaper_preferences(self, *, include_options: bool = False) -> dict[str, Any]:
        """Return saved visual preferences.

        ``include_options`` adds the composition reference (valid values,
        units and per-preset defaults) for clients that edit preferences.
        """
        from src.composition.preferences import CompositionPreferences, composition_reference
        from src.composition.presets import PRESETS, list_presets

        cfg = self._load_config()
        prefs = CompositionPreferences.from_config(cfg)
        fixed_resolution = configured_resolution(cfg)
        bg_prefs = cfg.get("background", {}) if isinstance(cfg.get("background"), Mapping) else {}
        automation = cfg.get("automation", {}) if isinstance(cfg.get("automation"), Mapping) else {}
        result = {
            "composition": prefs.to_dict(),
            "resolution": (
                {"width": fixed_resolution[0], "height": fixed_resolution[1]}
                if fixed_resolution
                else "auto"
            ),
            "background": dict(bg_prefs) or {"kind": "generated"},
            "automation": {
                "enabled": bool(automation.get("enabled", False)),
                "mode": str(automation.get("mode", "configured") or "configured"),
                "delay_minutes": int(automation.get("delay_minutes", 60) or 60),
                "check_interval_minutes": int(
                    automation.get("check_interval_minutes", 15) or 15
                ),
            },
            "presets": list_presets(),
            "preset_details": {
                name: {"label": spec.label}
                for name, spec in PRESETS.items()
            },
        }
        if include_options:
            result["composition_options"] = composition_reference()
        return result

    def reset_wallpaper_preferences(
        self, fields: list[str] | tuple[str, ...] | None = None
    ) -> dict[str, Any]:
        """Reset saved composition values to their preset defaults.

        ``fields`` are composition field names or dotted paths such as
        ``typography.item_size``; ``None`` resets every visual field.
        """
        from src.composition.preferences import CompositionPreferences, reset_composition_paths

        if fields is not None and not isinstance(fields, (list, tuple)):
            raise ContentError("fields must be a list of composition field names")
        reset_composition_paths({}, list(fields or []))

        def mutate(cfg: dict[str, Any]) -> None:
            composition = cfg.get("composition")
            if not isinstance(composition, dict):
                composition = {}
            cfg["composition"] = reset_composition_paths(composition, list(fields or []))
            CompositionPreferences.from_config(cfg)

        mutator = self._config_mutator or config.mutate_config
        mutator(mutate)
        return self.get_wallpaper_preferences()

    def set_wallpaper_preferences(
        self, updates: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Validate and persist background/composition preferences.

        Only whitelisted visual, resolution and background keys are writable;
        content, provider credentials and automation secrets are not exposed.
        """
        from src.composition.preferences import (
            COMPOSITION_FIELDS,
            CompositionPreferences,
            check_composition_fields,
            merge_composition_updates,
        )

        if not isinstance(updates, Mapping):
            raise ContentError("Preferences must be an object")
        raw_updates = dict(updates)
        composition_updates: dict[str, Any] = {}
        nested = raw_updates.pop("composition", None)
        if nested is not None:
            if not isinstance(nested, Mapping):
                raise ContentError("composition must be an object")
            composition_updates.update(dict(nested))
        for key in list(raw_updates):
            if key in COMPOSITION_FIELDS:
                composition_updates[key] = raw_updates.pop(key)
        unknown = sorted(set(raw_updates) - {"resolution", "background"})
        if unknown:
            raise ContentError(f"Unsupported preference field(s): {', '.join(unknown)}")
        check_composition_fields(composition_updates)

        resolution_update = raw_updates.get("resolution")
        if isinstance(resolution_update, str) and resolution_update.strip().lower() == "auto":
            resolution_update = "auto"
        elif resolution_update is not None:
            resolution_update = normalize_resolution(resolution_update)
        background_update = raw_updates.get("background")
        if background_update is not None:
            background_update = validate_background_preferences(background_update)

        def mutate(cfg: dict[str, Any]) -> None:
            if composition_updates:
                composition = cfg.get("composition")
                if not isinstance(composition, dict):
                    composition = {}
                cfg["composition"] = merge_composition_updates(
                    composition, composition_updates
                )
                CompositionPreferences.from_config(cfg)
            if resolution_update == "auto":
                cfg["resolution"] = "auto"
            elif resolution_update is not None:
                current = cfg.get("resolution")
                if not isinstance(current, dict):
                    current = {}
                current = dict(current)
                current["width"], current["height"] = resolution_update
                cfg["resolution"] = current
            if background_update is not None:
                cfg["background"] = background_update

        mutator = self._config_mutator or config.mutate_config
        mutator(mutate)
        return self.get_wallpaper_preferences()

    def list_presets(self) -> list[dict[str, Any]]:
        from src.composition.presets import PRESETS

        return [
            {
                "name": name,
                "label": spec.label,
                "display_family": spec.display_family,
                "body_family": spec.body_family,
                "label_family": spec.label_family,
                "align": spec.align,
                "valign": spec.valign,
                "marker": spec.marker,
                "scrim_style": spec.scrim_style,
                "accent_style": spec.accent_style,
            }
            for name, spec in PRESETS.items()
        ]

    def cleanup_wallpapers(self, *, keep_latest: int | None = None) -> list[str]:
        """Conservatively remove only unreferenced catalog wallpapers."""
        state = default_state()
        try:
            state = self._store().load()
        except StateError:
            # If state is unreadable, do not delete anything.
            return []
        protected_ids: set[str] = set()
        protected_paths: set[str] = set()
        for entry in state.get("displays", {}).values():
            current = entry.get("current") or {}
            if current.get("wallpaper_id"):
                protected_ids.add(str(current["wallpaper_id"]))
            if current.get("path"):
                protected_paths.add(str(current["path"]))
            previous = entry.get("previous") or {}
            if previous.get("source_path"):
                protected_paths.add(str(previous["source_path"]))
                for key in ("wallpaper_id",):
                    if previous.get(key):
                        protected_ids.add(str(previous[key]))
        automation = state.get("automation") or {}
        pending = automation.get("pending") or {}
        for job in pending.values() if isinstance(pending, dict) else []:
            if isinstance(job, dict):
                for key in (
                    "candidate_wallpaper_id",
                    "candidate_path",
                    "template_wallpaper_id",
                ):
                    if job.get(key):
                        if key.endswith("id"):
                            protected_ids.add(str(job[key]))
                        else:
                            protected_paths.add(str(job[key]))
        # Preserve refresh and revision lineage of every protected wallpaper.
        # This keeps the template referenced by an applied wallpaper available
        # for future refreshes, rollback and inspection.
        catalog = self._catalog()
        queue = list(protected_ids)
        seen: set[str] = set()
        while queue:
            candidate_id = queue.pop()
            if candidate_id in seen or not is_valid_wallpaper_id(candidate_id):
                continue
            seen.add(candidate_id)
            try:
                candidate_entry = catalog.get(candidate_id)
            except CatalogError:
                candidate_entry = None
            if not isinstance(candidate_entry, Mapping):
                continue
            for lineage_key in ("refresh_of", "revision_of"):
                parent_id = str(candidate_entry.get(lineage_key) or "")
                if parent_id and parent_id not in protected_ids:
                    protected_ids.add(parent_id)
                    queue.append(parent_id)
        return catalog.cleanup(
            protected_ids=protected_ids,
            protected_paths=protected_paths,
            keep_latest=keep_latest,
        )


    def preview(
        self,
        overrides: dict[str, Any] | None = None,
        log: bool = True,
    ) -> GenerationResult:
        return self.generate(preview=True, overrides=overrides, log=log)

    # --------------------------------------------------------- background APIs
    def _snapshot_source(self, backend, snapshot, display_info):
        """Resolve a snapshot for storage without making it a hard failure."""
        try:
            source = resolve_desktop_snapshot(backend, snapshot, display_info)
        except Exception:
            source = BackgroundSource(
                kind="current_desktop",
                provider=getattr(backend, "id", ""),
                display_id=getattr(display_info, "id", ""),
                snapshot=dict(snapshot) if isinstance(snapshot, dict) else {},
                fingerprint=canonical_snapshot_fingerprint(snapshot),
                supported=False,
                error="snapshot_unresolved",
                message="The wallpaper configuration could not be resolved to a file.",
            )
        return source

    def _source_from_original(self, backend, display_info, original: Mapping[str, Any]):
        snapshot = original.get("snapshot")
        if isinstance(snapshot, dict):
            source = self._snapshot_source(backend, snapshot, display_info)
            if source.supported:
                return source
        saved = original.get("source")
        if isinstance(saved, dict):
            saved_path = saved.get("path")
            if saved_path:
                from src.backgrounds import resolve_local_background

                source = resolve_local_background(
                    saved_path,
                    kind=str(saved.get("kind") or "current_desktop"),
                    provider=str(saved.get("provider") or getattr(backend, "id", "")),
                    snapshot=snapshot if isinstance(snapshot, dict) else saved.get("snapshot"),
                    display_id=getattr(display_info, "id", ""),
                    plugin=saved.get("plugin"),
                    parameters=saved.get("parameters") or {},
                )
                if source.supported:
                    return source
        return self._snapshot_source(
            backend,
            snapshot if isinstance(snapshot, dict) else {},
            display_info,
        )

    def _effective_background(self, backend, display_info, snapshot):
        """Resolve the background to compose over, never a Gen-Wal output.

        If the active wallpaper is already a Gen-Wal output, return the stored
        original background source instead. External changes always become the
        new original source.
        """
        active_path = backend.path_from_snapshot(snapshot)
        state = default_state()
        try:
            state = self._store().load()
        except StateError:
            pass
        key = display_key(backend.id, display_info.id)
        entry = (state.get("displays") or {}).get(key)
        tracked = (entry or {}).get("current", {}).get("path")
        if entry and tracked and _same_path(active_path, tracked):
            original = entry.get("original_background") or entry.get("previous")
            if not isinstance(original, dict) or not original.get("snapshot"):
                raise BackgroundError(
                    "no_original_background",
                    "Gen-Wal's wallpaper is active but no original background "
                    "snapshot is available to compose over.",
                )
            source = self._source_from_original(backend, display_info, original)
            if not source.supported:
                raise BackgroundError(
                    source.error or "unsupported_source",
                    source.message or "The original background cannot be composed over.",
                )
            return source, dict(original)

        source = self._snapshot_source(backend, snapshot, display_info)
        now = _now_iso()
        original = {
            "snapshot": snapshot,
            "source_path": active_path,
            "captured_at": now,
            "source": source.to_dict(),
            "fingerprint": source.fingerprint,
            "plugin": source.plugin,
            "provider": source.provider,
        }
        return source, original

    def get_current_background(self, display=None) -> dict[str, Any]:
        cfg = self._load_config()
        preferred = cfg.get("wallpaper_backend", "auto")
        backend = self._resolve_backend(cfg)
        capabilities = self._capabilities(backend)
        if backend is None:
            return {
                "supported": False,
                "backend": "unsupported",
                "capabilities": capabilities,
                "error": "unsupported_desktop",
                "message": self._unsupported_message(preferred),
                "genwal_owned": False,
                "source": {},
                "active_source": {},
                "snapshot": {},
                "original_background": {},
            }
        missing = self._first_missing_capability(
            backend, (CAP_READ_CURRENT_WALLPAPER,)
        )
        if missing:
            return {
                "supported": False,
                "backend": backend.id,
                "capabilities": capabilities,
                "error": "unsupported_capability",
                "capability": missing,
                "message": self._capability_message(backend, missing),
                "genwal_owned": False,
                "source": {},
                "active_source": {},
                "snapshot": {},
                "original_background": {},
            }
        display_info, error_code, error_message, capability = (
            self._resolve_backend_display(backend, display)
        )
        if error_code or display_info is None:
            return {
                "supported": False,
                "backend": backend.id,
                "capabilities": capabilities,
                "error": error_code or "display_not_found",
                "capability": capability,
                "message": error_message or "No matching display found.",
                "genwal_owned": False,
                "source": {},
                "active_source": {},
                "snapshot": {},
                "original_background": {},
            }
        filled = self._fill_display_resolution([display_info], cfg)
        display_info = filled[0]
        try:
            snapshot = backend.get_snapshot(display_info)
        except BackendCapabilityError as exc:
            return {
                "supported": False,
                "backend": backend.id,
                "capabilities": capabilities,
                "display": display_info.to_dict(),
                "error": exc.code,
                "capability": exc.capability,
                "message": str(exc),
                "genwal_owned": False,
                "source": {},
                "active_source": {},
                "snapshot": {},
                "original_background": {},
            }
        except BackendError as exc:
            return {
                "supported": False,
                "backend": backend.id,
                "capabilities": capabilities,
                "display": display_info.to_dict(),
                "error": "snapshot_error",
                "message": str(exc),
                "genwal_owned": False,
                "source": {},
                "active_source": {},
                "snapshot": {},
                "original_background": {},
            }
        state = default_state()
        try:
            state = self._store().load()
        except StateError:
            pass
        key = display_key(backend.id, display_info.id)
        entry = (state.get("displays") or {}).get(key) or {}
        active_path = backend.path_from_snapshot(snapshot)
        tracked = (entry.get("current") or {}).get("path")
        owned = bool(entry and tracked and _same_path(active_path, tracked))
        active_source = self._snapshot_source(backend, snapshot, display_info)
        original = (
            (entry.get("original_background") or entry.get("previous") or {})
            if owned
            else {}
        )
        if owned and original.get("snapshot"):
            effective = self._source_from_original(backend, display_info, original)
        else:
            effective = active_source
        error = None if effective.supported else (
            effective.error or "unsupported_source"
        )
        payload = {
            "supported": bool(effective.supported or active_source.supported),
            "backend": backend.id,
            "capabilities": capabilities,
            "display": display_info.to_dict(),
            "snapshot": snapshot,
            "source": effective.to_dict(),
            "effective_source": effective.to_dict(),
            "active_source": active_source.to_dict(),
            "active_path": active_path,
            "genwal_owned": owned,
            "tracked_wallpaper_id": (entry.get("current") or {}).get("wallpaper_id", ""),
            "original_background": dict(original) if owned else {},
            "error": error,
            "message": "" if effective.supported else effective.message,
        }
        if error == "unsupported_capability":
            payload["capability"] = CAP_RESOLVE_LOCAL_BACKGROUND
        return payload

    def get_background_source(self, display=None) -> dict[str, Any]:
        return self.get_current_background(display=display)

    def compose_current_wallpaper(
        self,
        *,
        transient_content: Mapping[str, Any] | None = None,
        content_mode: str | None = None,
        preset: str | None = None,
        preferences: Mapping[str, Any] | None = None,
        resolution: Any = None,
        display: Any = None,
        source_wallpaper_id: str | None = None,
        log: bool = False,
    ) -> ComposeResult:
        """Compose content over the current original background without applying.

        With *source_wallpaper_id*, the catalog wallpaper is the template
        instead: its exact background, seed, palette, composition, resolution
        and display are reused and only the content is resolved again.
        """
        if source_wallpaper_id is not None:
            return self._compose_from_template(
                source_wallpaper_id,
                transient_content=transient_content,
                content_mode=content_mode,
                preset=preset,
                preferences=preferences,
                resolution=resolution,
                display=display,
                log=log,
            )
        artifact, context = self._render_request(
            transient_content=transient_content,
            content_mode=content_mode,
            preset=preset,
            preferences=preferences,
            background={"kind": "current_desktop"},
            resolution=resolution,
            display=display,
            log=log,
        )
        original = dict(context.get("original_background") or {})
        entry = self._store_artifact(
            artifact,
            preview=False,
            original_background=original,
            display=context.get("display"),
            extra={"composed_from_current": True},
        )
        result = self._result_from_entry(entry, preview=False)
        return ComposeResult(
            composed=True,
            wallpaper_id=result.wallpaper_id,
            path=result.path,
            width=result.width,
            height=result.height,
            preset=result.preset,
            content_summary=result.content_summary,
            background=result.background,
            original_background=original,
            generation_status=result.generation_status,
            application_status=result.application_status,
            applied=False,
            message=(
                f"Composed wallpaper {result.wallpaper_id} over the current "
                "background; it has not been applied."
            ),
            result=result.to_dict(),
        )

    def _template_background(self, entry: Mapping[str, Any]):
        """Return the exact pre-composition background of a template entry."""
        wallpaper_id = str(entry.get("id", ""))
        description = dict(entry.get("background") or {})
        snapshot = entry.get("background_snapshot")
        snapshot = dict(snapshot) if isinstance(snapshot, Mapping) else {}
        if snapshot.get("kind") == "image":
            path = self._catalog().background_path_for(wallpaper_id)
            if not os.path.isfile(path) or file_fingerprint(path) != snapshot.get("sha256"):
                raise BackgroundError(
                    "source_background_changed",
                    f"The stored background of {wallpaper_id} is missing or modified.",
                )
            with Image.open(path) as image:
                image.load()
                return image.convert("RGB"), description, snapshot
        path = str(description.get("path") or "")
        if not path:
            raise BackgroundError(
                "source_background_unavailable",
                f"{wallpaper_id} predates stored backgrounds and its "
                f"{description.get('kind') or 'generated'} background cannot be "
                "reproduced exactly without regenerating it.",
            )
        if self.catalog_wallpaper_id_from_path(path):
            raise BackgroundError(
                "source_background_unavailable",
                f"{wallpaper_id} references a rendered Gen-Wal image as its "
                "background; it cannot be used as a template.",
            )
        if snapshot.get("kind") == "file":
            unchanged = bool(snapshot.get("sha256")) and (
                file_fingerprint(path) == snapshot["sha256"]
            )
        else:
            recorded = str(description.get("fingerprint") or "")
            source_snapshot = description.get("snapshot") or None
            unchanged = bool(recorded) and (
                source_fingerprint(source_snapshot, path) == recorded
            )
        if not unchanged:
            raise BackgroundError(
                "source_background_changed",
                f"The background file of {wallpaper_id} is missing or has "
                f"changed since it was composed: {path}",
            )
        return load_background_image(path), description, {
            "kind": "file",
            "path": path,
            "sha256": file_fingerprint(path),
        }

    def _compose_from_template(
        self,
        source_wallpaper_id: str,
        *,
        transient_content: Mapping[str, Any] | None,
        content_mode: str | None,
        preset: str | None,
        preferences: Mapping[str, Any] | None,
        resolution: Any,
        display: Any,
        log: bool,
    ) -> ComposeResult:
        conflicting = [
            name
            for name, value in (
                ("preset", preset),
                ("preferences", preferences),
                ("resolution", resolution),
                ("display", display),
            )
            if value is not None
        ]
        if conflicting:
            raise ContentError(
                "source_wallpaper_id reuses the template's composition, "
                f"resolution and display; remove: {', '.join(conflicting)}"
            )
        entry = self._catalog().require(source_wallpaper_id)
        plan = load_content_plan(entry)
        background_image, description, background_ref = self._template_background(entry)
        cfg = dict(self._load_config())

        request = dict(transient_content or {}) if transient_content else {}
        mode = (content_mode or ("transient" if request else "saved")).strip().lower()
        if mode not in ("saved", "transient"):
            raise ContentError("content_mode must be 'saved' or 'transient'")
        context = plan["render_context"]
        document, providers = self._collect_content(
            cfg, plan["composition"], mode, request, seed=int(context["seed"])
        )
        if document is None or not document.items:
            raise ContentError(
                "No content to compose: add saved content or pass transient items."
            )
        content_changed = document.to_dict() != plan["document"].to_dict()

        def emit(message: str) -> None:
            if log:
                print(message)

        artifact = render_wallpaper_asset(
            cfg,
            plan["composition"],
            document=document,
            content_mode=mode,
            content_providers=providers,
            background=description,
            resolution=plan["resolution"],
            fallback_quote=False,
            emit=emit,
            render_context=template_render_context(
                context, replay_layout=not content_changed
            ),
            background_image=background_image,
        )
        replay = artifact.composition.pop("refresh", None)
        replay = replay if isinstance(replay, Mapping) else {}
        revision = {
            "source_wallpaper_id": source_wallpaper_id,
            "content_source": "transient" if mode == "transient" else "saved",
            "content_changed": content_changed,
            "layout_reused": bool(replay.get("layout_reused")),
            "background_preserved": True,
            "background_snapshot": background_ref.get("kind", ""),
            "seed": artifact.seed,
        }
        original = dict(entry.get("original_background") or {})
        stored = self._store_artifact(
            artifact,
            preview=False,
            original_background=original,
            display=dict(entry.get("display") or {}),
            extra={"revision_of": source_wallpaper_id, "revision": revision},
        )
        result = self._result_from_entry(stored, preview=False)
        message = (
            f"Composed wallpaper {result.wallpaper_id} from template "
            f"{source_wallpaper_id}; it has not been applied."
        )
        if log:
            print(message)
        return ComposeResult(
            composed=True,
            wallpaper_id=result.wallpaper_id,
            path=result.path,
            width=result.width,
            height=result.height,
            preset=result.preset,
            content_summary=result.content_summary,
            background=result.background,
            original_background=original,
            generation_status=result.generation_status,
            application_status=result.application_status,
            applied=False,
            message=message,
            result=result.to_dict(),
            source_wallpaper_id=source_wallpaper_id,
            revision=revision,
        )

    def get_content_plan(self, wallpaper_id: str) -> dict[str, Any]:
        """Return the validated versioned content plan for a wallpaper."""
        entry = self._catalog().require(wallpaper_id)
        return load_content_plan(entry)

    def get_content_plan_fingerprint(self, wallpaper_id: str) -> str:
        """Return a stable fingerprint of a wallpaper's validated content plan."""
        entry = self._catalog().require(wallpaper_id)
        plan = load_content_plan(entry)
        return canonical_snapshot_fingerprint(
            {
                "version": plan["version"],
                "document": plan["document"].to_dict(),
                "composition": plan["composition"].to_dict(),
                "resolution": {
                    "width": plan["resolution"][0],
                    "height": plan["resolution"][1],
                },
                "preset": plan["preset"],
                "content_mode": plan["content_mode"],
                "content_providers": list(plan["content_providers"]),
                "render_context": plan["render_context"],
            }
        )

    def refresh_wallpaper(
        self,
        wallpaper_id: str,
        *,
        background: Mapping[str, Any] | None = None,
        display: Any = None,
        reason: str = "manual",
        log: bool = False,
    ) -> RefreshResult:
        """Recompose a wallpaper's exact saved content over a new background.

        The existing catalog entry is never mutated. A new catalog ID is
        created with the saved content plan, palette and resolved layout. The
        result is not applied. By default the new background is the current
        original desktop background.
        """
        entry = self._catalog().require(wallpaper_id)
        plan = load_content_plan(entry)
        cfg = dict(self._load_config())
        if background is None:
            bg_spec = {"kind": "current_desktop"}
        else:
            bg_spec = validate_background_preferences(background)
        refresh_reason = str(reason or "manual").strip() or "manual"

        def emit(message: str) -> None:
            if log:
                print(message)

        backend = self._resolve_backend(cfg)
        preferred = cfg.get("wallpaper_backend", "auto")
        display_selector = display
        if (
            display_selector is None
            and bg_spec["kind"] == "current_desktop"
        ):
            saved_display = entry.get("display")
            if isinstance(saved_display, Mapping):
                saved_id = saved_display.get("id") or saved_display.get("name")
                if saved_id:
                    display_selector = str(saved_id)
        display_info = None
        if display is not None or bg_spec["kind"] == "current_desktop":
            if backend is None:
                if bg_spec["kind"] == "current_desktop":
                    raise BackgroundError(
                        "unsupported_desktop",
                        self._unsupported_message(preferred),
                    )
                raise ContentError(
                    "Display requested but no wallpaper backend is available: "
                    f"{self._unsupported_message(preferred)}"
                )
            display_info, error_code, error_message, capability = (
                self._resolve_backend_display(backend, display_selector)
            )
            if error_code:
                if capability:
                    raise BackendCapabilityError(
                        backend.id, capability, error_message
                    )
                raise ContentError(error_message)
            if display_info is None:
                raise ContentError("No matching display found for wallpaper refresh.")
            display_info = self._fill_display_resolution([display_info], cfg)[0]

        background_source = None
        original_background: dict[str, Any] = {}
        if bg_spec["kind"] == "current_desktop":
            missing = self._first_missing_capability(
                backend,
                (CAP_READ_CURRENT_WALLPAPER, CAP_RESOLVE_LOCAL_BACKGROUND),
            )
            if missing:
                raise self._capability_error(backend, missing)
            snapshot = backend.get_snapshot(display_info)
            background_source, original_background = self._effective_background(
                backend, display_info, snapshot
            )
            bg_spec = {
                "kind": "current_desktop",
                "source": background_source.to_dict(),
                "display_id": display_info.id,
            }

        artifact = render_wallpaper_asset(
            cfg,
            plan["composition"],
            document=plan["document"],
            content_mode=plan["content_mode"],
            content_providers=list(plan["content_providers"]),
            background=bg_spec,
            background_source=background_source,
            resolution=plan["resolution"],
            native_size=None,
            fallback_quote=False,
            emit=emit,
            render_context=plan["render_context"],
        )
        display_payload = (
            display_info.to_dict()
            if display_info is not None
            else dict(entry.get("display") or {})
        )
        stored = self._store_artifact(
            artifact,
            preview=False,
            original_background=original_background,
            display=display_payload,
            extra={
                "refresh_of": wallpaper_id,
                "refresh_reason": refresh_reason,
                "refreshed_from_background": dict(artifact.background or {}),
            },
        )
        result = self._result_from_entry(stored, preview=False)
        adjustments = dict(stored.get("refresh") or {})
        message = (
            f"Refreshed wallpaper {result.wallpaper_id} from {wallpaper_id} "
            "over the new background; it has not been applied."
        )
        if log:
            print(message)
        return RefreshResult(
            refreshed=True,
            wallpaper_id=result.wallpaper_id,
            path=result.path,
            width=result.width,
            height=result.height,
            preset=result.preset,
            content_summary=result.content_summary,
            background=result.background,
            original_background=original_background,
            refresh_of=wallpaper_id,
            generation_status=result.generation_status,
            application_status=result.application_status,
            applied=False,
            adjustments=adjustments,
            message=message,
            result=result.to_dict(),
        )

    # ------------------------------------------------------------------- apply
    def apply(
        self,
        image: str | GenerationResult,
        display=None,
        log: bool = False,
    ) -> ApplyResult:
        if isinstance(image, GenerationResult):
            if image.wallpaper_id and is_valid_wallpaper_id(image.wallpaper_id):
                return self.apply_wallpaper(
                    image.wallpaper_id, display=display, log=log
                )
            path = image.path
        else:
            path = str(image)
        return self.apply_file(path, display=display, log=log)

    def apply_file(
        self,
        image_path: str,
        display=None,
        log: bool = False,
        *,
        wallpaper_id: str = "",
        background: dict[str, Any] | None = None,
        original_background: dict[str, Any] | None = None,
    ) -> ApplyResult:
        path = os.path.abspath(os.path.expanduser(str(image_path)))

        cfg = self._load_config()
        preferred = cfg.get("wallpaper_backend", "auto")
        backend = self._resolve_backend(cfg)
        if backend is None:
            message = self._unsupported_message(preferred)
            if log:
                print(f"⚠️ {message}")
            return ApplyResult(
                applied=False,
                path=path,
                backend="unsupported",
                error="unsupported_desktop",
                message=message,
            )

        missing = self._first_missing_capability(
            backend,
            (
                CAP_READ_CURRENT_WALLPAPER,
                CAP_APPLY_WALLPAPER,
                CAP_RESTORE_CONFIGURATION,
            ),
        )
        if missing:
            message = self._capability_message(backend, missing)
            if log:
                print(f"⚠️ {message}")
            return ApplyResult(
                applied=False,
                path=path,
                backend=backend.id,
                error="unsupported_capability",
                capability=missing,
                message=message,
            )

        display_info, error_code, error_message, capability = (
            self._resolve_backend_display(backend, display)
        )
        if error_code or display_info is None:
            message = error_message or (
                "No matching display found for wallpaper application."
            )
            return ApplyResult(
                applied=False,
                path=path,
                backend=backend.id,
                error=error_code or "display_not_found",
                capability=capability,
                message=message,
            )

        store = self._store()
        try:
            with store.locked():
                try:
                    state = store.load()
                except StateError as exc:
                    message = f"Could not read wallpaper state: {exc}"
                    if log:
                        print(f"❌ {message}")
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error="state_error",
                        message=message,
                    )

                try:
                    snapshot = backend.get_snapshot(display_info)
                    active_path = backend.path_from_snapshot(snapshot)
                except BackendCapabilityError as exc:
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error=exc.code,
                        capability=exc.capability,
                        message=str(exc),
                    )
                except BackendError as exc:
                    message = str(exc)
                    if log:
                        print(f"❌ {message}")
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        error="snapshot_error",
                        message=message,
                    )

                key = display_key(backend.id, display_info.id)
                entry = state.get("displays", {}).get(key)
                tracked = entry.get("current", {}).get("path") if entry else None
                still_genwal = _same_path(active_path, tracked)

                now = _now_iso()
                if still_genwal and entry and (entry.get("previous") or entry.get("original_background")):
                    original = (
                        entry.get("original_background")
                        or entry.get("previous")
                    )
                    previous = entry.get("previous") or original
                    previous_captured = False
                    preserved_previous = True
                else:
                    captured_source = self._snapshot_source(
                        backend, snapshot, display_info
                    )
                    original = {
                        "snapshot": snapshot,
                        "captured_at": now,
                        "source_path": active_path,
                        "source": captured_source.to_dict(),
                        "fingerprint": captured_source.fingerprint,
                        "plugin": captured_source.plugin,
                        "provider": captured_source.provider,
                    }
                    previous = original
                    previous_captured = True
                    preserved_previous = False

                try:
                    backend.set_wallpaper(path, display_info)
                except BackendCapabilityError as exc:
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        previous_captured=False,
                        preserved_previous=preserved_previous,
                        error=exc.code,
                        capability=exc.capability,
                        message=str(exc),
                        wallpaper_id=wallpaper_id,
                        background=dict(background or {}),
                        original_background=dict(original),
                    )
                except BackendError as exc:
                    message = str(exc)
                    if log:
                        print(f"❌ {message}")
                    return ApplyResult(
                        applied=False,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        previous_captured=False,
                        preserved_previous=preserved_previous,
                        error="backend_error",
                        message=message,
                        wallpaper_id=wallpaper_id,
                        background=dict(background or {}),
                        original_background=dict(original),
                    )

                state.setdefault("displays", {})[key] = {
                    "backend": backend.id,
                    "display": display_info.to_dict(),
                    "current": {
                        "path": path,
                        "applied_at": now,
                        "wallpaper_id": wallpaper_id,
                        "background": dict(background or {}),
                    },
                    "previous": original,
                    "original_background": original,
                }
                try:
                    store.save(state)
                except (OSError, StateError) as exc:
                    # Do not leave an untracked wallpaper when state cannot persist.
                    try:
                        backend.restore_snapshot(snapshot, display_info)
                        rolled_back = True
                    except BackendError:
                        rolled_back = False
                    message = f"Could not save wallpaper state: {exc}"
                    if not rolled_back:
                        message += " (wallpaper was applied but could not be rolled back)"
                    if log:
                        print(f"❌ {message}")
                    return ApplyResult(
                        applied=not rolled_back,
                        path=path,
                        backend=backend.id,
                        display_id=display_info.id,
                        display=display_info.to_dict(),
                        previous_captured=False,
                        preserved_previous=preserved_previous,
                        error="state_save_failed",
                        message=message,
                        wallpaper_id=wallpaper_id,
                        background=dict(background or {}),
                        original_background=dict(original),
                    )

            message = f"Wallpaper applied: {path}"
            if log:
                print(f"✅ {message}")
            return ApplyResult(
                applied=True,
                path=path,
                backend=backend.id,
                display_id=display_info.id,
                display=display_info.to_dict(),
                previous_captured=previous_captured,
                preserved_previous=preserved_previous,
                message=message,
                wallpaper_id=wallpaper_id,
                background=dict(background or {}),
                original_background=dict(original),
            )
        except OSError as exc:
            message = f"Could not lock wallpaper state: {exc}"
            return ApplyResult(
                applied=False,
                path=path,
                backend=backend.id,
                error="lock_error",
                message=message,
            )

    # ------------------------------------------------------------------- unset
    def unset(self, display=None, log: bool = False) -> UnsetResult:
        cfg = self._load_config()
        preferred = cfg.get("wallpaper_backend", "auto")
        backend = self._resolve_backend(cfg)
        if backend is None:
            message = self._unsupported_message(preferred)
            if log:
                print(f"⚠️ {message}")
            return UnsetResult(
                restored=False,
                backend="unsupported",
                reason="unsupported_desktop",
                message=message,
            )

        missing = self._first_missing_capability(
            backend, (CAP_READ_CURRENT_WALLPAPER, CAP_RESTORE_CONFIGURATION)
        )
        if missing:
            message = self._capability_message(backend, missing)
            if log:
                print(f"⚠️ {message}")
            return UnsetResult(
                restored=False,
                backend=backend.id,
                reason="unsupported_capability",
                capability=missing,
                message=message,
            )

        store = self._store()
        try:
            with store.locked():
                try:
                    state = store.load()
                except StateError as exc:
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        reason="state_error",
                        message=f"Could not read wallpaper state: {exc}",
                    )

                capabilities = self._capabilities(backend)
                display_info = None
                display_error_code = ""
                display_error_message = ""
                display_capability = ""
                if display is not None:
                    (
                        display_info,
                        display_error_code,
                        display_error_message,
                        display_capability,
                    ) = self._resolve_backend_display(backend, display)
                elif capabilities.get(CAP_DISPLAY_INFO, False):
                    (
                        display_info,
                        display_error_code,
                        display_error_message,
                        display_capability,
                    ) = self._resolve_backend_display(backend, None)
                if display_info is None and display is None:
                    entries = [
                        entry
                        for entry in state.get("displays", {}).values()
                        if entry.get("backend") == backend.id
                    ]
                    if len(entries) == 1:
                        display_info = DisplayInfo.from_dict(entries[0]["display"])
                        if (
                            not capabilities.get(CAP_MULTIPLE_DISPLAYS, False)
                            and display_info.index != 0
                        ):
                            return UnsetResult(
                                restored=False,
                                backend=backend.id,
                                display_id=display_info.id,
                                reason="unsupported_capability",
                                capability=CAP_MULTIPLE_DISPLAYS,
                                message=self._capability_message(
                                    backend, CAP_MULTIPLE_DISPLAYS
                                ),
                            )
                if display_info is None:
                    if display_error_code == "unsupported_capability":
                        return UnsetResult(
                            restored=False,
                            backend=backend.id,
                            reason="unsupported_capability",
                            capability=display_capability,
                            message=display_error_message,
                        )
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        reason=display_error_code or "display_not_found",
                        message=(
                            display_error_message
                            or "No matching display found for wallpaper restore."
                        ),
                    )

                key = display_key(backend.id, display_info.id)
                entry = state.get("displays", {}).get(key)
                if not entry or not entry.get("current"):
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        display_id=display_info.id,
                        reason="no_state",
                        message="No Gen-Wal wallpaper is tracked for this display.",
                    )
                previous = entry.get("previous") or {}
                original = entry.get("original_background") or previous
                snapshot = original.get("snapshot") or previous.get("snapshot")
                if not snapshot:
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        display_id=display_info.id,
                        reason="no_previous_state",
                        message="No previous wallpaper snapshot is available to restore.",
                    )

                try:
                    current_snapshot = backend.get_snapshot(display_info)
                    active_path = backend.path_from_snapshot(current_snapshot)
                except BackendCapabilityError as exc:
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        display_id=display_info.id,
                        reason=exc.code,
                        capability=exc.capability,
                        message=str(exc),
                    )
                except BackendError as exc:
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        display_id=display_info.id,
                        reason="snapshot_error",
                        message=str(exc),
                    )

                tracked_path = entry["current"].get("path")
                if not _same_path(active_path, tracked_path):
                    message = (
                        "Gen-Wal's wallpaper is no longer active; leaving the "
                        "current wallpaper unchanged."
                    )
                    if log:
                        print(f"⚠️ {message}")
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        display_id=display_info.id,
                        reason="wallpaper_changed",
                        message=message,
                    )

                try:
                    backend.restore_snapshot(snapshot, display_info)
                except BackendCapabilityError as exc:
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        display_id=display_info.id,
                        reason=exc.code,
                        capability=exc.capability,
                        message=str(exc),
                    )
                except BackendError as exc:
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        display_id=display_info.id,
                        reason="restore_failed",
                        message=str(exc),
                    )

                del state["displays"][key]
                try:
                    store.save(state)
                except (OSError, StateError) as exc:
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        display_id=display_info.id,
                        reason="state_save_failed",
                        message=(
                            "Previous wallpaper was restored but state could not "
                            f"be updated: {exc}"
                        ),
                    )

            restored_path = original.get("source_path") or previous.get("source_path")
            restored_plugin = str(
                original.get("plugin")
                or (
                    snapshot.get("plugin")
                    if isinstance(snapshot, dict)
                    else ""
                )
                or ""
            )
            message = "Restored previous wallpaper."
            if log:
                print(f"✅ {message}")
            return UnsetResult(
                restored=True,
                restored_path=restored_path,
                backend=backend.id,
                display_id=display_info.id,
                reason="restored",
                message=message,
                restored_snapshot=dict(snapshot) if isinstance(snapshot, dict) else {},
                restored_plugin=restored_plugin,
            )
        except OSError as exc:
            return UnsetResult(
                restored=False,
                backend=backend.id,
                reason="lock_error",
                message=f"Could not lock wallpaper state: {exc}",
            )

    def restore_original_background(self, display=None, log: bool = False) -> UnsetResult:
        """Explicitly restore the complete original wallpaper configuration."""
        result = self.unset(display=display, log=log)
        if result.restored:
            result.message = "Restored the original desktop wallpaper configuration."
        return result

    # ------------------------------------------------------------------ status
    def get_status(self, display=None) -> WallpaperStatus:
        cfg = self._load_config()
        preferred = cfg.get("wallpaper_backend", "auto")
        backend = self._resolve_backend(cfg)
        state_error_message = ""
        state = default_state()
        try:
            state = self._store().load()
        except StateError as exc:
            state_error_message = str(exc)

        if backend is None:
            return WallpaperStatus(
                supported=False,
                backend="unsupported",
                backend_label="Unsupported desktop",
                message=self._unsupported_message(preferred),
                state_version=state.get("version", STATE_VERSION),
                capabilities=unavailable_capabilities(),
            )

        capabilities = self._capabilities(backend)
        displays: list[DisplayInfo] = []
        messages: list[str] = []
        if state_error_message:
            messages.append(state_error_message)
        if capabilities.get(CAP_DISPLAY_INFO, False):
            try:
                displays = self.get_displays(backend=backend, cfg=cfg)
            except BackendCapabilityError as exc:
                messages.append(str(exc))
            except BackendError:
                displays = []
        else:
            messages.append(self._capability_message(backend, CAP_DISPLAY_INFO))

        display_info, error_code, error_message, capability = (
            self._resolve_backend_display(backend, display)
        )
        if error_message:
            messages.append(error_message)
        if display_info is not None:
            filled = self._fill_display_resolution([display_info], cfg)
            display_info = filled[0]

        active_path = None
        if display_info is not None:
            if capabilities.get(CAP_READ_CURRENT_WALLPAPER, False):
                try:
                    active_path = backend.get_active_wallpaper(display_info)
                except BackendCapabilityError as exc:
                    messages.append(str(exc))
                    error_code = error_code or exc.code
                    capability = capability or exc.capability
                except BackendError as exc:
                    messages.append(str(exc))
            else:
                messages.append(
                    self._capability_message(backend, CAP_READ_CURRENT_WALLPAPER)
                )

        core_missing = [
            name
            for name in (
                CAP_READ_CURRENT_WALLPAPER,
                CAP_APPLY_WALLPAPER,
                CAP_RESTORE_CONFIGURATION,
                CAP_DISPLAY_INFO,
            )
            if not capabilities.get(name, False)
        ]
        if core_missing:
            messages.append(
                "Missing backend capabilities: " + ", ".join(core_missing)
            )
        supported = not core_missing and error_code != "unsupported_capability"

        entry = None
        if display_info is not None:
            entry = state.get("displays", {}).get(
                display_key(backend.id, display_info.id)
            )
        tracked_path = entry.get("current", {}).get("path") if entry else None
        previous = entry.get("previous") if entry else None
        previous_path = previous.get("source_path") if previous else None
        return WallpaperStatus(
            supported=supported,
            backend=backend.id,
            backend_label=backend.label,
            display=display_info.to_dict() if display_info else None,
            active_path=active_path,
            tracked_path=tracked_path,
            applied_by_genwal=_same_path(active_path, tracked_path),
            previous_available=bool(previous and previous.get("snapshot")),
            previous_path=previous_path,
            state_version=state.get("version", STATE_VERSION),
            message="; ".join(dict.fromkeys(m for m in messages if m)),
            capabilities=capabilities,
            displays=[d.to_dict() for d in displays],
        )

    def get_current(self, display=None) -> WallpaperStatus:
        return self.get_status(display=display)

    def get_displays(self, backend=None, cfg=None) -> list[DisplayInfo]:
        cfg = cfg if cfg is not None else self._load_config()
        backend = backend if backend is not None else self._resolve_backend(cfg)
        if backend is None:
            return []
        if not self._capabilities(backend).get(CAP_DISPLAY_INFO, False):
            raise self._capability_error(backend, CAP_DISPLAY_INFO)
        try:
            displays = backend.get_displays()
        except BackendCapabilityError:
            raise
        except BackendError:
            return []
        return self._fill_display_resolution(displays, cfg)

    def get_display_info(self, display=None) -> list[dict[str, Any]]:
        cfg = self._load_config()
        backend = self._resolve_backend(cfg)
        if backend is None:
            return []
        displays = self.get_displays(backend=backend, cfg=cfg)
        if display is not None:
            selected, error_code, error_message, capability = (
                self._resolve_backend_display(backend, display)
            )
            if error_code:
                if capability:
                    raise self._capability_error(backend, capability)
                return []
            if selected is None:
                return []
            displays = [d for d in displays if d.id == selected.id] or [selected]
        return [d.to_dict() for d in displays]
