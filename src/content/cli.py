"""CLI commands for the content layer (``genwal content ...``).

Only argument parsing, formatting and exit codes live here; all behavior goes
through :class:`src.content.service.ContentService` so a future MCP server or
GUI can reuse the same operations.
"""
from __future__ import annotations

import json
import sys
from typing import Any

from src.config import load_config, mutate_config
from src.content.models import ContentDocument, ContentError, ContentItem, ContentQuery
from src.content.service import ContentService


def add_content_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "content", help="Inspect and edit wallpaper content"
    )
    sub = parser.add_subparsers(dest="content_command")

    list_p = sub.add_parser("list", aliases=["ls"], help="List local content items")
    list_p.add_argument("--type", dest="content_type", help="Filter by item type")
    list_p.add_argument(
        "--active", action="store_true", help="Only show items not marked done"
    )
    list_p.add_argument("--limit", type=int, default=None, help="Maximum number of items")
    list_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    get_p = sub.add_parser("get", help="Show one local content item")
    get_p.add_argument("id", help="Content item ID")
    get_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    add_p = sub.add_parser("add", help="Add a local content item")
    add_p.add_argument("text", help="Item text")
    add_p.add_argument("--type", dest="content_type", default="goal", help="Item type")
    add_p.add_argument("--id", dest="item_id", default=None, help="Explicit item ID")
    add_p.add_argument("--done", action="store_true", help="Create the item as done")
    add_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    update_p = sub.add_parser("update", help="Update a local content item")
    update_p.add_argument("id", help="Content item ID")
    update_p.add_argument("--text", default=None, help="New item text")
    update_p.add_argument("--type", dest="content_type", default=None, help="New item type")
    done_group = update_p.add_mutually_exclusive_group()
    done_group.add_argument(
        "--done", dest="done", action="store_const", const=True, default=None,
        help="Mark the item done",
    )
    done_group.add_argument(
        "--undone", dest="done", action="store_const", const=False,
        help="Mark the item not done",
    )
    update_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    done_p = sub.add_parser("done", help="Mark a local content item done or not done")
    done_p.add_argument("id", help="Content item ID")
    done_p.add_argument("--undo", action="store_true", help="Mark the item not done")
    done_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    remove_p = sub.add_parser("remove", aliases=["rm"], help="Remove a local content item")
    remove_p.add_argument("id", help="Content item ID")
    remove_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    resolve_p = sub.add_parser(
        "resolve", help="Resolve and display content from configured sources"
    )
    resolve_p.add_argument("--type", dest="content_type", help="Filter by item type")
    resolve_p.add_argument(
        "--all", action="store_true", help="Include items marked done"
    )
    resolve_p.add_argument("--limit", type=int, default=None, help="Maximum number of items")
    resolve_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    sub.add_parser("providers", help="List registered content providers")
    init_p = sub.add_parser("init", help="Create the local JSON content file if missing")
    init_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    sub.add_parser("path", help="Print the local content file path")

    enable_p = sub.add_parser(
        "enable", help="Enable a content source in config (for existing installs)"
    )
    enable_p.add_argument(
        "provider", nargs="?", default="local_json", help="Content provider name"
    )

    # Help for a bare `genwal content` invocation.
    parser.set_defaults(_content_parser=parser)
    sub.add_parser("help", help="Show this help message")


def _print_item(item: ContentItem) -> None:
    marker = "x" if item.done else " "
    print(f"[{marker}] {item.id} [{item.type}] {item.text}")


def _print_document(document: ContentDocument) -> None:
    if document.title:
        print(document.title)
    if not document.items:
        print("No content items.")
        return
    for item in document.items:
        _print_item(item)


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2))


