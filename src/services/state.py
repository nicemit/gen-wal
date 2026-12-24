"""Versioned, locked persistence for wallpaper state."""
from __future__ import annotations

import copy
import json
import os
from typing import Any, Callable

import src.config as config
from src.services.storage import atomic_write_json, file_lock

STATE_VERSION = 1


class StateError(RuntimeError):
    """Raised when persisted state cannot be loaded or migrated."""


def default_state() -> dict[str, Any]:
    return {"version": STATE_VERSION, "displays": {}}


def migrate_state(data: Any) -> dict[str, Any]:
    """Validate and migrate persisted state to the current schema version."""
    if not isinstance(data, dict):
        raise StateError("State file is not a JSON object")
    if "version" not in data:
        raise StateError("State file is missing a version")
    version = data.get("version")
    if version == STATE_VERSION:
        displays = data.get("displays")
        if not isinstance(displays, dict):
            raise StateError("State file has an invalid displays map")
        state = copy.deepcopy(data)
        state["version"] = STATE_VERSION
        state["displays"] = displays
        return state
    if isinstance(version, int) and version > STATE_VERSION:
        raise StateError(
            f"State version {version} is newer than supported version {STATE_VERSION}"
        )
    raise StateError(f"Unsupported state version: {version!r}")


def state_path() -> str:
    return config.STATE_PATH


def load_state(path: str | None = None) -> dict[str, Any]:
    path = path or state_path()
    if not os.path.exists(path):
        return default_state()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise StateError(f"Could not read state file: {exc}") from exc
    return migrate_state(data)


def save_state(state: dict[str, Any], path: str | None = None) -> None:
    path = path or state_path()
    normalized = migrate_state(state)
    atomic_write_json(path, normalized, indent=2)


class StateStore:
    """Locked state access; safe to share across processes."""

    def __init__(self, path: str | None = None):
        self._path = path

    @property
    def path(self) -> str:
        return self._path or state_path()

    @property
    def lock_path(self) -> str:
        return self.path + ".lock"

    def load(self) -> dict[str, Any]:
        return load_state(self.path)

    def save(self, state: dict[str, Any]) -> None:
        save_state(state, self.path)

    def locked(self):
        return file_lock(self.lock_path)

    def update(self, mutator: Callable[[dict[str, Any]], Any]) -> Any:
        """Load, mutate and atomically save state under the state lock."""
        with self.locked():
            state = self.load()
            result = mutator(state)
            self.save(state)
            return result


def display_key(backend_id: str, display_id: str) -> str:
    return f"{backend_id}:{display_id}"
