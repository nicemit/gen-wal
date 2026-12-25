"""Wallpaper backend interface, capability model and shared errors."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Mapping

from src.desktop.models import DisplayInfo

CAP_READ_CURRENT_WALLPAPER = "read_current_wallpaper"
CAP_RESOLVE_LOCAL_BACKGROUND = "resolve_local_background"
CAP_APPLY_WALLPAPER = "apply_wallpaper"
CAP_RESTORE_CONFIGURATION = "restore_configuration"
CAP_DISPLAY_INFO = "display_info"
CAP_MULTIPLE_DISPLAYS = "multiple_displays"

CAPABILITY_NAMES = (
    CAP_READ_CURRENT_WALLPAPER,
    CAP_RESOLVE_LOCAL_BACKGROUND,
    CAP_APPLY_WALLPAPER,
    CAP_RESTORE_CONFIGURATION,
    CAP_DISPLAY_INFO,
    CAP_MULTIPLE_DISPLAYS,
)

# Fail-safe defaults: a backend must explicitly declare every capability it
# implements. Undeclared capabilities are reported as unsupported instead of
# being assumed, so no backend silently substitutes an approximation.
DEFAULT_CAPABILITIES: dict[str, bool] = {
    name: False for name in CAPABILITY_NAMES
}


def unavailable_capabilities() -> dict[str, bool]:
    """Return a capability map for an unavailable/unsupported desktop."""
    return {name: False for name in CAPABILITY_NAMES}


class BackendError(RuntimeError):
    """Raised when a desktop wallpaper backend operation fails."""


class BackendCapabilityError(BackendError):
    """Structured error for an explicitly unsupported backend capability."""

    code = "unsupported_capability"

    def __init__(
        self,
        backend: str,
        capability: str,
        message: str | None = None,
    ):
        self.backend = backend
        self.capability = capability
        if not message:
            message = (
                f"Desktop backend '{backend}' does not support capability "
                f"'{capability}'."
            )
        super().__init__(message)


class WallpaperBackend(ABC):
    """Desktop wallpaper integration boundary.

    Backends are responsible only for reading and changing the desktop
    wallpaper and for declaring which operations they support. Recording what
    was active before Gen-Wal, safe restore and persistence live in the
    application service layer.

    Backends explicitly report capabilities via ``CAPABILITIES`` and
    ``get_capabilities()``. Services check those declarations before calling
    backend methods and return structured ``unsupported_capability`` errors
    rather than silently substituting an approximation.
    """

    id: str = "base"
    label: str = "Base"
    CAPABILITIES: Mapping[str, bool] = dict(DEFAULT_CAPABILITIES)

    @classmethod
    @abstractmethod
    def is_available(cls, env: Mapping[str, str] | None = None) -> bool:
        """Return True if this backend can be used in the current session."""

    @classmethod
    def matches_session(cls, env: Mapping[str, str] | None = None) -> bool:
        """Return True when the current desktop session belongs to this backend.

        Session detection is backend-specific so auto-detection never needs
        desktop-name checks outside the backend implementations.
        """
        return cls.is_available(env)

    def get_capabilities(self) -> dict[str, bool]:
        """Return an explicit JSON-serializable capability map."""
        capabilities = dict(DEFAULT_CAPABILITIES)
        declared = getattr(type(self), "CAPABILITIES", None)
        if isinstance(declared, Mapping):
            for name in CAPABILITY_NAMES:
                if name in declared:
                    capabilities[name] = bool(declared[name])
        return capabilities

    def supports(self, capability: str) -> bool:
        return bool(self.get_capabilities().get(capability, False))

    def require_capability(self, capability: str) -> None:
        if not self.supports(capability):
            raise BackendCapabilityError(
                self.id,
                capability,
                f"{self.label} backend does not support capability '{capability}'.",
            )

    @abstractmethod
    def get_displays(self) -> list[DisplayInfo]:
        """Return known displays, primary first."""

    @abstractmethod
    def get_snapshot(self, display: DisplayInfo) -> dict[str, Any]:
        """Capture the current wallpaper configuration for *display*.

        The returned dict is JSON-serializable and understood by
        ``restore_snapshot`` and ``path_from_snapshot``.
        """

    @abstractmethod
    def set_wallpaper(self, image_path: str, display: DisplayInfo) -> None:
        """Apply *image_path* to *display*."""

    @abstractmethod
    def restore_snapshot(self, snapshot: dict[str, Any], display: DisplayInfo) -> None:
        """Restore a snapshot previously returned by ``get_snapshot``."""

    @abstractmethod
    def path_from_snapshot(self, snapshot: dict[str, Any]) -> str | None:
        """Return the active local image path if the snapshot is a plain image.

        Backends whose wallpaper system does not expose a local image file may
        return ``None``. This helper is only an image-path hint; richer
        resolution belongs in ``resolve_background``.
        """

    def get_active_wallpaper(self, display: DisplayInfo) -> str | None:
        return self.path_from_snapshot(self.get_snapshot(display))

    def resolve_background(self, snapshot: dict[str, Any], display: DisplayInfo | None = None):
        """Resolve a snapshot into a structured background source.

        The default implementation supports plain local-image snapshots via
        ``path_from_snapshot`` when the backend declares local-background
        resolution support. Backends with richer or non-image wallpaper
        configurations should override this method.
        """
        if not self.supports(CAP_RESOLVE_LOCAL_BACKGROUND):
            from src.backgrounds.models import BackgroundSource
            from src.backgrounds.resolver import canonical_snapshot_fingerprint

            display_id = getattr(display, "id", "") if display is not None else ""
            return BackgroundSource(
                kind="current_desktop",
                provider=self.id,
                display_id=display_id,
                plugin=(
                    snapshot.get("plugin") if isinstance(snapshot, dict) else None
                ),
                snapshot=dict(snapshot) if isinstance(snapshot, dict) else {},
                fingerprint=canonical_snapshot_fingerprint(snapshot),
                supported=False,
                error="unsupported_capability",
                message=(
                    f"{self.label} backend does not support capability "
                    f"'{CAP_RESOLVE_LOCAL_BACKGROUND}'."
                ),
            )

        from src.backgrounds.resolver import resolve_desktop_fallback

        return resolve_desktop_fallback(self, snapshot, display)

    def primary_display(self) -> DisplayInfo | None:
        displays = self.get_displays()
        if not displays:
            return None
        for display in displays:
            if display.primary:
                return display
        return displays[0]

    def find_display(self, selector: str | int | None) -> DisplayInfo | None:
        displays = self.get_displays()
        if selector is None:
            for display in displays:
                if display.primary:
                    return display
            return displays[0] if displays else None
        if isinstance(selector, int):
            for display in displays:
                if display.index == selector:
                    return display
            return None
        for display in displays:
            if selector in (display.id, display.name) or str(display.index) == selector:
                return display
        return None
