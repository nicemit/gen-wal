"""Generic content models.

A ``ContentDocument`` contains only content items. Layout, typography, colors
and other visual preferences live in :mod:`src.composition.preferences`.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

CONTENT_VERSION = 1

# Canonical built-in item types. Arbitrary non-empty type names are accepted so
# custom content does not need a code change; these are the documented defaults.
BUILTIN_CONTENT_TYPES = ("goal", "reminder", "intention", "quote", "custom")


class ContentError(ValueError):
    """Raised when content data is invalid or an operation cannot be completed."""


def normalize_type(value: Any) -> str:
    text = str(value).strip().lower() if value is not None else ""
    if not text:
        raise ContentError("Content item type must not be empty")
    return text


def normalize_types(values: Any) -> tuple[str, ...]:
    """Normalize a single type or iterable of types into a tuple."""
    if values is None:
        return ()
    if isinstance(values, str):
        values = [values]
    return tuple(normalize_type(value) for value in values)


def parse_bool(value: Any, field_name: str = "value") -> bool:
    """Parse a JSON/CLI boolean without treating the string 'false' as True."""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off", ""):
            return False
    raise ContentError(f"Invalid boolean for {field_name}: {value!r}")


@dataclass
class ContentItem:
    """One displayable content item.

    ``done`` is intentionally a simple display-only flag; Gen-Wal does not
    manage task completion, recurrence or productivity workflows.
    """

    id: str
    type: str
    text: str
    done: bool = False
    source: str = ""

    def __post_init__(self) -> None:
        self.id = str(self.id).strip() if self.id is not None else ""
        if not self.id:
            self.id = f"item-{uuid.uuid4().hex[:8]}"
        self.type = normalize_type(self.type)
        self.text = str(self.text).strip() if self.text is not None else ""
        if not self.text:
            raise ContentError("Content item text must not be empty")
        self.done = parse_bool(self.done, "done")
        self.source = str(self.source).strip() if self.source else ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "type": self.type,
            "text": self.text,
            "done": self.done,
        }
        if self.source:
            data["source"] = self.source
        return data

    @classmethod
    def from_dict(cls, data: Any) -> "ContentItem":
        if not isinstance(data, dict):
            raise ContentError("Content item must be a JSON object")
        text = data.get("text")
        if text is None:
            raise ContentError("Content item is missing text")
        return cls(
            id=str(data.get("id", "")),
            type=data.get("type", "custom"),
            text=str(text),
            done=data.get("done", False),
            source=str(data.get("source", "") or ""),
        )


@dataclass
class ContentDocument:
    """A versioned collection of content items with no presentation data."""

    version: int = CONTENT_VERSION
    title: str = ""
    items: list[ContentItem] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.title = str(self.title or "")
        self.items = list(self.items)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CONTENT_VERSION,
            "title": self.title,
            "items": [item.to_dict() for item in self.items],
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ContentDocument":
        normalized = migrate_document(data)
        return cls(
            version=normalized["version"],
            title=normalized["title"],
            items=[ContentItem.from_dict(item) for item in normalized["items"]],
        )

    def get(self, item_id: str) -> ContentItem | None:
        for item in self.items:
            if item.id == item_id:
                return item
        return None

    def add(self, item: ContentItem) -> ContentItem:
        if self.get(item.id) is not None:
            raise ContentError(f"Content item '{item.id}' already exists")
        self.items.append(item)
        return item

    def remove(self, item_id: str) -> ContentItem:
        for index, item in enumerate(self.items):
            if item.id == item_id:
                return self.items.pop(index)
        raise ContentError(f"Content item '{item_id}' not found")

    def items_of_type(self, content_type: str) -> list[ContentItem]:
        wanted = normalize_type(content_type)
        return [item for item in self.items if item.type == wanted]

    def grouped(self) -> dict[str, list[ContentItem]]:
        grouped: dict[str, list[ContentItem]] = {}
        for item in self.items:
            grouped.setdefault(item.type, []).append(item)
        return grouped


@dataclass(frozen=True)
class ContentQuery:
    """Content-only filtering/selection options for fetching a document."""

    types: tuple[str, ...] = ()
    include_done: bool = True
    limit: int | None = None

    def __post_init__(self) -> None:
        normalized = normalize_types(self.types)
        object.__setattr__(self, "types", normalized)
        object.__setattr__(
            self, "include_done", parse_bool(self.include_done, "include_done")
        )
        if self.limit is not None:
            if isinstance(self.limit, bool) or not isinstance(self.limit, int):
                raise ContentError(f"Invalid content limit: {self.limit!r}")
            if self.limit < 0:
                raise ContentError("Content limit must not be negative")


def default_document() -> ContentDocument:
    return ContentDocument(version=CONTENT_VERSION, title="", items=[])


def starter_goals_document() -> ContentDocument:
    """Default local document for a new goals-oriented installation."""
    return ContentDocument(
        version=CONTENT_VERSION,
        title="My Goals",
        items=[
            ContentItem(
                id="starter-1",
                type="goal",
                text="Choose one meaningful task for today",
            ),
            ContentItem(
                id="starter-2",
                type="goal",
                text="Protect time for focused work",
            ),
            ContentItem(
                id="starter-3",
                type="goal",
                text="Take a moment to reflect and reset",
            ),
        ],
    )


def migrate_document(data: Any) -> dict[str, Any]:
    """Validate and normalize a persisted content document to the current schema."""
    if not isinstance(data, dict):
        raise ContentError("Content document is not a JSON object")
    version = data.get("version", CONTENT_VERSION)
    if isinstance(version, bool) or not isinstance(version, int):
        raise ContentError(f"Invalid content document version: {version!r}")
    if version > CONTENT_VERSION:
        raise ContentError(
            f"Content document version {version} is newer than supported version "
            f"{CONTENT_VERSION}"
        )
    if version != CONTENT_VERSION:
        raise ContentError(f"Unsupported content document version: {version!r}")

    raw_items = data.get("items", [])
    if not isinstance(raw_items, list):
        raise ContentError("Content document items must be a list")

    normalized_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw_item in raw_items:
        item = ContentItem.from_dict(raw_item)
        if item.id in seen_ids:
            raise ContentError(f"Duplicate content item id: {item.id}")
        seen_ids.add(item.id)
        normalized_items.append(item.to_dict())

    title = data.get("title", "")
    if title is None:
        title = ""
    if not isinstance(title, str):
        raise ContentError("Content document title must be a string")

    return {
        "version": CONTENT_VERSION,
        "title": title,
        "items": normalized_items,
    }


def filter_document(document: ContentDocument, query: ContentQuery | None = None) -> ContentDocument:
    """Return a copy of *document* filtered by a content-only query."""
    if query is None:
        return ContentDocument(
            version=document.version,
            title=document.title,
            items=[ContentItem.from_dict(item.to_dict()) for item in document.items],
        )
    allowed_types = set(query.types)
    items: list[ContentItem] = []
    for item in document.items:
        if allowed_types and item.type not in allowed_types:
            continue
        if not query.include_done and item.done:
            continue
        if query.limit is not None and len(items) >= query.limit:
            break
        items.append(ContentItem.from_dict(item.to_dict()))
    return ContentDocument(version=document.version, title=document.title, items=items)
