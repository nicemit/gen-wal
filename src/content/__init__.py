"""Generic content models, providers, local storage and content service.

Exports are loaded lazily so importing ``src.content.models`` never triggers
the composition/service modules and their imports (avoiding import cycles).
"""
from __future__ import annotations

import importlib

_LAZY = {
    "BUILTIN_CONTENT_TYPES": ("src.content.models", "BUILTIN_CONTENT_TYPES"),
    "CONTENT_VERSION": ("src.content.models", "CONTENT_VERSION"),
    "ContentDocument": ("src.content.models", "ContentDocument"),
    "ContentError": ("src.content.models", "ContentError"),
    "ContentItem": ("src.content.models", "ContentItem"),
    "ContentQuery": ("src.content.models", "ContentQuery"),
    "default_document": ("src.content.models", "default_document"),
    "filter_document": ("src.content.models", "filter_document"),
    "migrate_document": ("src.content.models", "migrate_document"),
    "starter_goals_document": ("src.content.models", "starter_goals_document"),
    "ContentProvider": ("src.content.base", "ContentProvider"),
    "ContentRequest": ("src.content.base", "ContentRequest"),
    "LocalJsonContentProvider": ("src.content.local_json", "LocalJsonContentProvider"),
    "LocalJsonContentStore": ("src.content.local_json", "LocalJsonContentStore"),
    "auto_register_content_providers": (
        "src.content.registry",
        "auto_register_content_providers",
    ),
    "get_content_provider": ("src.content.registry", "get_content_provider"),
    "list_content_providers": ("src.content.registry", "list_content_providers"),
    "register_content_provider": (
        "src.content.registry",
        "register_content_provider",
    ),
    "ContentService": ("src.content.service", "ContentService"),
}


def __getattr__(name):
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(name)
    module = importlib.import_module(target[0])
    return getattr(module, target[1])


__all__ = list(_LAZY)