def _run(args) -> int:
    service = ContentService(config=load_config())
    command = getattr(args, "content_command", None)
    if not command:
        args._content_parser.print_help()
        return 1

    if command == "help":
        args._content_parser.print_help()
        return 0

    if command in ("list", "ls"):
        items = service.list_items(
            types=args.content_type,
            include_done=not args.active,
            limit=args.limit,
        )
        if args.json:
            _print_json([item.to_dict() for item in items])
        else:
            for item in items:
                _print_item(item)
            if not items:
                print("No content items.")
        return 0

    if command == "get":
        item = service.get_item(args.id)
        if item is None:
            print(f"❌ Content item '{args.id}' not found.", file=sys.stderr)
            return 1
        if args.json:
            _print_json(item.to_dict())
        else:
            _print_item(item)
        return 0

    if command == "add":
        item = service.add_item(
            text=args.text,
            type=args.content_type,
            id=args.item_id,
            done=args.done,
        )
        if args.json:
            _print_json(item.to_dict())
        else:
            print(f"✅ Added {item.id}: {item.text}")
        return 0

    if command == "update":
        item = service.update_item(
            args.id,
            text=args.text,
            type=args.content_type,
            done=args.done,
        )
        if args.json:
            _print_json(item.to_dict())
        else:
            print(f"✅ Updated {item.id}")
        return 0

    if command == "done":
        item = service.set_done(args.id, not args.undo)
        if args.json:
            _print_json(item.to_dict())
        else:
            state = "done" if item.done else "active"
            print(f"✅ Marked {item.id} as {state}")
        return 0

    if command in ("remove", "rm"):
        item = service.remove_item(args.id)
        if args.json:
            _print_json(item.to_dict())
        else:
            print(f"✅ Removed {item.id}: {item.text}")
        return 0

    if command == "resolve":
        prefs = service.preferences()
        if not prefs.has_enabled_sources:
            if args.json:
                _print_json(ContentDocument().to_dict())
            else:
                print("No content sources configured.")
            return 0
        query = ContentQuery(
            types=args.content_type or (),
            include_done=True if args.all else prefs.include_done,
            limit=args.limit if args.limit is not None else prefs.max_items,
        )
        document = service.collect(prefs, query=query)
        if args.json:
            _print_json(document.to_dict())
        else:
            _print_document(document)
        return 0

    if command == "providers":
        providers = service.list_providers()
        print("Registered Content Providers:")
        for name in sorted(providers):
            meta = providers[name]
            print(f"  - {name} [{meta.get('origin', 'builtin')}]")
        return 0

    if command == "init":
        document = service.ensure_local_initialized()
        if args.json:
            _print_json({"path": service.store.path, "document": document.to_dict()})
        else:
            print(f"✅ Local content ready at {service.store.path}")
            print(f"   {len(document.items)} item(s)")
        return 0

    if command == "path":
        print(service.store.path)
        return 0

    if command == "enable":
        provider = str(args.provider or "").strip()
        if not provider:
            raise ContentError("Provider name must not be empty")
        # Validate that the provider exists before touching config.
        if provider not in service.list_providers():
            raise ContentError(f"Content provider '{provider}' not found")

        def _enable(cfg):
            content_cfg = cfg.setdefault("content", {})
            if not isinstance(content_cfg, dict):
                raise ContentError("Config 'content' must be an object")
            sources = content_cfg.setdefault("sources", [])
            if not isinstance(sources, list):
                raise ContentError("Config 'content.sources' must be a list")
            for source in sources:
                name = (
                    source.get("provider", source.get("name"))
                    if isinstance(source, dict)
                    else source
                )
                if name == provider:
                    if isinstance(source, dict) and source.get("enabled", True) is False:
                        source["enabled"] = True
                        return True
                    return False
            sources.append({"provider": provider, "enabled": True})
            return True

        added = mutate_config(_enable)
        if added:
            print(f"✅ Enabled content provider '{provider}'")
        else:
            print(f"Content provider '{provider}' is already enabled")
        return 0

    print(f"Unknown content command: {command}", file=sys.stderr)
    return 1


def run_content_command(args) -> int:
    try:
        return _run(args)
    except ContentError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
