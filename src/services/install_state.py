"""Install/upgrade restore snapshot saved by ``install.sh``.

Before the installer changes an existing Gen-Wal installation or creates a new
one, it captures the current desktop wallpaper and the existing Gen-Wal files
into ``$XDG_STATE_HOME/genwal-restore``. ``genwal restore`` swaps that snapshot
back, including the previous release's program files while keeping the shared
virtual environment. The snapshot is a local CLI-only safety net and is
intentionally not exposed through the MCP server.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Mapping

import src.config as config
from src.desktop import BACKENDS, DisplayInfo, detect_backend
from src.desktop.base import (
    CAP_DISPLAY_INFO,
    CAP_READ_CURRENT_WALLPAPER,
    CAP_RESTORE_CONFIGURATION,
)
from src.services.storage import atomic_write_json

RESTORE_VERSION = 1


@dataclass
class RestoreOutcome:
    restored: bool
    message: str
    reason: str = ""
    wallpaper_restored: bool = False
    files_restored: bool = False
    install_restored: bool = False
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def restore_dir() -> str:
    """Directory holding the snapshot made by the installer."""
    configured = getattr(config, "RESTORE_DIR", "")
    if configured:
        return configured
    return os.path.join(config.XDG_STATE_HOME, "genwal-restore")


def _home() -> str:
    return os.path.expanduser("~")


def _dir_targets() -> dict[str, str]:
    return {
        "config": config.CONFIG_DIR,
        "data": os.path.dirname(config.THEMES_DIR),
        "state": config.STATE_DIR,
        "cache": os.path.dirname(config.HISTORY_DIR),
    }


def _file_targets() -> dict[str, str]:
    config_home = os.path.dirname(config.CONFIG_DIR)
    data_home = config.XDG_DATA_HOME
    return {
        "cli": os.path.join(_home(), ".local", "bin", "genwal"),
        "completion": os.path.join(
            data_home, "bash-completion", "completions", "genwal"
        ),
        "service": os.path.join(config_home, "systemd", "user", "gen-wal.service"),
        "timer": os.path.join(config_home, "systemd", "user", "gen-wal.timer"),
    }


def _remove_path(path: str) -> None:
    if not path or not os.path.lexists(path):
        return
    if os.path.islink(path) or not os.path.isdir(path):
        os.unlink(path)
    else:
        shutil.rmtree(path)


def _copy_path(source: str, destination: str) -> None:
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    if os.path.isdir(source) and not os.path.islink(source):
        shutil.copytree(source, destination, symlinks=True)
    else:
        shutil.copy2(source, destination, follow_symlinks=True)


def _replace_path(source: str, destination: str) -> None:
    parent = os.path.dirname(os.path.abspath(destination))
    os.makedirs(parent, exist_ok=True)
    staging = f"{destination}.genwal-restore-{uuid.uuid4().hex[:8]}"
    try:
        _copy_path(source, staging)
        old = f"{destination}.genwal-old-{uuid.uuid4().hex[:8]}"
        if os.path.lexists(destination):
            os.replace(destination, old)
        try:
            os.replace(staging, destination)
        except BaseException:
            if os.path.lexists(old) and not os.path.lexists(destination):
                os.replace(old, destination)
            raise
        else:
            _remove_path(old)
    finally:
        _remove_path(staging)


def _load_existing_config() -> dict[str, Any]:
    path = config.CONFIG_PATH
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _capture_wallpaper(backend=None) -> dict[str, Any]:
    """Capture the current desktop wallpaper configuration per display."""
    preferred = str(_load_existing_config().get("wallpaper_backend") or "auto")
    if backend is None:
        try:
            backend = detect_backend(env=os.environ, preferred=preferred)
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "captured": False,
                "backend": "",
                "reason": "backend_error",
                "message": str(exc),
                "displays": [],
            }
    if backend is None:
        return {
            "captured": False,
            "backend": "",
            "reason": "unsupported_desktop",
            "message": "No supported desktop backend is available in this session.",
            "displays": [],
        }

    capabilities = backend.get_capabilities()
    backend_id = str(getattr(backend, "id", ""))
    if not capabilities.get(CAP_READ_CURRENT_WALLPAPER, False):
        return {
            "captured": False,
            "backend": backend_id,
            "reason": "unsupported_capability",
            "message": "The desktop backend cannot read the current wallpaper.",
            "displays": [],
        }

    displays: list[DisplayInfo] = []
    if capabilities.get(CAP_DISPLAY_INFO, False):
        try:
            displays = list(backend.get_displays())
        except Exception:
            displays = []
    if not displays:
        displays = [
            DisplayInfo(
                id="primary",
                index=0,
                name="primary",
                primary=True,
            )
        ]

    entries: list[dict[str, Any]] = []
    errors: list[str] = []
    for display in displays:
        try:
            snapshot = backend.get_snapshot(display)
        except Exception as exc:
            errors.append(f"{display.id}: {exc}")
            continue
        if not isinstance(snapshot, dict):
            errors.append(f"{display.id}: snapshot is not an object")
            continue
        entries.append(
            {
                "display": display.to_dict(),
                "snapshot": snapshot,
            }
        )
    return {
        "captured": bool(entries),
        "backend": backend_id,
        "reason": "" if entries else "snapshot_failed",
        "message": "; ".join(errors),
        "errors": errors,
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "displays": entries,
    }


def capture_install_state(
    *,
    install_dir: str | None = None,
    include_install: bool = True,
    target_version: str = "",
    previous_version: str = "",
    backend=None,
) -> dict[str, Any]:
    """Save the pre-install wallpaper and Gen-Wal state for ``genwal restore``.

    The snapshot is written atomically to :func:`restore_dir`. An existing
    snapshot is replaced so the command always returns to the state just
    before the most recent installer run.
    """
    root = restore_dir()
    parent = os.path.dirname(os.path.abspath(root))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    token = uuid.uuid4().hex[:10]
    staging = f"{root}.tmp-{token}"
    retired = f"{root}.old-{token}"
    _remove_path(staging)
    os.makedirs(staging, mode=0o700)

    existed: dict[str, bool] = {}
    try:
        for name, path in _dir_targets().items():
            present = os.path.exists(path)
            existed[name] = present
            if present:
                _copy_path(path, os.path.join(staging, "dirs", name))

        for name, path in _file_targets().items():
            present = os.path.lexists(path)
            existed[name] = present
            if present:
                _copy_path(path, os.path.join(staging, "files", name))

        install_absolute = ""
        install_existed = False
        if include_install and install_dir:
            install_absolute = os.path.abspath(install_dir)
            install_existed = os.path.isdir(install_absolute)
            if install_existed:
                # The shared virtual environment is reused by the installer;
                # only the program files are version-specific.
                shutil.copytree(
                    install_absolute,
                    os.path.join(staging, "install"),
                    symlinks=True,
                    ignore=shutil.ignore_patterns("venv", ".previous"),
                )
        existed["install"] = bool(install_existed)

        manifest = {
            "version": RESTORE_VERSION,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "target_version": target_version,
            "previous_version": previous_version,
            "install_managed": bool(include_install and install_dir),
            "install_dir": install_absolute,
            "existed": existed,
            "wallpaper": _capture_wallpaper(backend=backend),
        }
        atomic_write_json(os.path.join(staging, "manifest.json"), manifest, indent=2)

        if os.path.lexists(root):
            _remove_path(retired)
            os.replace(root, retired)
        try:
            os.replace(staging, root)
        except BaseException:
            if os.path.lexists(retired) and not os.path.lexists(root):
                os.replace(retired, root)
            raise
        else:
            _remove_path(retired)
        return manifest
    except BaseException:
        _remove_path(staging)
        raise


def load_manifest() -> dict[str, Any] | None:
    path = os.path.join(restore_dir(), "manifest.json")
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("restore manifest is not a JSON object")
    return data


def _restore_wallpaper(wallpaper: Mapping[str, Any], backend=None) -> tuple[bool, list[str]]:
    if not wallpaper or not wallpaper.get("captured"):
        return False, []
    entries = wallpaper.get("displays") or []
    if not isinstance(entries, list) or not entries:
        return False, []

    errors: list[str] = []
    if backend is None:
        backend_id = str(wallpaper.get("backend") or "")
        backend_cls = BACKENDS.get(backend_id)
        if backend_cls is None:
            return False, [f"Desktop backend '{backend_id}' is not available."]
        try:
            backend = backend_cls(os.environ)
        except Exception as exc:
            return False, [f"Could not initialise desktop backend '{backend_id}': {exc}"]

    capabilities = {}
    try:
        capabilities = backend.get_capabilities()
    except Exception:
        capabilities = {}
    if not capabilities.get(CAP_RESTORE_CONFIGURATION, False):
        return False, [
            "The desktop backend does not support restoring the wallpaper configuration."
        ]

    restored = 0
    for entry in entries:
        if not isinstance(entry, dict):
            errors.append("Invalid wallpaper snapshot entry.")
            continue
        try:
            display = DisplayInfo.from_dict(entry.get("display") or {})
            snapshot = entry.get("snapshot")
            if not isinstance(snapshot, dict):
                raise ValueError("snapshot is not an object")
            backend.restore_snapshot(snapshot, display)
            restored += 1
        except Exception as exc:
            errors.append(str(exc))
    if restored != len(entries):
        return False, errors or ["Restoring the desktop wallpaper failed."]
    return True, []


def _restore_install_dir(backup_install: str, install_dir: str) -> None:
    """Put the previous release files back, keeping the shared ``venv``."""
    if not os.path.isdir(backup_install):
        raise FileNotFoundError("The previous installation snapshot is missing.")
    venv_path = os.path.join(install_dir, "venv")
    venv_hold = ""
    if os.path.isdir(venv_path):
        venv_hold = f"{install_dir}.genwal-venv-{uuid.uuid4().hex[:8]}"
        shutil.move(venv_path, venv_hold)
    try:
        _remove_path(install_dir)
        os.makedirs(os.path.dirname(os.path.abspath(install_dir)), exist_ok=True)
        shutil.copytree(backup_install, install_dir, symlinks=True)
    except BaseException:
        if venv_hold and os.path.isdir(venv_hold) and os.path.isdir(install_dir):
            shutil.move(venv_hold, os.path.join(install_dir, "venv"))
            venv_hold = ""
        raise
    if venv_hold:
        shutil.move(venv_hold, os.path.join(install_dir, "venv"))


def _run_systemctl(arguments: list[str]) -> None:
    try:
        subprocess.run(
            ["systemctl", "--user", *arguments],
            capture_output=True,
            timeout=10,
            check=False,
            cwd="/",
        )
    except (OSError, subprocess.SubprocessError):
        pass


def restore_install_state(*, backend=None, run_commands: bool = True) -> RestoreOutcome:
    """Restore the wallpaper and Gen-Wal files saved by the installer."""
    root = restore_dir()
    try:
        manifest = load_manifest()
    except (OSError, ValueError) as exc:
        return RestoreOutcome(
            restored=False,
            message=f"Could not read the saved restore state: {exc}",
            reason="invalid_backup",
        )
    if manifest is None:
        return RestoreOutcome(
            restored=False,
            message="No saved state is available to restore.",
            reason="no_backup",
        )
    if manifest.get("version") != RESTORE_VERSION:
        return RestoreOutcome(
            restored=False,
            message=(
                f"Unsupported restore snapshot version: {manifest.get('version')!r}"
            ),
            reason="unsupported_version",
        )

    existed = manifest.get("existed") or {}
    errors: list[str] = []
    files_restored = True
    install_restored = False

    # Files first so a restored previous-version wallpaper path exists before
    # the desktop wallpaper is pointed back at it.
    for name, destination in _dir_targets().items():
        should_exist = bool(existed.get(name))
        backup = os.path.join(root, "dirs", name)
        try:
            if should_exist:
                if not os.path.lexists(backup):
                    raise FileNotFoundError(
                        f"saved {name} directory is missing"
                    )
                _replace_path(backup, destination)
            else:
                _remove_path(destination)
        except Exception as exc:
            errors.append(f"{name}: {exc}")
            files_restored = False

    for name, destination in _file_targets().items():
        should_exist = bool(existed.get(name))
        backup = os.path.join(root, "files", name)
        try:
            if should_exist:
                if not os.path.lexists(backup):
                    raise FileNotFoundError(f"saved {name} file is missing")
                _replace_path(backup, destination)
            else:
                _remove_path(destination)
        except Exception as exc:
            errors.append(f"{name}: {exc}")
            files_restored = False

    if run_commands:
        if not existed.get("timer"):
            _run_systemctl(["disable", "--now", "gen-wal.timer"])
        _run_systemctl(["daemon-reload"])
        if existed.get("service") or existed.get("timer"):
            _run_systemctl(["enable", "gen-wal.timer"])

    wallpaper_restored, wallpaper_errors = _restore_wallpaper(
        manifest.get("wallpaper") or {}, backend=backend
    )
    if wallpaper_errors:
        errors.extend(wallpaper_errors)

    if manifest.get("install_managed"):
        install_dir = str(manifest.get("install_dir") or "")
        backup_install = os.path.join(root, "install")
        try:
            if not install_dir:
                raise ValueError("saved installation path is missing")
            if existed.get("install"):
                _restore_install_dir(backup_install, install_dir)
                install_restored = True
            else:
                _remove_path(install_dir)
                install_restored = True
        except Exception as exc:
            errors.append(f"install: {exc}")
            install_restored = False

    if errors:
        detail = "; ".join(errors)
        return RestoreOutcome(
            restored=False,
            message=f"Restore did not complete cleanly: {detail}",
            reason="restore_failed",
            wallpaper_restored=wallpaper_restored,
            files_restored=files_restored,
            install_restored=install_restored,
            errors=errors,
        )

    try:
        _remove_path(root)
    except OSError as exc:
        errors.append(f"cleanup: {exc}")
        return RestoreOutcome(
            restored=False,
            message=(
                "Restored the previous state, but could not remove the saved "
                f"snapshot: {exc}"
            ),
            reason="cleanup_failed",
            wallpaper_restored=wallpaper_restored,
            files_restored=files_restored,
            install_restored=install_restored,
            errors=errors,
        )

    wallpaper = manifest.get("wallpaper") or {}
    if wallpaper_restored:
        message = "Restored the previous wallpaper and Gen-Wal state."
    elif wallpaper.get("captured"):
        message = "Restored the Gen-Wal state; the desktop wallpaper was not restored."
    else:
        message = "Restored the Gen-Wal state; no desktop wallpaper snapshot was recorded."
    return RestoreOutcome(
        restored=True,
        message=message,
        reason="restored",
        wallpaper_restored=wallpaper_restored,
        files_restored=files_restored,
        install_restored=install_restored,
    )


def _main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="genwal-install-state",
        description="Internal installer helper for genwal restore.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    capture = sub.add_parser("capture")
    capture.add_argument("--install-dir", default=None)
    capture.add_argument("--no-install", action="store_true")
    capture.add_argument("--target-version", default="")
    capture.add_argument("--previous-version", default="")
    args = parser.parse_args(argv)

    if args.command == "capture":
        try:
            capture_install_state(
                install_dir=args.install_dir,
                include_install=not args.no_install,
                target_version=args.target_version,
                previous_version=args.previous_version,
            )
        except Exception as exc:
            print(f"Could not save restore state: {exc}", file=sys.stderr)
            return 1
        return 0
    return 2


if __name__ == "__main__":  # pragma: no cover - invoked by install.sh
    raise SystemExit(_main(sys.argv[1:]))
