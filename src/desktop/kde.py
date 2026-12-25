"""KDE Plasma 6 wallpaper backend.

Uses Plasma's supported KDE Connect-free DBus API on ``org.kde.plasmashell``:

- ``org.kde.PlasmaShell.wallpaper(uint screen)`` reads the active wallpaper
  plugin and its configuration.
- ``org.kde.PlasmaShell.setWallpaper(QString plugin, a{sv} params, uint screen)``
  applies a wallpaper and updates Plasma's configuration.

Display geometry comes from ``kscreen-doctor -j``. The DBus methods are invoked
through ``busctl``/``gdbus`` so the base install does not need extra Python
packages.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import unquote, urlparse

from src.desktop.base import (
    CAP_APPLY_WALLPAPER,
    CAP_DISPLAY_INFO,
    CAP_MULTIPLE_DISPLAYS,
    CAP_READ_CURRENT_WALLPAPER,
    CAP_RESOLVE_LOCAL_BACKGROUND,
    CAP_RESTORE_CONFIGURATION,
    BackendError,
    WallpaperBackend,
)
from src.desktop.models import DisplayInfo

KDESERVICE = "org.kde.plasmashell"
KDEOBJECT = "/PlasmaShell"
KDEINTERFACE = "org.kde.PlasmaShell"
IMAGE_PLUGIN = "org.kde.image"
IMAGE_FILL_MODE_CROP = 2


def _unwrap_busctl(value: Any) -> Any:
    """Unwrap a busctl --json=short typed value into a plain Python value."""
    if isinstance(value, dict) and "type" in value and "data" in value:
        value_type = value["type"]
        data = value["data"]
        if value_type == "v":
            return _unwrap_busctl(data)
        if value_type.startswith("(") and isinstance(data, list):
            items = [_unwrap_busctl(item) for item in data]
            return items[0] if len(items) == 1 else items
        if value_type.startswith("a") and isinstance(data, list):
            return [_unwrap_busctl(item) for item in data]
        return data
    return value


def _split_top_level(text: str, separator: str = ",") -> list[str]:
    parts: list[str] = []
    start = 0
    depth_angle = depth_brace = depth_bracket = depth_paren = 0
    quote: str | None = None
    escape = False
    for i, ch in enumerate(text):
        if quote:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch == "<":
            depth_angle += 1
        elif ch == ">":
            depth_angle -= 1
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace -= 1
        elif ch == "[":
            depth_bracket += 1
        elif ch == "]":
            depth_bracket -= 1
        elif ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren -= 1
        elif (
            ch == separator
            and depth_angle == 0
            and depth_brace == 0
            and depth_bracket == 0
            and depth_paren == 0
        ):
            parts.append(text[start:i].strip())
            start = i + 1
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_gvariant_scalar(raw: str) -> Any:
    raw = raw.strip()
    if raw.startswith("[Variant("):
        # [Variant(QString): "value"] / [Variant(QStringList): {...}]
        close = raw.rfind("]")
        inner = raw[: close if close != -1 else len(raw)]
        colon = inner.find("):")
        if colon != -1:
            return _parse_gvariant_scalar(inner[colon + 2 :])
        colon = inner.find(":")
        if colon != -1:
            return _parse_gvariant_scalar(inner[colon + 1 :])
    if raw.startswith("[Argument:"):
        close = raw.rfind("]")
        inner = raw[len("[Argument:") : close if close != -1 else len(raw)].strip()
        # e.g. "(u) 4278190080"
        match = re.match(r"^\((\w+)\)\s*(.*)$", inner, re.S)
        if match:
            return _parse_scalar_literal(match.group(2))
    if raw.startswith("[") and raw.endswith("]"):
        return _parse_gvariant_scalar(raw[1:-1])
    return _parse_scalar_literal(raw)


def _parse_scalar_literal(raw: str) -> Any:
    raw = raw.strip().rstrip(",").strip()
    if raw.startswith("<") and raw.endswith(">"):
        inner = raw[1:-1].strip()
        if inner.startswith("(") and inner.endswith(")"):
            items = _split_top_level(inner[1:-1])
            parsed = [_parse_scalar_literal(item) for item in items]
            return parsed[0] if len(parsed) == 1 else parsed
        if inner.startswith("{") and inner.endswith("}"):
            # GVariant array printed as {a, b} in some versions.
            items = _split_top_level(inner[1:-1])
            return [_parse_scalar_literal(item) for item in items if item]
        if inner.startswith("[") and inner.endswith("]"):
            items = _split_top_level(inner[1:-1])
            return [_parse_scalar_literal(item) for item in items if item]
        return _parse_scalar_literal(inner)
    if raw in ("true", "false"):
        return raw == "true"
    if raw.startswith("'") and raw.endswith("'"):
        try:
            return ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            return raw[1:-1].replace("\\'", "'")
    if raw.startswith('"') and raw.endswith('"'):
        try:
            return ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            return raw[1:-1]
    # Typed numeric literals from GVariant text: int32 2, uint32 123, etc.
    match = re.match(r"^(?:u?int(?:16|32|64)|byte|double|float)\s+(.+)$", raw)
    if match:
        raw = match.group(1).strip()
        try:
            return float(raw) if "." in raw else int(raw)
        except ValueError:
            return raw
    if re.match(r"^-?\d+$", raw):
        return int(raw)
    if re.match(r"^-?\d+\.\d+$", raw):
        return float(raw)
    return raw


def parse_gdbus_map(output: str) -> dict[str, Any]:
    """Parse a gdbus ``a{sv}`` reply into a plain dict."""
    text = output.strip()
    if text.startswith("("):
        text = text[1:].strip()
    if text.endswith(",)"):
        text = text[:-2].strip()
    elif text.endswith(")"):
        text = text[:-1].strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise BackendError(f"Unexpected gdbus reply: {output!r}")
    inner = text[start + 1 : end]
    result: dict[str, Any] = {}
    for entry in _split_top_level(inner):
        separator = entry.find(":")
        if separator == -1:
            separator = entry.find("=")
        if separator == -1:
            continue
        raw_key = entry[:separator].strip()
        try:
            key = ast.literal_eval(raw_key)
        except (ValueError, SyntaxError):
            key = raw_key.strip("\"'")
        value_raw = entry[separator + 1 :].strip()
        if value_raw.startswith("<") and value_raw.endswith(">"):
            value = _parse_scalar_literal(value_raw)
        else:
            value = _parse_gvariant_scalar(value_raw)
        result[str(key)] = value
    return result


def _quote_gvariant(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f"'{escaped}'"


def gvariant_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        if value > 2_147_483_647:
            return f"uint32 {value}"
        return f"int32 {value}"
    if isinstance(value, float):
        return f"double {value!r}"
    if isinstance(value, str):
        return _quote_gvariant(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(gvariant_literal(item) for item in value) + "]"
    return _quote_gvariant(str(value))


def params_to_gvariant(params: Mapping[str, Any]) -> str:
    entries = []
    for key, value in params.items():
        entries.append(f"{_quote_gvariant(str(key))}: <{gvariant_literal(value)}>")
    return "{" + ", ".join(entries) + "}"


def _local_path_from_image(image: Any) -> str | None:
    if not isinstance(image, str) or not image:
        return None
    parsed = urlparse(image)
    if parsed.scheme == "file":
        return os.path.abspath(unquote(parsed.path))
    if parsed.scheme and parsed.scheme not in ("",):
        return None
    if image.startswith("/"):
        return os.path.abspath(unquote(image))
    return None


class KdePlasmaBackend(WallpaperBackend):
    id = "kde"
    label = "KDE Plasma"
    CAPABILITIES = {
        CAP_READ_CURRENT_WALLPAPER: True,
        CAP_RESOLVE_LOCAL_BACKGROUND: True,
        CAP_APPLY_WALLPAPER: True,
        CAP_RESTORE_CONFIGURATION: True,
        CAP_DISPLAY_INFO: True,
        CAP_MULTIPLE_DISPLAYS: True,
    }

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        runner: Callable[[list[str]], subprocess.CompletedProcess] | None = None,
        which: Callable[[str], str | None] | None = None,
    ):
        self.env = dict(os.environ if env is None else env)
        self._runner = runner
        self._which = which or shutil.which

    def get_capabilities(self) -> dict[str, bool]:
        capabilities = super().get_capabilities()
        # Without kscreen-doctor only Plasma screen 0 is addressable; do not
        # advertise per-display support that cannot be enumerated or verified.
        capabilities[CAP_MULTIPLE_DISPLAYS] = bool(self._which("kscreen-doctor"))
        return capabilities

    @classmethod
    def matches_session(cls, env: Mapping[str, str] | None = None) -> bool:
        env_map = os.environ if env is None else env
        desktop = env_map.get("XDG_CURRENT_DESKTOP", "").strip()
        if desktop:
            return "KDE" in desktop.upper()
        return (
            env_map.get("KDE_FULL_SESSION", "").lower() in ("true", "1")
            or bool(env_map.get("KDE_SESSION_VERSION"))
        )

    @classmethod
    def is_available(cls, env: Mapping[str, str] | None = None) -> bool:
        env_map = os.environ if env is None else env
        if not cls.matches_session(env_map):
            return False
        # gdbus is required to change the wallpaper via Plasma's DBus API.
        return bool(shutil.which("gdbus"))

    def _run(self, command: list[str]) -> subprocess.CompletedProcess:
        if self._runner is not None:
            result = self._runner(command)
        else:
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise BackendError(f"Failed to run {' '.join(command[:2])}: {exc}") from exc
        return result

    def _query_wallpaper_raw(self, screen: int) -> dict[str, Any]:
        errors: list[str] = []
        if self._which("busctl"):
            command = [
                "busctl",
                "--json=short",
                "--user",
                "call",
                KDESERVICE,
                KDEOBJECT,
                KDEINTERFACE,
                "wallpaper",
                "u",
                str(screen),
            ]
            try:
                result = self._run(command)
                if result.returncode == 0:
                    payload = json.loads(result.stdout)
                    if payload.get("type") == "a{sv}" and payload.get("data"):
                        entries = payload["data"][0]
                        return {str(k): _unwrap_busctl(v) for k, v in entries.items()}
                    raise BackendError("busctl returned an unexpected wallpaper payload")
                errors.append((result.stderr or result.stdout or "busctl failed").strip())
            except (BackendError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                errors.append(str(exc))
        if self._which("gdbus"):
            command = [
                "gdbus",
                "call",
                "--session",
                "--dest",
                KDESERVICE,
                "--object-path",
                KDEOBJECT,
                "--method",
                f"{KDEINTERFACE}.wallpaper",
                str(screen),
            ]
            try:
                result = self._run(command)
                if result.returncode == 0:
                    return parse_gdbus_map(result.stdout)
                errors.append((result.stderr or result.stdout or "gdbus failed").strip())
            except BackendError as exc:
                errors.append(str(exc))
        detail = "; ".join(error for error in errors if error) or "no usable DBus CLI"
        raise BackendError(f"Could not query Plasma wallpaper: {detail}")

    def query_wallpaper(self, screen: int) -> dict[str, Any]:
        self.require_capability(CAP_READ_CURRENT_WALLPAPER)
        return self._query_wallpaper_raw(screen)

    def _set_wallpaper_raw(
        self,
        plugin: str,
        params: Mapping[str, Any],
        screen: int,
    ) -> None:
        if not self._which("gdbus"):
            raise BackendError("gdbus is required to change the KDE Plasma wallpaper")
        command = [
            "gdbus",
            "call",
            "--session",
            "--dest",
            KDESERVICE,
            "--object-path",
            KDEOBJECT,
            "--method",
            f"{KDEINTERFACE}.setWallpaper",
            plugin,
            params_to_gvariant(params),
            str(screen),
        ]
        result = self._run(command)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "gdbus failed").strip()
            raise BackendError(f"Failed to set Plasma wallpaper: {detail}")

    def set_wallpaper_raw(self, plugin: str, params: Mapping[str, Any], screen: int) -> None:
        self._set_wallpaper_raw(plugin, params, screen)

    def get_displays(self) -> list[DisplayInfo]:
        self.require_capability(CAP_DISPLAY_INFO)
        if self._which("kscreen-doctor"):
            try:
                result = self._run(["kscreen-doctor", "-j"])
                if result.returncode == 0:
                    payload = json.loads(result.stdout)
                    displays: list[DisplayInfo] = []
                    outputs = [
                        output
                        for output in payload.get("outputs", [])
                        if output.get("enabled", True) and output.get("connected", True)
                    ]
                    outputs.sort(
                        key=lambda output: (
                            output.get("priority")
                            if output.get("priority") is not None
                            else 10**9,
                            (output.get("pos") or {}).get("x", 0),
                            (output.get("pos") or {}).get("y", 0),
                            str(output.get("name", "")),
                        )
                    )
                    for index, output in enumerate(outputs):
                        size = output.get("size") or {}
                        pos = output.get("pos") or {}
                        name = str(output.get("name") or f"display-{index}")
                        displays.append(
                            DisplayInfo(
                                id=name,
                                index=index,
                                name=name,
                                width=int(size.get("width", 0)),
                                height=int(size.get("height", 0)),
                                x=int(pos.get("x", 0)),
                                y=int(pos.get("y", 0)),
                                scale=float(output.get("scale", 1.0) or 1.0),
                                primary=(index == 0),
                                priority=output.get("priority"),
                            )
                        )
                    if displays:
                        return displays
            except (BackendError, ValueError, TypeError, json.JSONDecodeError):
                pass
        # Applying still works via Plasma screen 0 even if kscreen-doctor is absent.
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

    def get_snapshot(self, display: DisplayInfo) -> dict[str, Any]:
        self.require_capability(CAP_READ_CURRENT_WALLPAPER)
        raw = self._query_wallpaper_raw(display.index)
        plugin = str(raw.get("wallpaperPlugin") or "")
        defaults = {
            key[: -len("Default")]: value
            for key, value in raw.items()
            if key.endswith("Default")
        }
        parameters: dict[str, Any] = {}
        for key, value in raw.items():
            if key in ("wallpaperPlugin",) or key.endswith("Default"):
                continue
            if key in defaults and value == defaults[key]:
                continue
            if key == "Color" and isinstance(value, int):
                value = f"#{value & 0xFFFFFFFF:08x}"
            parameters[key] = value
        return {
            "backend": self.id,
            "display_id": display.id,
            "screen": display.index,
            "plugin": plugin,
            "parameters": parameters,
            # Complete non-plugin config as reported by Plasma. ``parameters``
            # remains the cleaned set used by restore_snapshot for backward
            # compatibility; raw_parameters preserves defaults and unknown
            # future plugin keys alongside the plugin identity.
            "raw_parameters": {
                str(key): value
                for key, value in raw.items()
                if key != "wallpaperPlugin"
            },
        }

    def resolve_background(self, snapshot: dict[str, Any], display: DisplayInfo | None = None):
        if not self.supports(CAP_RESOLVE_LOCAL_BACKGROUND):
            return super().resolve_background(snapshot, display)
        from src.backgrounds.models import BackgroundSource
        from src.backgrounds.resolver import (
            canonical_snapshot_fingerprint,
            resolve_local_background,
        )

        if not isinstance(snapshot, dict):
            return BackgroundSource(
                kind="current_desktop",
                provider=self.id,
                display_id=getattr(display, "id", ""),
                supported=False,
                error="invalid_snapshot",
                message="KDE wallpaper snapshot is invalid.",
            )
        plugin = str(snapshot.get("plugin") or snapshot.get("wallpaper_plugin") or "")
        params = snapshot.get("parameters")
        if params is None:
            params = snapshot.get("params", {})
        if not isinstance(params, dict):
            params = {}
        display_id = getattr(display, "id", "") or str(snapshot.get("display_id") or "")
        common = dict(
            kind="current_desktop",
            provider=self.id,
            display_id=display_id,
            plugin=plugin or None,
            snapshot=snapshot,
        )
        if not plugin:
            return BackgroundSource(
                **common,
                fingerprint=canonical_snapshot_fingerprint(snapshot),
                supported=False,
                error="unsupported_source",
                message="KDE Plasma snapshot does not identify a wallpaper plugin.",
            )
        if plugin != IMAGE_PLUGIN:
            return BackgroundSource(
                **common,
                parameters=dict(params),
                fingerprint=canonical_snapshot_fingerprint(snapshot),
                supported=False,
                error="unsupported_wallpaper_plugin",
                message=(
                    f"KDE Plasma wallpaper plugin '{plugin}' does not expose a "
                    "static local image file. Gen-Wal will not flatten or replace "
                    "dynamic wallpaper plugin configurations."
                ),
            )
        image_value = params.get("Image")
        if not isinstance(image_value, str) or not image_value:
            return BackgroundSource(
                **common,
                parameters=dict(params),
                fingerprint=canonical_snapshot_fingerprint(snapshot),
                supported=False,
                error="unsupported_source",
                message="KDE Plasma org.kde.image wallpaper has no Image parameter.",
            )
        local_path = _local_path_from_image(image_value)
        if local_path is None:
            parsed = urlparse(image_value)
            scheme = parsed.scheme or "non-local"
            return BackgroundSource(
                **common,
                parameters=dict(params),
                fingerprint=canonical_snapshot_fingerprint(snapshot),
                supported=False,
                error="unsupported_remote_source",
                message=(
                    f"KDE Plasma wallpaper image uses unsupported '{scheme}' "
                    "source; only local image files can be used as a background."
                ),
            )
        return resolve_local_background(
            local_path,
            kind="current_desktop",
            provider=self.id,
            snapshot=snapshot,
            display_id=display_id,
            plugin=plugin,
            parameters=dict(params),
        )

    def path_from_snapshot(self, snapshot: dict[str, Any]) -> str | None:
        if not isinstance(snapshot, dict):
            return None
        plugin = snapshot.get("plugin") or snapshot.get("wallpaper_plugin")
        if plugin != IMAGE_PLUGIN:
            return None
        params = snapshot.get("parameters") or snapshot.get("params") or {}
        if not isinstance(params, dict):
            return None
        return _local_path_from_image(params.get("Image"))

    def set_wallpaper(self, image_path: str, display: DisplayInfo) -> None:
        self.require_capability(CAP_APPLY_WALLPAPER)
        path = os.path.abspath(image_path)
        if not os.path.isfile(path):
            raise BackendError(f"Wallpaper image does not exist: {path}")
        image_uri = Path(path).as_uri()
        self._set_wallpaper_raw(
            IMAGE_PLUGIN,
            {"Image": image_uri, "FillMode": IMAGE_FILL_MODE_CROP},
            display.index,
        )

    def restore_snapshot(self, snapshot: dict[str, Any], display: DisplayInfo) -> None:
        self.require_capability(CAP_RESTORE_CONFIGURATION)
        if not isinstance(snapshot, dict):
            raise BackendError("Invalid KDE wallpaper snapshot")
        plugin = snapshot.get("plugin") or snapshot.get("wallpaper_plugin")
        if not plugin:
            raise BackendError("KDE wallpaper snapshot has no plugin")
        params = snapshot.get("parameters")
        if params is None:
            params = snapshot.get("params", {})
        if not isinstance(params, dict):
            raise BackendError("KDE wallpaper snapshot parameters are invalid")
        # Prefer the complete raw Plasma configuration when available so
        # dynamic plugins (for example org.kde.potd) reopen with all original
        # parameters, then overlay the cleaned values for backward compatibility.
        raw_params = snapshot.get("raw_parameters")
        source_params: dict[str, Any] = {}
        if isinstance(raw_params, dict):
            source_params.update(raw_params)
        source_params.update(params)
        cleaned: dict[str, Any] = {}
        for key, value in source_params.items():
            key = str(key)
            if key == "wallpaperPlugin":
                continue
            if key == "Color" and isinstance(value, int):
                value = f"#{value & 0xFFFFFFFF:08x}"
            cleaned[key] = value
        screen = int(snapshot.get("screen", display.index))
        self._set_wallpaper_raw(str(plugin), cleaned, screen)
