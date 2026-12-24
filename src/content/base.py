"""Content provider interface and request context."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Mapping

from src.content.models import ContentDocument, ContentQuery


@dataclass
class ContentRequest:
    """Context passed to content providers.

    ``seed`` and ``env`` allow deterministic/selection-aware providers without
    involving layout or rendering configuration. ``options`` carries
    content-source options and ``query`` carries content-only filters.
    """

    seed: int | None = None
    env: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    query: ContentQuery = field(default_factory=ContentQuery)

    @classmethod
    def create(
        cls,
        *,
        seed: int | None = None,
        env: Mapping[str, Any] | None = None,
        options: Mapping[str, Any] | None = None,
        query: ContentQuery | None = None,
    ) -> "ContentRequest":
        return cls(
            seed=seed,
            env=dict(env or {}),
            options=dict(options or {}),
            query=query or ContentQuery(),
        )


class ContentProvider(ABC):
    """A source of content.

    Providers are read-only fetchers. Writable capabilities (such as the local
    JSON store) are exposed through the content service instead of assuming
    every provider can be edited.
    """

    def __init__(self, options: Mapping[str, Any] | None = None):
        self.options = dict(options or {})

    @classmethod
    @abstractmethod
    def name(cls) -> str:
        """Unique provider name used in configuration and the registry."""

    @abstractmethod
    def fetch(self, request: ContentRequest | None = None) -> ContentDocument:
        """Return a ``ContentDocument`` for the requested content."""
