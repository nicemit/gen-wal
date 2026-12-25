"""Application service layer for generation, application and restoration.

Generation/preview never change the desktop wallpaper. Applying captures the
currently active wallpaper snapshot before changing it, and ``unset`` restores
that snapshot only while Gen-Wal's wallpaper is still the active one.
"""
from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime
from typing import Any, Mapping

import src.config as config
from src.desktop import BackendError, DisplayInfo, detect_backend
from src.desktop.unsupported import UnsupportedBackend
from src.services.models import (
    ApplyResult,
    GenerationResult,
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
    ):
        self._explicit_backend = backend
        self._state_store = state_store
        self._history_dir = history_dir
        self._config_loader = config_loader or config.load_config
        self._env = env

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

    def _resolve_display(self, backend, selector) -> DisplayInfo | None:
        if isinstance(selector, DisplayInfo):
            return selector
        return backend.find_display(selector)

    def _fill_display_resolution(self, displays: list[DisplayInfo], cfg: dict[str, Any]):
        resolution = cfg.get("resolution", {}) if isinstance(cfg, dict) else {}
        width = int(resolution.get("width", 0) or 0)
        height = int(resolution.get("height", 0) or 0)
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
    def generate(
        self,
        preview: bool = False,
        overrides: dict[str, Any] | None = None,
        log: bool = True,
    ) -> GenerationResult:
        """Generate a wallpaper image without changing the desktop wallpaper."""
        from src.color.strategies import apply_strategy, compute_color_strategy
        from src.env import collect_env_signals
        from src.providers import auto_register, get_provider
        from src.renderer import apply_grain, apply_vignette
        from src.seed import derive_seed, generate_daily_seed

        def emit(message: str) -> None:
            if log:
                print(message)

        emit("🚀 Starting Gen-Wal Pipeline...")

        # 1. Setup
        cfg = self._load_config()
        if overrides:
            for key, value in overrides.items():
                cfg[key] = value

        from src.composition.preferences import CompositionPreferences

        composition_prefs = CompositionPreferences.from_config(cfg)
        theme_name = composition_prefs.theme
        theme_hints = cfg  # The config IS the theme now

        env = collect_env_signals()
        seed_cfg = cfg.get("seed", "auto")
        base_seed = generate_daily_seed(theme_name, seed_cfg)

        color_seed = derive_seed(base_seed, "color")
        pattern_seed = derive_seed(base_seed, "pattern")

        width = cfg.get("resolution", {}).get("width", 1920)
        height = cfg.get("resolution", {}).get("height", 1080)
        resolution = (width, height)

        # 2. Generation
        auto_register()

        palette_name = cfg.get("palette_provider", "system_theme")
        quote_name = cfg.get("quote_provider", "csv")
        image_name = cfg.get("image_provider", "gradient")
        color_mode = cfg.get("color_mode", "balanced")
        layout_name = composition_prefs.layout

        emit(f"  ➜ Theme    : {theme_name}")
        emit(f"  ➜ Seed     : {base_seed} ({seed_cfg})")
        emit(f"  ➜ Image    : {image_name}")
        emit(f"  ➜ Palette  : {palette_name}")
        emit(f"  ➜ Quotes   : {quote_name}")
        emit(f"  ➜ Layout   : {layout_name}")
        emit(f"  ➜ Color    : {color_mode}")
        emit(f"  ➜ Canvas   : {width}×{height}")

        palette_prov = get_provider('palette', palette_name, cfg)
        image_prov = get_provider('image', image_name, cfg)

        emit("🎨 Generating Palette...")
        base_palette = palette_prov.generate(base_seed, env, theme_hints)

        strategy = compute_color_strategy(color_mode, color_seed)
        emit(f"  ➜ Color Strategy: {strategy}")
        palette = apply_strategy(base_palette, strategy, color_seed)

        # Image providers must see the seeded/transformed palette.
        env['palette'] = palette

        content_providers: list[str] = []
        quote = None
        render_document = None
        render_prefs = composition_prefs
        from src.content.models import ContentDocument, ContentItem
        from src.content.service import ContentService

        content_service = ContentService(config=cfg)
        if composition_prefs.has_enabled_sources:
            emit("📝 Fetching Content...")
            content_document = content_service.collect(
                composition_prefs, seed=base_seed, env=env
            )
            if content_document.items:
                content_providers = [
                    source.provider
                    for source in composition_prefs.enabled_sources
                ]
                quote = "\n".join(item.text for item in content_document.items)
                render_document = content_document
                emit(f"    > Content sources: {', '.join(content_providers)}")
            elif log:
                print(
                    "⚠️  Content sources returned no visible items; "
                    "falling back to the quote provider."
                )
        if quote is None:
            emit("📝 Fetching Quote...")
            quote_prov = get_provider('quote', quote_name, cfg)
            quote = quote_prov.generate(base_seed, env, theme_hints)
            quote_text = str(quote).strip() or "—"
            render_document = ContentDocument(
                title="",
                items=[ContentItem(id="legacy-quote", type="quote", text=quote_text)],
            )
            # Legacy quote text is always rendered regardless of content limits.
            render_prefs = replace(
                composition_prefs, max_items=None, include_done=True
            )
        emit(f'    > "{quote}"')

        emit("🖼️  Generating Image...")
        base_image = image_prov.generate(pattern_seed, env, theme_hints, width, height)

        emit("✨ Applying Post-Processing Enhancements...")
        base_image = apply_vignette(base_image, strength=0.2)
        base_image = apply_grain(base_image, seed=pattern_seed, strength=8)

        # 3. Composition
        from src.composition.engine import render_document as compose_document

        emit(
            f"📐 Composing Layout: {layout_name} "
            f"(preset: {composition_prefs.preset})..."
        )
        composition = compose_document(
            base_image,
            render_document,
            palette,
            render_prefs,
            resolution,
        )
        final_image = composition.image

        # 4. Storage
        date_str = datetime.now().strftime('%Y-%m-%d')
        filename = f"{date_str}_{theme_name}_{base_seed}.jpg"
        if preview:
            output_path = f"/tmp/genwal_preview_{filename}"
        else:
            history_dir = self._history_dir or config.HISTORY_DIR
            os.makedirs(history_dir, exist_ok=True)
            output_path = os.path.join(history_dir, filename)

        final_image.convert("RGB").save(output_path, "JPEG", quality=95)
        emit(f"💾 Saved to: {output_path}")

        return GenerationResult(
            path=output_path,
            preview=preview,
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
            content_providers=content_providers,
            preset=composition_prefs.preset,
            composition=composition.metadata,
            created_at=_now_iso(),
        )

    def preview(
        self,
        overrides: dict[str, Any] | None = None,
        log: bool = True,
    ) -> GenerationResult:
        return self.generate(preview=True, overrides=overrides, log=log)

    # ------------------------------------------------------------------- apply
    def apply(
        self,
        image: str | GenerationResult,
        display=None,
        log: bool = False,
    ) -> ApplyResult:
        path = image.path if isinstance(image, GenerationResult) else str(image)
        return self.apply_file(path, display=display, log=log)

    def apply_file(self, image_path: str, display=None, log: bool = False) -> ApplyResult:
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

        try:
            display_info = self._resolve_display(backend, display)
        except BackendError as exc:
            return ApplyResult(
                applied=False,
                path=path,
                backend=backend.id,
                error="display_error",
                message=str(exc),
            )
        if display_info is None:
            message = "No matching display found for wallpaper application."
            return ApplyResult(
                applied=False,
                path=path,
                backend=backend.id,
                error="display_not_found",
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
                if still_genwal and entry and entry.get("previous"):
                    previous = entry["previous"]
                    previous_captured = False
                    preserved_previous = True
                else:
                    previous = {
                        "snapshot": snapshot,
                        "captured_at": now,
                        "source_path": active_path,
                    }
                    previous_captured = True
                    preserved_previous = False

                try:
                    backend.set_wallpaper(path, display_info)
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
                    )

                state.setdefault("displays", {})[key] = {
                    "backend": backend.id,
                    "display": display_info.to_dict(),
                    "current": {"path": path, "applied_at": now},
                    "previous": previous,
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

                display_info = isinstance(display, DisplayInfo) and display or None
                if display_info is None:
                    try:
                        display_info = backend.find_display(display)
                    except BackendError as exc:
                        return UnsetResult(
                            restored=False,
                            backend=backend.id,
                            reason="display_error",
                            message=str(exc),
                        )
                if display_info is None:
                    entries = [
                        entry
                        for entry in state.get("displays", {}).values()
                        if entry.get("backend") == backend.id
                    ]
                    if len(entries) == 1:
                        display_info = DisplayInfo.from_dict(entries[0]["display"])
                if display_info is None:
                    return UnsetResult(
                        restored=False,
                        backend=backend.id,
                        reason="display_not_found",
                        message="No matching display found for wallpaper restore.",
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
                snapshot = previous.get("snapshot")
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

            restored_path = previous.get("source_path")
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
            )
        except OSError as exc:
            return UnsetResult(
                restored=False,
                backend=backend.id,
                reason="lock_error",
                message=f"Could not lock wallpaper state: {exc}",
            )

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
            )

        displays: list[DisplayInfo] = []
        try:
            displays = self.get_displays(backend=backend, cfg=cfg)
        except BackendError:
            displays = []
        display_info = isinstance(display, DisplayInfo) and display or None
        if display_info is None:
            try:
                display_info = backend.find_display(display)
            except BackendError:
                display_info = None
        if display_info is not None:
            filled = self._fill_display_resolution([display_info], cfg)
            display_info = filled[0]

        active_path = None
        message = state_error_message
        if display_info is not None:
            try:
                active_path = backend.get_active_wallpaper(display_info)
            except BackendError as exc:
                message = str(exc)

        entry = None
        if display_info is not None:
            entry = state.get("displays", {}).get(
                display_key(backend.id, display_info.id)
            )
        tracked_path = entry.get("current", {}).get("path") if entry else None
        previous = entry.get("previous") if entry else None
        previous_path = previous.get("source_path") if previous else None
        return WallpaperStatus(
            supported=True,
            backend=backend.id,
            backend_label=backend.label,
            display=display_info.to_dict() if display_info else None,
            active_path=active_path,
            tracked_path=tracked_path,
            applied_by_genwal=_same_path(active_path, tracked_path),
            previous_available=bool(previous and previous.get("snapshot")),
            previous_path=previous_path,
            state_version=state.get("version", STATE_VERSION),
            message=message,
            displays=[d.to_dict() for d in displays],
        )

    def get_current(self, display=None) -> WallpaperStatus:
        return self.get_status(display=display)

    def get_displays(self, backend=None, cfg=None) -> list[DisplayInfo]:
        cfg = cfg if cfg is not None else self._load_config()
        backend = backend if backend is not None else self._resolve_backend(cfg)
        if backend is None:
            return []
        try:
            displays = backend.get_displays()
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
            selected = self._resolve_display(backend, display)
            if selected is None:
                return []
            displays = [d for d in displays if d.id == selected.id] or [selected]
        return [d.to_dict() for d in displays]
