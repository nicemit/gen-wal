"""Composable content service shared by CLI, pipeline and future MCP/GUI."""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from src.composition.preferences import (
    CompositionPreferences,
    ContentSourcePreference,
)
from src.content.base import ContentRequest
from src.content.local_json import LocalJsonContentStore
from src.content.models import (
    CONTENT_VERSION,
    ContentDocument,
    ContentError,
    ContentItem,
    ContentQuery,
    filter_document,
)
from src.content.registry import (
    auto_register_content_providers,
    get_content_provider,
    list_content_providers,
)


class ContentService:
    """Application service for resolving and editing content.

    - ``collect`` / ``get_document`` combine any number of configured content
      sources into one ``ContentDocument``.
    - ``list_items``, ``get_item``, ``add_item``, ``update_item``, ``set_done``
      and ``remove_item`` operate on the writable local JSON provider in
      Phase 2.
    """

    def __init__(
        self,
        config: Mapping[str, Any] | None = None,
        store: LocalJsonContentStore | None = None,
    ):
        self._config = dict(config or {})
        self._store = store
        auto_register_content_providers()

    @property
    def store(self) -> LocalJsonContentStore:
        if self._store is not None:
            return self._store
        content_cfg = self._config.get("content", {})
        if isinstance(content_cfg, Mapping):
            local_cfg = content_cfg.get("local_json", {})
            if isinstance(local_cfg, Mapping) and local_cfg.get("file"):
                return LocalJsonContentStore(local_cfg.get("file"))
        return LocalJsonContentStore()

    def preferences(self) -> CompositionPreferences:
        return CompositionPreferences.from_config(self._config)

    def has_configured_sources(self) -> bool:
        return self.preferences().has_enabled_sources

    def list_providers(self) -> dict[str, dict[str, Any]]:
        return list_content_providers()

    def _provider_options(self, source: ContentSourcePreference) -> dict[str, Any]:
        content_cfg = self._config.get("content", {})
        provider_cfg: Any = {}
        if isinstance(content_cfg, Mapping):
            provider_cfg = content_cfg.get(source.provider, {})
        options: dict[str, Any] = {}
        if isinstance(provider_cfg, Mapping):
            options.update(provider_cfg)
        options.update(source.options)
        return options

    def collect(
        self,
        sources: list[ContentSourcePreference] | CompositionPreferences | None = None,
        query: ContentQuery | None = None,
        *,
        seed: int | None = None,
        env: Mapping[str, Any] | None = None,
        options: Mapping[str, Any] | None = None,
    ) -> ContentDocument:
        """Fetch and combine content from all enabled sources in order."""
        auto_register_content_providers()
        prefs = self.preferences()
        if isinstance(sources, CompositionPreferences):
            prefs = sources
            source_list = prefs.sources
        elif sources is not None:
            source_list = [
                source
                if isinstance(source, ContentSourcePreference)
                else ContentSourcePreference.from_dict(source)
                for source in sources
            ]
        else:
            source_list = prefs.sources

        base_query = (
            query
            if query is not None
            else ContentQuery(
                include_done=prefs.include_done,
                limit=prefs.max_items,
            )
        )
        base_env = dict(env or {})
        base_options = dict(options or {})

        combined_items: list[ContentItem] = []
        seen_ids: set[str] = set()
        title = ""
        for source in source_list:
            if not source.enabled:
                continue
            source_types = source.types if source.types else base_query.types
            per_source_query = ContentQuery(
                types=source_types,
                include_done=base_query.include_done,
                limit=source.limit,
            )
            request = ContentRequest(
                seed=seed,
                env=dict(base_env),
                options={**base_options, **source.options},
                query=per_source_query,
            )
            provider = get_content_provider(
                source.provider, self._provider_options(source)
            )
            try:
                document = provider.fetch(request)
            except ContentError as exc:
                raise ContentError(
                    f"Content provider '{source.provider}': {exc}"
                ) from exc
            except Exception as exc:
                raise ContentError(
                    f"Content provider '{source.provider}' failed: {exc}"
                ) from exc
            if not isinstance(document, ContentDocument):
                raise ContentError(
                    f"Content provider '{source.provider}' did not return a "
                    "ContentDocument"
                )
            filtered = filter_document(document, per_source_query)
            for item in filtered.items:
                if not item.source:
                    item.source = source.provider
                # Combined documents keep stable, unique IDs even when
                # different providers use the same item ID.
                if item.id in seen_ids:
                    base = f"{item.id}@{item.source or source.provider}"
                    candidate = base
                    suffix = 2
                    while candidate in seen_ids:
                        candidate = f"{base}-{suffix}"
                        suffix += 1
                    item.id = candidate
                seen_ids.add(item.id)
                combined_items.append(item)
            if not title and filtered.title:
                title = filtered.title

        combined = ContentDocument(
            version=CONTENT_VERSION,
            title=title,
            items=combined_items,
        )
        return filter_document(combined, base_query)

    # Readable alias for callers that inspect the resolved document.
    def get_document(self, *args, **kwargs) -> ContentDocument:
        return self.collect(*args, **kwargs)

    # ------------------------------------------------------------ local editing
    def local_document(self) -> ContentDocument:
        return self.store.load()

    def list_items(
        self,
        types: Iterable[str] | str | None = None,
        include_done: bool = True,
        limit: int | None = None,
    ) -> list[ContentItem]:
        query = ContentQuery(
            types=types or (),
            include_done=include_done,
            limit=limit,
        )
        return filter_document(self.store.load(), query).items

    def get_item(self, item_id: str) -> ContentItem | None:
        return self.store.get_item(item_id)

    def add_item(
        self,
        text: str,
        type: str = "goal",
        id: str | None = None,
        done: bool = False,
    ) -> ContentItem:
        return self.store.add_item(text=text, type=type, id=id, done=done)

    def update_item(
        self,
        item_id: str,
        *,
        text: str | None = None,
        type: str | None = None,
        done: bool | None = None,
    ) -> ContentItem:
        if text is None and type is None and done is None:
            raise ContentError("No content fields were provided to update")
        return self.store.update_item(
            item_id, text=text, type=type, done=done
        )

    def set_done(self, item_id: str, done: bool = True) -> ContentItem:
        return self.store.set_done(item_id, done=done)

    def remove_item(self, item_id: str) -> ContentItem:
        return self.store.remove_item(item_id)

    def ensure_local_initialized(self) -> ContentDocument:
        return self.store.ensure_initialized()
