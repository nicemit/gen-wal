"""Registry for content providers."""
from __future__ import annotations

from typing import Any, Mapping

from src.content.base import ContentProvider
from src.content.models import ContentError

_CONTENT_PROVIDERS: dict[str, dict[str, Any]] = {}
_CURRENT_REGISTER_ORIGIN = "builtin"
_BUILTINS_IMPORTED = False


def register_content_provider(provider_class, origin: str | None = None) -> None:
    if origin is None:
        origin = _CURRENT_REGISTER_ORIGIN
    try:
        name = provider_class.name()
    except Exception as exc:  # keep registration errors clear
        raise ContentError(f"Invalid content provider class: {exc}") from exc
    if not isinstance(name, str) or not name.strip():
        raise ContentError("Content provider name must be a non-empty string")
    name = name.strip()

    existing = _CONTENT_PROVIDERS.get(name)
    # Precedence mirrors the legacy provider registry: user overrides builtin,
    # builtin does not replace an existing user provider.
    if existing is not None:
        if origin != "user" and existing.get("origin") == "user":
            return
    _CONTENT_PROVIDERS[name] = {"class": provider_class, "origin": origin}


def auto_register_content_providers() -> None:
    """Import built-in content providers once."""
    global _BUILTINS_IMPORTED
    if _BUILTINS_IMPORTED:
        return
    _BUILTINS_IMPORTED = True
    # Importing the module registers its provider class.
    import src.content.local_json  # noqa: F401


def get_content_provider(name: str, options: Mapping[str, Any] | None = None) -> ContentProvider:
    auto_register_content_providers()
    key = str(name or "").strip()
    if key not in _CONTENT_PROVIDERS:
        raise ContentError(f"Content provider '{name}' not found")
    provider_class = _CONTENT_PROVIDERS[key]["class"]
    try:
        provider = provider_class(dict(options or {}))
    except ContentError:
        raise
    except Exception as exc:
        raise ContentError(f"Could not initialize content provider '{key}': {exc}") from exc
    if not isinstance(provider, ContentProvider):
        # Duck-typed custom providers are still accepted if they implement fetch.
        if not hasattr(provider, "fetch"):
            raise ContentError(f"Content provider '{key}' does not implement fetch()")
    return provider


def list_content_providers() -> dict[str, dict[str, Any]]:
    auto_register_content_providers()
    return _CONTENT_PROVIDERS
