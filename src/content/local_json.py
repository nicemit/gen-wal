"""Local JSON content storage and its content provider."""
from __future__ import annotations

import json
import os
from typing import Any, Callable

import src.config as config
from src.content.base import ContentProvider, ContentRequest
from src.content.models import (
    ContentDocument,
    ContentError,
    ContentItem,
    filter_document,
    migrate_document,
    normalize_type,
    parse_bool,
    starter_goals_document,
)
from src.content.registry import register_content_provider
from src.services.storage import atomic_write_json, file_lock


class LocalJsonContentStore:
    """Versioned, atomically updated local JSON content storage."""

    def __init__(self, path: str | None = None):
        self._path = path

    @property
    def path(self) -> str:
        if self._path:
            return os.path.abspath(os.path.expanduser(self._path))
        return config.CONTENT_PATH

    @property
    def lock_path(self) -> str:
        return self.path + ".lock"

    def exists(self) -> bool:
        return os.path.exists(self.path)

    def load(self) -> ContentDocument:
        """Load the local document.

        A missing file returns the starter goals document in memory without
        writing it. Writes (adds/updates) persist the starter items together
        with the change.
        """
        if not self.exists():
            return starter_goals_document()
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise ContentError(f"Could not read local content file: {exc}") from exc
        return ContentDocument.from_dict(data)

    def save(self, document: ContentDocument) -> None:
        if not isinstance(document, ContentDocument):
            raise ContentError("Expected a ContentDocument")
        normalized = migrate_document(document.to_dict())
        atomic_write_json(self.path, normalized, indent=2)

    def ensure_initialized(self) -> ContentDocument:
        with self.locked():
            if not self.exists():
                self.save(starter_goals_document())
            return self.load()

    def locked(self):
        return file_lock(self.lock_path)

    def update(self, mutator: Callable[[ContentDocument], Any]) -> Any:
        """Load, mutate and atomically save under a lock."""
        with self.locked():
            document = self.load()
            result = mutator(document)
            self.save(document)
            return result

    def get_item(self, item_id: str) -> ContentItem | None:
        return self.load().get(str(item_id))

    def add_item(
        self,
        text: str,
        type: str = "goal",
        id: str | None = None,
        done: bool = False,
    ) -> ContentItem:
        def _add(document: ContentDocument) -> ContentItem:
            item = ContentItem(
                id=id or "",
                type=type,
                text=text,
                done=parse_bool(done, "done"),
            )
            while document.get(item.id) is not None and not id:
                item = ContentItem(id="", type=type, text=text, done=parse_bool(done, "done"))
            document.add(item)
            return item

        return self.update(_add)

    def update_item(
        self,
        item_id: str,
        *,
        text: str | None = None,
        type: str | None = None,
        done: bool | None = None,
    ) -> ContentItem:
        def _update(document: ContentDocument) -> ContentItem:
            item = document.get(str(item_id))
            if item is None:
                raise ContentError(f"Content item '{item_id}' not found")
            if text is not None:
                cleaned = str(text).strip()
                if not cleaned:
                    raise ContentError("Content item text must not be empty")
                item.text = cleaned
            if type is not None:
                item.type = normalize_type(type)
            if done is not None:
                item.done = parse_bool(done, "done")
            return item

        return self.update(_update)

    def set_done(self, item_id: str, done: bool = True) -> ContentItem:
        return self.update_item(item_id, done=done)

    def remove_item(self, item_id: str) -> ContentItem:
        def _remove(document: ContentDocument) -> ContentItem:
            return document.remove(str(item_id))

        return self.update(_remove)


class LocalJsonContentProvider(ContentProvider):
    """Content provider backed by ``LocalJsonContentStore``."""

    @classmethod
    def name(cls) -> str:
        return "local_json"

    def __init__(self, options=None):
        super().__init__(options)
        self.store = LocalJsonContentStore(self.options.get("file"))

    def fetch(self, request: ContentRequest | None = None) -> ContentDocument:
        request = request or ContentRequest()
        document = self.store.load()
        filtered = filter_document(document, request.query)
        for item in filtered.items:
            if not item.source:
                item.source = self.name()
        return filtered


register_content_provider(LocalJsonContentProvider, origin="builtin")
