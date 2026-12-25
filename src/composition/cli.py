"""CLI commands for composition preferences (``genwal composition ...``).

Only argument parsing and formatting live here. Reading, validation and
persistence go through :class:`WallpaperService`, the same methods the MCP
preference tools use.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from src.content.models import ContentError

EXAMPLES = """\
examples:
  genwal composition set position.horizontal right
  genwal composition set position.vertical bottom
  genwal composition set position.offset_y -40
  genwal composition set typography.item_size 26
  genwal composition set spacing.margin_x 5%
  genwal composition set max_width 900px
  genwal composition set columns 2
  genwal composition set typography '{"heading_size": 48, "alignment": "center"}'
  genwal composition reset position typography.item_size
  genwal composition options
"""


def add_composition_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "composition",
        help="Inspect and change wallpaper layout: position, typography, spacing",
        description=(
            "Inspect and change saved composition preferences. Values are "
            "validated before saving. Wallpapers already in the catalog keep "
            "their own composition when refreshed."
        ),
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="composition_command")

    show_p = sub.add_parser("show", help="Show saved composition preferences")
    show_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    set_p = sub.add_parser(
        "set",
        help="Set a composition value (dot notation, e.g. position.horizontal)",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    set_p.add_argument("key", help="Composition field, e.g. typography.item_size")
    set_p.add_argument(
        "value",
        help="Value: JSON (26, true, null, {...}) or plain text (right, 5%%, 900px)",
    )
    set_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    reset_p = sub.add_parser(
        "reset", help="Reset composition fields to preset defaults (all if none given)"
    )
    reset_p.add_argument("fields", nargs="*", help="Fields or dotted paths to reset")
    reset_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    options_p = sub.add_parser(
        "options", help="List every composition field, valid values and preset defaults"
    )
    options_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")


def parse_cli_value(text: str) -> Any:
    """Parse a CLI value as JSON when possible, otherwise keep it as text."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def nested_update(key: str, value: Any) -> dict[str, Any]:
    parts = [part for part in key.strip().split(".") if part]
    if parts and parts[0] == "composition":
        parts = parts[1:]
    if not parts:
        raise ContentError("A composition field name is required")
    update: Any = value
    for part in reversed(parts):
        update = {part: update}
    return update


def _format_value(value: Any) -> str:
    if value is None:
        return "preset default"
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


def _print_composition(composition: dict[str, Any]) -> None:
    print(f"Preset: {composition.get('preset')}")
    print(f"Design version: {composition.get('design_version')}")
    for section in ("position", "typography", "spacing"):
        values = composition.get(section) or {}
        print(f"{section.capitalize()}:")
        for key, value in values.items():
            if section == "typography" and value in (None, 1.0, "normal") and key not in (
                "heading_size", "item_size", "secondary_size", "alignment",
            ):
                continue
            print(f"  {key}: {_format_value(value)}")
    for key in ("max_width", "columns", "show_title", "include_done"):
        print(f"{key}: {_format_value(composition.get(key))}")
    max_items = composition.get("max_items")
    print(f"max_items: {'no limit' if max_items is None else max_items}")
    if composition.get("safe_area"):
        print(f"safe_area: {json.dumps(composition['safe_area'])}")


def _print_options(reference: dict[str, Any]) -> None:
    print("Units:")
    for name, text in reference["units"].items():
        print(f"  {name}: {text}")
    print("\nFields:")
    for name, info in reference["fields"].items():
        values = info["values"]
        if isinstance(values, list):
            values = ", ".join(str(v) for v in values)
        default = info.get("default")
        print(f"  {name}: {values} (default: {_format_value(default)})")
    print("\nPreset defaults:")
    for name, defaults in reference["preset_defaults"].items():
        summary = ", ".join(f"{k}={v}" for k, v in defaults.items())
        print(f"  {name}: {summary}")


def _run(args) -> int:
    from src.services.wallpaper_service import WallpaperService

    service = WallpaperService()
    command = getattr(args, "composition_command", None) or "show"
    as_json = bool(getattr(args, "json", False))

    if command == "options":
        reference = service.get_wallpaper_preferences(include_options=True)[
            "composition_options"
        ]
        if as_json:
            print(json.dumps(reference, indent=2))
        else:
            _print_options(reference)
        return 0

    if command == "set":
        result = service.set_wallpaper_preferences(
            nested_update(args.key, parse_cli_value(args.value))
        )
        message = f"✅ Set composition.{args.key.removeprefix('composition.')}"
    elif command == "reset":
        result = service.reset_wallpaper_preferences(list(args.fields) or None)
        message = (
            f"✅ Reset {', '.join(args.fields)} to preset defaults"
            if args.fields
            else "✅ Reset composition to defaults"
        )
    else:
        result = service.get_wallpaper_preferences()
        message = ""

    composition = result["composition"]
    if as_json:
        print(json.dumps(composition, indent=2))
        return 0
    if message:
        print(message)
    _print_composition(composition)
    return 0


def run_composition_command(args) -> int:
    try:
        return _run(args)
    except ContentError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        print("   See valid values with: genwal composition options", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
