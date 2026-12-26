"""Managed wallpaper catalog with persistent stable IDs.

Wallpapers produced by MCP/service creation are stored under Gen-Wal's XDG
state directory as ``<id>/image.jpg`` plus ``<id>/metadata.json``. Files are
only ever created/updated/deleted inside this managed directory.
"""
from __future__ import annotations

import os
import re
import shutil
import time
import uuid
from datetime import datetime
from typing import Any, Iterable

from PIL import Image

import src.config as config
from src.services.storage import atomic_write_json, file_lock

CATALOG_VERSION = 1
_ID_RE = re.compile(r"^wp_[0-9a-f]{16}$")
_IMAGE_FILE = "image.jpg"
_BACKGROUND_FILE = "background.png"
_METADATA_FILE = "metadata.json"


class CatalogError(ValueError):
    """Raised for invalid catalog IDs or metadata operations."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def wallpapers_root() -> str:
    """Return the managed wallpaper catalog root for the current XDG state."""
    return os.path.join(config.STATE_DIR, "wallpapers")


def is_valid_wallpaper_id(wallpaper_id: str) -> bool:
    return bool(isinstance(wallpaper_id, str) and _ID_RE.match(wallpaper_id))


def new_wallpaper_id() -> str:
    return f"wp_{uuid.uuid4().hex[:16]}"


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _write_atomic(image: Image.Image, path: str, tmp_path: str, fmt: str, **options: Any) -> None:
    try:
        image.save(tmp_path, fmt, **options)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


class WallpaperCatalog:
    """Atomic, locked storage for generated/composed wallpapers."""

    def __init__(self, root: str | None = None):
        self._root = root

    @property
    def root(self) -> str:
        return os.path.abspath(self._root) if self._root else wallpapers_root()

    @property
    def lock_path(self) -> str:
        return os.path.join(self.root, ".catalog.lock")

    def locked(self):
        os.makedirs(self.root, exist_ok=True)
        return file_lock(self.lock_path)

    def _dir_for(self, wallpaper_id: str) -> str:
        if not is_valid_wallpaper_id(wallpaper_id):
            raise CatalogError(
                "invalid_wallpaper_id",
                f"Invalid wallpaper ID: {wallpaper_id!r}",
            )
        directory = os.path.abspath(os.path.join(self.root, wallpaper_id))
        # Defensive containment check in addition to regex validation.
        if os.path.commonpath([self.root, directory]) != self.root:
            raise CatalogError("invalid_wallpaper_id", "Wallpaper ID escapes catalog")
        return directory

    def image_path_for(self, wallpaper_id: str) -> str:
        return os.path.join(self._dir_for(wallpaper_id), _IMAGE_FILE)

    def metadata_path_for(self, wallpaper_id: str) -> str:
        return os.path.join(self._dir_for(wallpaper_id), _METADATA_FILE)

    def background_path_for(self, wallpaper_id: str) -> str:
        return os.path.join(self._dir_for(wallpaper_id), _BACKGROUND_FILE)

    @staticmethod
    def _normalized(entry: dict[str, Any], directory: str) -> dict[str, Any]:
        normalized = dict(entry)
        normalized.setdefault("version", CATALOG_VERSION)
        normalized["image_path"] = os.path.join(directory, _IMAGE_FILE)
        normalized["metadata_path"] = os.path.join(directory, _METADATA_FILE)
        return normalized

    def create(
        self,
        image: Image.Image,
        metadata: dict[str, Any] | None = None,
        *,
        wallpaper_id: str | None = None,
        background_image: Image.Image | None = None,
    ) -> dict[str, Any]:
        """Persist an image and metadata under a new stable wallpaper ID.

        *background_image*, when given, is stored losslessly next to the
        rendered image so the exact background can be reused as a template.
        """
        wallpaper_id = wallpaper_id or new_wallpaper_id()
        directory = self._dir_for(wallpaper_id)
        os.makedirs(directory, exist_ok=True)
        image_path = self.image_path_for(wallpaper_id)
        _write_atomic(
            image.convert("RGB"),
            image_path,
            os.path.join(directory, ".tmp-image.jpg"),
            "JPEG",
            quality=95,
        )
        background_meta: dict[str, Any] | None = None
        if background_image is not None:
            background_path = self.background_path_for(wallpaper_id)
            _write_atomic(
                background_image.convert("RGB"),
                background_path,
                os.path.join(directory, ".tmp-background.png"),
                "PNG",
            )
            from src.backgrounds import file_fingerprint

            background_meta = {
                "kind": "image",
                "file": _BACKGROUND_FILE,
                "sha256": file_fingerprint(background_path),
                "width": int(background_image.width),
                "height": int(background_image.height),
            }

        entry: dict[str, Any] = {
            "version": CATALOG_VERSION,
            "id": wallpaper_id,
            "image_file": _IMAGE_FILE,
            "created_at": _now_iso(),
            "created_ns": time.time_ns(),
            "width": int(image.width),
            "height": int(image.height),
            "format": "JPEG",
        }
        if metadata:
            entry.update(metadata)
        if background_meta is not None:
            entry["background_snapshot"] = background_meta
        entry["id"] = wallpaper_id
        entry["image_path"] = image_path
        with self.locked():
            atomic_write_json(
                self.metadata_path_for(wallpaper_id),
                {k: v for k, v in entry.items() if k != "metadata_path"},
                indent=2,
            )
        return self._normalized(entry, directory)

    def get(self, wallpaper_id: str) -> dict[str, Any] | None:
        directory = self._dir_for(wallpaper_id)
        metadata_path = self.metadata_path_for(wallpaper_id)
        if not os.path.isfile(metadata_path):
            return None
        try:
            import json

            with open(metadata_path, "r", encoding="utf-8") as handle:
                entry = json.load(handle)
        except (OSError, ValueError) as exc:
            raise CatalogError(
                "corrupt_wallpaper_entry",
                f"Could not read wallpaper metadata for '{wallpaper_id}': {exc}",
            ) from exc
        if not isinstance(entry, dict):
            raise CatalogError(
                "corrupt_wallpaper_entry",
                f"Wallpaper metadata for '{wallpaper_id}' is not an object",
            )
        if entry.get("id") not in (None, wallpaper_id):
            raise CatalogError(
                "corrupt_wallpaper_entry",
                f"Wallpaper metadata ID mismatch for '{wallpaper_id}'",
            )
        entry["id"] = wallpaper_id
        entry["image_path"] = self.image_path_for(wallpaper_id)
        return self._normalized(entry, directory)

    def require(self, wallpaper_id: str) -> dict[str, Any]:
        entry = self.get(wallpaper_id)
        if entry is None:
            raise CatalogError(
                "wallpaper_not_found",
                f"Wallpaper '{wallpaper_id}' was not found",
            )
        image_path = entry["image_path"]
        if not os.path.isfile(image_path):
            raise CatalogError(
                "wallpaper_image_missing",
                f"Wallpaper image is missing for '{wallpaper_id}': {image_path}",
            )
        return entry

    def update(self, wallpaper_id: str, **fields: Any) -> dict[str, Any]:
        """Merge fields into a catalog entry under the catalog lock."""
        directory = self._dir_for(wallpaper_id)
        with self.locked():
            entry = self.get(wallpaper_id)
            if entry is None:
                raise CatalogError(
                    "wallpaper_not_found",
                    f"Wallpaper '{wallpaper_id}' was not found",
                )
            persisted = {
                key: value
                for key, value in entry.items()
                if key not in ("image_path", "metadata_path")
            }
            persisted.update(fields)
            persisted["id"] = wallpaper_id
            atomic_write_json(
                self.metadata_path_for(wallpaper_id),
                persisted,
                indent=2,
            )
        return self._normalized(persisted, directory)

    def list_entries(self) -> list[dict[str, Any]]:
        if not os.path.isdir(self.root):
            return []
        entries: list[dict[str, Any]] = []
        for name in sorted(os.listdir(self.root)):
            if not is_valid_wallpaper_id(name):
                continue
            try:
                entry = self.get(name)
            except CatalogError:
                continue
            if entry is not None:
                entries.append(entry)
        entries.sort(
            key=lambda item: (
                int(item.get("created_ns", 0) or 0),
                item.get("created_at", ""),
                item.get("id", ""),
            )
        )
        return entries

    def delete(self, wallpaper_id: str) -> bool:
        directory = self._dir_for(wallpaper_id)
        if not os.path.isdir(directory):
            return False
        with self.locked():
            shutil.rmtree(directory)
        return True

    def cleanup(
        self,
        *,
        protected_ids: Iterable[str] = (),
        protected_paths: Iterable[str] = (),
        keep_latest: int | None = None,
    ) -> list[str]:
        """Conservatively delete only unreferenced managed wallpaper entries.

        Any ID or image path protected by active/restoration state is never
        deleted. Entries created manually/outside this catalog are not touched.
        """
        protected_id_set = {str(item) for item in protected_ids if item}
        protected_path_set = {
            os.path.realpath(str(item)) for item in protected_paths if item
        }
        entries = self.list_entries()
        keep_ids: set[str] = set()
        if keep_latest is not None and keep_latest >= 0:
            for entry in entries[-keep_latest:] if keep_latest else []:
                keep_ids.add(entry["id"])
        removed: list[str] = []
        for entry in entries:
            wallpaper_id = entry["id"]
            image_path = entry.get("image_path")
            if wallpaper_id in protected_id_set or wallpaper_id in keep_ids:
                continue
            if image_path and os.path.realpath(image_path) in protected_path_set:
                continue
            if self.delete(wallpaper_id):
                removed.append(wallpaper_id)
        return removed
