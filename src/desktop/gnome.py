"""GNOME secondary wallpaper backend (gsettings)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Any, Mapping
from urllib.parse import unquote, urlparse

from src.desktop.base import BackendError, WallpaperBackend
from src.desktop.models import DisplayInfo

SCHEMA = "org.gnome.desktop.background"
SNAPSHOT_KEYS = (
    "picture-uri",
    "picture-uri-dark",
    "picture-options",
    "primary-color",
    "secondary-color",
    "color-shading-type",
)


def _strip_gsettings_value(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _path_from_uri(value: str) -> str | None:
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme == "file":
        return os.path.abspath(unquote(parsed.path))
    if value.startswith("/"):
        return os.path.abspath(value)
    return None


class GnomeBackend(WallpaperBackend):
    id = "gnome"
    label = "GNOME"

    def __init__(self, env: Mapping[str, str] | None = None):
        self.env = dict(os.environ if env is None else env)

    @classmethod
    def is_available(cls, env: Mapping[str, str] | None = None) -> bool:
        env_map = os.environ if env is None else env
        desktop = env_map.get("XDG_CURRENT_DESKTOP", "").lower()
        gnome_session = (
            "gnome" in desktop
            or "unity" in desktop
            or "ubuntu" in desktop
        )
        return gnome_session and bool(shutil.which("gsettings"))

    def get_displays(self) -> list[DisplayInfo]:
        displays: list[DisplayInfo] = []
        try:
            result = subprocess.run(
                ["xrandr", "--query"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            output = result.stdout if result.returncode == 0 else ""
            pattern = re.compile(
                r"^(\S+)\s+connected\s+(primary\s+)?(\d+)x(\d+)\+(\d+)\+(\d+)",
                re.MULTILINE,
            )
            parsed = []
            for match in pattern.finditer(output or ""):
                name, primary, width, height, x, y = match.groups()
                parsed.append(
                    (
                        name,
                        bool(primary),
                        int(width),
                        int(height),
                        int(x),
                        int(y),
                    )
                )
            if parsed:
                has_explicit_primary = any(item[1] for item in parsed)
                attached: list[DisplayInfo] = []
                for index, (name, primary, width, height, x, y) in enumerate(parsed):
                    attached.append(
                        DisplayInfo(
                            id=name,
                            index=index,
                            name=name,
                            width=width,
                            height=height,
                            x=x,
                            y=y,
                            primary=primary or (not has_explicit_primary and index == 0),
                        )
                    )
                # Ensure primary is first and indices stay stable.
                attached.sort(key=lambda d: (not d.primary, d.index))
                normalized = []
                for index, display in enumerate(attached):
                    normalized.append(
                        DisplayInfo(
                            id=display.id,
                            index=index,
                            name=display.name,
                            width=display.width,
                            height=display.height,
                            x=display.x,
                            y=display.y,
                            scale=display.scale,
                            primary=display.primary or index == 0,
                        )
                    )
                return normalized
        except (OSError, subprocess.SubprocessError):
            pass
        return [
            DisplayInfo(
                id="primary",
                index=0,
                name="primary",
                width=0,
                height=0,
                primary=True,
            )
        ]

    def _query_setting(self, key: str) -> str | None:
        try:
            output = subprocess.check_output(
                ["gsettings", "get", SCHEMA, key],
                text=True,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return _strip_gsettings_value(output)

    def get_snapshot(self, display: DisplayInfo) -> dict[str, Any]:
        settings: dict[str, str] = {}
        for key in SNAPSHOT_KEYS:
            value = self._query_setting(key)
            if value is not None:
                settings[key] = value
        if not settings:
            raise BackendError("Could not read GNOME wallpaper settings")
        return {
            "backend": self.id,
            "display_id": display.id,
            "schema": SCHEMA,
            "settings": settings,
        }

    def path_from_snapshot(self, snapshot: dict[str, Any]) -> str | None:
        if not isinstance(snapshot, dict):
            return None
        settings = snapshot.get("settings") or {}
        if not isinstance(settings, dict):
            return None
        for key in ("picture-uri", "picture-uri-dark"):
            path = _path_from_uri(str(settings.get(key, "")))
            if path:
                return path
        return None

    def set_wallpaper(self, image_path: str, display: DisplayInfo) -> None:
        path = os.path.abspath(image_path)
        uri = f"file://{path}"
        try:
            subprocess.run(["gsettings", "set", SCHEMA, "picture-options", "zoom"], check=True)
            subprocess.run(["gsettings", "set", SCHEMA, "picture-uri", uri], check=True)
            subprocess.run(["gsettings", "set", SCHEMA, "picture-uri-dark", uri], check=True)
        except (OSError, subprocess.SubprocessError) as exc:
            raise BackendError(f"Failed to set GNOME wallpaper: {exc}") from exc

    def restore_snapshot(self, snapshot: dict[str, Any], display: DisplayInfo) -> None:
        if not isinstance(snapshot, dict):
            raise BackendError("Invalid GNOME wallpaper snapshot")
        settings = snapshot.get("settings")
        if not isinstance(settings, dict) or not settings:
            raise BackendError("GNOME wallpaper snapshot has no settings")
        schema = snapshot.get("schema", SCHEMA)
        try:
            for key, value in settings.items():
                subprocess.run(
                    ["gsettings", "set", schema, key, str(value)],
                    check=True,
                )
        except (OSError, subprocess.SubprocessError) as exc:
            raise BackendError(f"Failed to restore GNOME wallpaper: {exc}") from exc
