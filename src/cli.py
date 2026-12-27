import argparse
import sys
import os
import subprocess

# Guarantee Python can resolve "src.*" when this file is executed directly by systemd/bash wrappers
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import json
from src.config import load_config
from src.themes import list_themes, use_theme, edit_theme
from src.pipeline import run_pipeline
from src.seed import get_seed_info
from src.providers import auto_register, list_registered_providers
from src.history import list_history, apply_history
from src.content.cli import add_content_parser, run_content_command


def _run_catalog_command(action, as_json, default_code):
    """Run a catalog-producing service call; print JSON or exit on errors."""
    from src.backgrounds import BackgroundError
    from src.content.models import ContentError
    from src.desktop import BackendCapabilityError, BackendError
    from src.services.creation import ContentPlanError
    from src.services.state import StateError
    from src.services.wallpaper_catalog import CatalogError

    try:
        result = action()
    except (
        CatalogError,
        ContentPlanError,
        BackgroundError,
        BackendCapabilityError,
        BackendError,
        ContentError,
        StateError,
        OSError,
    ) as exc:
        code = getattr(exc, "code", None)
        message = getattr(exc, "message", None) or str(exc)
        extra = {}
        if isinstance(exc, BackendCapabilityError):
            extra["capability"] = exc.capability
            extra["backend"] = exc.backend
        elif isinstance(exc, ContentError):
            code = (
                "content_not_found"
                if "not found" in message.lower()
                else "invalid_content"
            )
        elif isinstance(exc, StateError):
            code = "state_error"
        elif isinstance(exc, OSError):
            code = "io_error"
        elif isinstance(exc, BackendError):
            code = "backend_error"
        error_payload = {
            "ok": False,
            "error": str(code or default_code),
            "message": str(message),
        }
        error_payload.update(extra)
        if as_json:
            print(json.dumps(error_payload, indent=2))
        else:
            print(f"❌ {message}", file=sys.stderr)
        sys.exit(1)
    if as_json:
        payload = result.to_dict()
        payload["ok"] = True
        print(json.dumps(payload, indent=2))
    return result


def main():
    from src.version import __version__

    parser = argparse.ArgumentParser(description="Gen-Wal: Deterministic Generative Wallpaper Daemon")
    parser.add_argument(
        "--version", "-V", action="version", version=f"genwal {__version__}"
    )
    subparsers = parser.add_subparsers(dest="command")

    from src.composition.preferences import SUPPORTED_PRESETS

    # genwal run
    run_parser = subparsers.add_parser("run", help="Run full pipeline execution")
    run_parser.add_argument(
        "--preset",
        choices=SUPPORTED_PRESETS,
        help="Temporarily override the composition preset",
    )

    # genwal preview
    preview_parser = subparsers.add_parser("preview", help="Generate to tmp, do not apply to OS")
    preview_parser.add_argument(
        "--provider",
        help="Temporarily use another image provider: an AI service (openrouter, pollinations, ...), "
        "local, or a pattern (mesh, waves, ...)",
    )
    preview_parser.add_argument(
        "--preset",
        choices=SUPPORTED_PRESETS,
        help="Temporarily override the composition preset",
    )

    # genwal showcase
    showcase_parser = subparsers.add_parser("showcase", help="Generate gallery showcasing multiple providers")

    # genwal theme
    theme_parser = subparsers.add_parser("theme", help="Manage themes")
    theme_sub = theme_parser.add_subparsers(dest="subcommand")
    theme_sub.add_parser("list", help="List available themes")
    use_parser = theme_sub.add_parser("use", help="Switch active theme in config")
    use_parser.add_argument("name", help="Theme name to use")
    edit_parser = theme_sub.add_parser("edit", help="Open theme file in editor")
    edit_parser.add_argument("name", help="Theme name to edit")
    create_parser = theme_sub.add_parser("create", help="Create a new theme template")
    create_parser.add_argument("name", help="Name of the theme (e.g. stoic, zen)")

    # genwal config
    config_parser = subparsers.add_parser("config", help="Manage configuration")
    config_sub = config_parser.add_subparsers(dest="subcommand")
    config_sub.add_parser("edit", help="Edit settings easily")
    get_parser = config_sub.add_parser("get", help="Print current active configuration or a specific key")
    get_parser.add_argument("key", nargs="?", help="Specific key to get (supports dot.notation)")
    config_sub.add_parser("keys", help=argparse.SUPPRESS) # Hidden command for autocompletion
    
    options_parser = config_sub.add_parser("options", help=argparse.SUPPRESS) # Hidden: returns valid values for a key
    options_parser.add_argument("key", help="Key to get options for")
    
    load_parser = config_sub.add_parser("load", help="Load full JSON configuration from file or string")
    load_parser.add_argument("source", help="JSON string or path to .json file")

    set_parser = config_sub.add_parser("set", help="Set a configuration key (supports dot.notation)")
    set_parser.add_argument("key", help="Key to update (e.g., 'layout', 'noise.opacity')")
    set_parser.add_argument("value", help="Value to set")

    # genwal schedule
    schedule_parser = subparsers.add_parser("schedule", help="Manage daemon scheduling")
    schedule_sub = schedule_parser.add_subparsers(dest="subcommand")
    set_parser = schedule_sub.add_parser("set", help="Set daily run time (HH:MM)")
    set_parser.add_argument("time", help="Time in HH:MM format")
    schedule_sub.add_parser("list", help="Show current schedule")
    schedule_sub.add_parser("show", help="View full systemd timer status")
    schedule_sub.add_parser("remove", help="Remove the schedule entirely")
    schedule_sub.add_parser("disable", help=argparse.SUPPRESS) # Hidden alias for remove

    # genwal providers
    providers_parser = subparsers.add_parser("providers", aliases=['provider'], help="Manage providers")
    providers_sub = providers_parser.add_subparsers(dest="subcommand")
    providers_sub.add_parser("list", help="Show available providers")
    create_parser = providers_sub.add_parser("create", help="Create a new user provider from template")
    create_parser.add_argument("type", choices=["image", "palette", "quote"], help="Type of provider")
    create_parser.add_argument("name", help="Name of the new provider")

    # genwal history
    history_parser = subparsers.add_parser("history", help="Manage generated history")
    history_sub = history_parser.add_subparsers(dest="subcommand")
    history_sub.add_parser("list", help="List generated wallpapers") # default behavior of history
    apply_parser = history_sub.add_parser("apply", help="Re-apply past history entry")
    apply_parser.add_argument("index", type=int, help="Index of history entry to apply")

    # genwal unset
    subparsers.add_parser("unset", help="Restore the wallpaper that was active before Gen-Wal")

    # genwal restore (CLI-only: intentionally not exposed as an MCP tool)
    subparsers.add_parser(
        "restore",
        help="Restore the wallpaper and all Gen-Wal state saved before the last install or upgrade",
    )

    # genwal refresh
    refresh_parser = subparsers.add_parser(
        "refresh",
        help="Refresh an existing wallpaper's content over a new background without applying it",
        description=(
            "Refresh an existing catalog wallpaper's exact saved content, "
            "palette and layout over a new background without applying it."
        ),
    )
    refresh_parser.add_argument(
        "wallpaper_id", help="Catalog wallpaper ID to refresh (wp_<16 hex>)"
    )
    refresh_parser.add_argument(
        "--display", default=None, help="Optional display id, name or index selector"
    )
    refresh_parser.add_argument(
        "--json", action="store_true", help="Print machine-readable JSON"
    )

    # genwal compose
    compose_parser = subparsers.add_parser(
        "compose",
        help="Compose saved content over the current background without applying it",
        description=(
            "Compose saved content over the current original desktop background, "
            "or with --from over a catalog wallpaper's exact background, palette "
            "and layout settings. Creates a new catalog wallpaper; never applies it."
        ),
    )
    compose_parser.add_argument(
        "--from",
        dest="source_wallpaper_id",
        default=None,
        metavar="WALLPAPER_ID",
        help="Catalog wallpaper ID (wp_<16 hex>) to use as the template",
    )
    compose_parser.add_argument(
        "--display", default=None, help="Optional display id, name or index selector"
    )
    compose_parser.add_argument(
        "--json", action="store_true", help="Print machine-readable JSON"
    )

    # genwal seed
    subparsers.add_parser("seed", help="Prints current active deterministic seed details")

    # genwal palette
    palette_parser = subparsers.add_parser("palette", help="Manage color palettes")
    palette_sub = palette_parser.add_subparsers(dest="subcommand")
    palette_sub.add_parser("preview", help="Preview 5 deterministic color palette variations")

    # genwal profile
    # Profile group removed layout merging into theme

    # genwal content
    add_content_parser(subparsers)

    # genwal composition
    from src.composition.cli import add_composition_parser
    add_composition_parser(subparsers)

    # genwal ai
    from src.ai_setup import add_ai_parser
    add_ai_parser(subparsers)

    # genwal auto-compose
    auto_parser = subparsers.add_parser(
        "auto-compose",
        aliases=["automation"],
        help="Watch for external wallpaper changes and compose saved content",
    )
    auto_sub = auto_parser.add_subparsers(dest="subcommand")
    auto_check = auto_sub.add_parser("check", help="Run one change check (for systemd timer)")
    auto_check.add_argument("--display", default=None, help="Display selector")
    auto_check.add_argument("--json", action="store_true", help="Print JSON result")
    auto_enable = auto_sub.add_parser("enable", help="Enable auto-compose and install user timer")
    auto_enable.add_argument(
        "--mode",
        choices=("configured", "background_only"),
        default=None,
        help="Automation mode: configured or background_only",
    )
    auto_enable.add_argument("--delay", type=int, default=None, help="Delay in minutes (default 60)")
    auto_enable.add_argument("--interval", type=int, default=None, help="Check interval in minutes")
    auto_enable.add_argument("--no-timer", action="store_true", help="Do not install systemd units")
    auto_disable = auto_sub.add_parser("disable", help="Disable auto-compose and remove user timer")
    auto_sub.add_parser("status", help="Show auto-compose configuration and state")

    # genwal mcp (optional dependency; stdio transport only)
    subparsers.add_parser(
        "mcp",
        help="Run the Gen-Wal MCP server over stdio (requires optional mcp package)",
    )

    # genwal doctor
    subparsers.add_parser("doctor", help="Validation and environment checks")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)
        
    if args.command == "run":
        overrides = {}
        if getattr(args, 'preset', None):
            cfg = load_config()
            composition = dict(cfg.get("composition", {}) or {})
            composition["preset"] = args.preset
            overrides["composition"] = composition
        run_pipeline(preview=False, overrides=overrides or None)
    elif args.command == "preview":
        overrides = {}
        if getattr(args, 'provider', None):
            overrides['image_provider'] = args.provider
        if getattr(args, 'preset', None):
            cfg = load_config()
            composition = dict(cfg.get("composition", {}) or {})
            composition["preset"] = args.preset
            overrides["composition"] = composition
        run_pipeline(preview=True, overrides=overrides or None)
    elif args.command == "showcase":
        # Generate showcasing using several builtin providers
        providers = ["mesh", "flow", "voronoi", "reaction", "waves"]
        out_dir = "/tmp/genwal-showcase"
        os.makedirs(out_dir, exist_ok=True)
        print(f"🖼️ Generating genwal showcase in {out_dir}...")
        
        config = load_config()
        # Keep consistent seed so comparisons run smoothly
        config['seed'] = 'auto'
        
        # Monkeypatch the save target logic from pipeline
        import src.wallpaper
        original_set = src.wallpaper.set_wallpaper
        
        for p in providers:
            print(f"  → Showcasing provider: {p}")
            config['image_provider'] = p
            
            def custom_set(img_path, ext):
                import shutil
                dest = os.path.join(out_dir, f"showcase_{p}{ext}")
                shutil.copy(img_path, dest)
                print(f"    Saved {dest}")
                
            src.wallpaper.set_wallpaper = custom_set
            try:
                run_pipeline(preview=True, overrides={'image_provider': p})
            except Exception as e:
                print(f"    ❌ Failed: {e}")
                
        # Restore
        src.wallpaper.set_wallpaper = original_set
        print(f"✅ Showcase complete in {out_dir}")

    elif args.command == "theme":
        if args.subcommand == "list":
            list_themes()
        elif args.subcommand == "use":
            use_theme(args.name)
        elif args.subcommand == "edit":
            edit_theme(args.name)
        elif args.subcommand == "create":
            edit_theme(args.name) # already creates template & opens editor
    elif args.command == "config":
        if getattr(args, 'subcommand', None) == "get":
            from src.ai_setup import mask_secrets

            config = mask_secrets(load_config())
            if args.key:
                keys = args.key.split('.')
                curr = config
                for k in keys:
                    if isinstance(curr, dict) and k in curr:
                        curr = curr[k]
                    else:
                        print(f"Key '{args.key}' not found.")
                        return
                if isinstance(curr, dict):
                    print(json.dumps(curr, indent=2))
                else:
                    print(curr)
            else:
                print(json.dumps(config, indent=2))
        elif getattr(args, 'subcommand', None) in ("edit", None):
            from src.config import CONFIG_PATH
            print(f"📝 Opening config file: {CONFIG_PATH}")
            editor = os.environ.get('EDITOR', 'nano')
            subprocess.run([editor, CONFIG_PATH])
        elif getattr(args, 'subcommand', None) == "set" and args.key.startswith("composition."):
            from src.composition.cli import nested_update, parse_cli_value
            from src.content.models import ContentError
            from src.services.wallpaper_service import WallpaperService

            value = parse_cli_value(args.value)
            try:
                WallpaperService().set_wallpaper_preferences(nested_update(args.key, value))
            except ContentError as exc:
                print(f"❌ {exc}", file=sys.stderr)
                print("   See valid values with: genwal composition options", file=sys.stderr)
                sys.exit(1)
            print(f"✅ Set {args.key} = {json.dumps(value)}")
        elif getattr(args, 'subcommand', None) == "set":
            from src.ai_setup import _is_secret_field
            from src.config import update_config_path

            if _is_secret_field(args.key.split('.')[-1]):
                print("❌ API keys are not set on the command line (they would stay in your shell history).", file=sys.stderr)
                print("   Use: genwal ai key set --provider <openrouter|pollinations|...>", file=sys.stderr)
                sys.exit(1)

            # Autocast value dynamically
            val_str = args.value
            if val_str.isdigit(): val_str = int(val_str)
            elif val_str.replace('.','',1).isdigit() and val_str.count('.') < 2: val_str = float(val_str)
            elif val_str.lower() == 'true': val_str = True
            elif val_str.lower() == 'false': val_str = False
            
            update_config_path(args.key, val_str)
                
            print(f"✅ Set {args.key} = {val_str}")
        elif getattr(args, 'subcommand', None) == "load":
            from src.config import merge_config
            
            source = args.source
            new_data = {}
            try:
                if os.path.exists(source):
                    with open(source, 'r') as f:
                        new_data = json.load(f)
                else:
                    new_data = json.loads(source)
                
                merge_config(new_data)
                print("✅ Configuration loaded and merged successfully.")
            except Exception as e:
                print(f"❌ Failed to load config: {e}")
        elif getattr(args, 'subcommand', None) == "keys":
            config = load_config()
            def get_all_paths(d, current_path=""):
                paths = []
                for k, v in d.items():
                    path = f"{current_path}.{k}" if current_path else k
                    paths.append(path)
                    if isinstance(v, dict):
                        paths.extend(get_all_paths(v, path))
                return paths
            print(" ".join(get_all_paths(config)))
        elif getattr(args, 'subcommand', None) == "options":
            # Known value maps for autocompletion
            OPTIONS_MAP = {
                "seed": ["auto", "random"],
                "theme": ["minimal", "stoic", "terminal"],
                "image_provider": ["mesh", "gradient", "noise", "flow", "voronoi", "aurora", "waves", "ribbons", "reaction", "ai"],
                "palette_provider": ["system_theme", "theme_palette", "random"],
                "quote_provider": ["csv", "ai"],
                "layout": ["minimal", "centered"],
                "composition.layout": ["minimal", "centered"],
                "composition.preset": list(SUPPORTED_PRESETS),
                "composition.contrast.tone": ["auto", "dark", "light"],
                "composition.typography.alignment": ["left", "center", "right"],
                "composition.typography.wrap": ["normal", "balanced"],
                "composition.position.horizontal": ["left", "center", "right"],
                "composition.position.vertical": ["top", "center", "bottom"],
                "composition.columns": ["auto", "1", "2", "3"],
                "composition.design_version": ["1", "2"],
                "composition.show_title": ["true", "false"],
                "color_mode": ["minimal", "balanced", "vibrant", "wild"],
                "layout_hint": ["minimal", "centered"],
                "palette_hint": ["dark", "light", "warm", "cool"],
                "quote_style": ["stoic", "concise", "builder", "zen", "deepwork"],
                "noise.style": ["smooth", "blocky"],
                "watermark.position": ["top_left", "top_right", "bottom_left", "bottom_right"],
                "watermark.enabled": ["true", "false"],
                "wallpaper_settings.apply_wallpaper": ["true", "false"],
            }
            key = args.key
            if key in OPTIONS_MAP:
                print(" ".join(OPTIONS_MAP[key]))
            else:
                print("")
    elif args.command == "unset":
        from src.services.wallpaper_service import WallpaperService
        result = WallpaperService().unset(log=False)
        if result.restored:
            print(f"✅ {result.message}")
        else:
            print(result.message)
    elif args.command == "restore":
        from src.services.install_state import restore_install_state

        try:
            os.chdir("/")
        except OSError:
            pass
        outcome = restore_install_state()
        if outcome.restored:
            print(f"✅ {outcome.message}")
        else:
            print(f"❌ {outcome.message}", file=sys.stderr)
            sys.exit(1)
    elif args.command == "refresh":
        from src.services.wallpaper_service import WallpaperService

        result = _run_catalog_command(
            lambda: WallpaperService().refresh_wallpaper(
                args.wallpaper_id, display=args.display, log=False
            ),
            args.json,
            "refresh_failed",
        )
        if not args.json:
            print(
                f"✅ Refreshed wallpaper: {result.wallpaper_id} "
                f"(from {result.refresh_of})"
            )
            print(f"   Path: {result.path}")
            print("   Not applied to the desktop.")
            if result.adjustments.get("contrast_adjusted"):
                print("   Contrast adjusted for readability.")
    elif args.command == "compose":
        from src.services.wallpaper_service import WallpaperService

        result = _run_catalog_command(
            lambda: WallpaperService().compose_current_wallpaper(
                source_wallpaper_id=args.source_wallpaper_id,
                display=args.display,
                log=False,
            ),
            args.json,
            "compose_failed",
        )
        if not args.json:
            source = (
                f" (from {result.source_wallpaper_id})"
                if result.source_wallpaper_id
                else ""
            )
            print(f"✅ Composed wallpaper: {result.wallpaper_id}{source}")
            print(f"   Path: {result.path}")
            print("   Not applied to the desktop.")
    elif args.command == "seed":
        config = load_config()
        theme_name = config.get("theme", "minimal")
        seed_cfg = config.get("seed", "auto")
        info = get_seed_info(theme_name, seed_cfg)
        print(f"Current seed: {info['seed']}")
        print(f"Derived from: {info['derived']}")
    elif args.command == "schedule":
        if getattr(args, 'subcommand', None) in ("list", None):
            timer_file = os.path.expanduser("~/.config/systemd/user/gen-wal.timer")
            if os.path.exists(timer_file):
                with open(timer_file, 'r') as f:
                    for line in f:
                        if line.startswith("OnCalendar="):
                            time_val = line.strip().split("=", 1)[1].replace(":00", "").replace("*-*-* ", "")
                            print(f"🗓️  Gen-Wal runs daily at {time_val}")
                            break
                # Check if active
                result = subprocess.run(
                    ["systemctl", "--user", "is-active", "gen-wal.timer"],
                    capture_output=True, text=True
                )
                status = result.stdout.strip()
                if status == "active":
                    print("  ➜ Status: ✅ active")
                else:
                    print(f"  ➜ Status: ⚠️  {status}")
            else:
                print("🗓️  No schedule configured. Use: genwal schedule set HH:MM")
        elif args.subcommand == "show":
            print("🗓️  Schedule Status:")
            subprocess.run(["systemctl", "--user", "status", "gen-wal.timer"])
        elif args.subcommand in ("remove", "disable"):
            print("🛑 Removing schedule...")
            subprocess.run(["systemctl", "--user", "disable", "--now", "gen-wal.timer"], capture_output=True)
            timer_file = os.path.expanduser("~/.config/systemd/user/gen-wal.timer")
            if os.path.exists(timer_file):
                os.remove(timer_file)
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
            print("✅ Schedule removed.")
        elif args.subcommand == "set":
            import re
            time_str = args.time
            
            # Normalize H:MM → HH:MM
            if re.match(r'^\d:[0-5]\d$', time_str):
                time_str = f"0{time_str}"
            
            if not re.match(r'^[0-2]\d:[0-5]\d$', time_str):
                print(f"❌ Invalid time format: '{args.time}'. Use HH:MM (e.g., 06:30, 23:45)")
                sys.exit(1)
            
            print(f"⏰ Reconfiguring schedule for {time_str}...")
            timer_dir = os.path.expanduser("~/.config/systemd/user")
            timer_file = os.path.join(timer_dir, "gen-wal.timer")
            
            content = f"""[Unit]
Description=Run Gen-Wal daily at {time_str}

[Timer]
OnCalendar=*-*-* {time_str}:00
Persistent=true

[Install]
WantedBy=timers.target
"""
            os.makedirs(timer_dir, exist_ok=True)
            with open(timer_file, 'w') as f:
                f.write(content)
            
            subprocess.run(["systemctl", "--user", "daemon-reload"])
            subprocess.run(["systemctl", "--user", "enable", "--now", "gen-wal.timer"])
            print("✅ Schedule updated.")
            
    elif args.command in ("providers", "provider"):
        if args.subcommand == "list":
            auto_register()
            from src.ai_setup import print_provider_overview

            print_provider_overview(load_config(), list_registered_providers())
        elif args.subcommand == "create":
            from src.config import PROVIDERS_DIR
            out_file = os.path.join(PROVIDERS_DIR, f"{args.type}s", f"{args.name}.py")
            if os.path.exists(out_file):
                print(f"❌ Provider '{args.name}' already exists at {out_file}")
                return
                
            class_name = args.name.capitalize() + "Provider"
            base_class = args.type.capitalize() + "Provider"
            
            if args.type == "image":
                template = f'''from src.providers.base import {base_class}, register_provider
from PIL import Image

class {class_name}({base_class}):
    def __init__(self, config):
        self.config = config

    @classmethod
    def name(cls):
        return "{args.name}"

    def generate(self, seed: int, env: dict, theme_hints: dict, width: int = 1920, height: int = 1080):
        """
        Generate and return your artifact here.
        By default, this stub returns a solid red image.
        """
        img = Image.new('RGB', (width, height), color=(255, 0, 0))
        return img

# Register as a user plugin
register_provider("{args.type}", {class_name}, origin="user")
'''
            elif args.type == "quote":
                template = f'''from src.providers.base import {base_class}, register_provider

class {class_name}({base_class}):
    def __init__(self, config):
        self.config = config

    @classmethod
    def name(cls):
        return "{args.name}"

    def generate(self, seed: int, env: dict, theme_hints: dict):
        return "Your custom quote here."

# Register as a user plugin
register_provider("{args.type}", {class_name}, origin="user")
'''
            elif args.type == "palette":
                template = f'''from src.providers.base import {base_class}, register_provider

class {class_name}({base_class}):
    def __init__(self, config):
        self.config = config

    @classmethod
    def name(cls):
        return "{args.name}"

    def generate(self, seed: int, env: dict, theme_hints: dict):
        return {{
            "background": "#000000",
            "secondary": "#555555",
            "accent": "#ffffff"
        }}

# Register as a user plugin
register_provider("{args.type}", {class_name}, origin="user")
'''
            
            os.makedirs(os.path.dirname(out_file), exist_ok=True)
            with open(out_file, 'w') as f:
                f.write(template)
            
            print(f"✅ Created {args.type} provider '{args.name}' at:")
            print(f"   {out_file}")
            print(f"   Test it with: genwal preview --provider {args.name}")
    elif args.command == "history":
        if getattr(args, 'subcommand', None) in ("list", None):
            list_history()
        elif args.subcommand == "apply":
            apply_history(args.index)
            
    # Profile execution deleted, handled by theme create
                
    elif args.command == "palette":
        if args.subcommand == "preview":
            from src.env import collect_env_signals
            from src.seed import generate_daily_seed, derive_seed
            from src.providers import get_provider
            from src.color.strategies import apply_strategy, compute_color_strategy
            from PIL import Image, ImageDraw
            
            config = load_config()
            theme_name = config.get('theme', 'minimal')
            theme_hints = config # Configuration is the unified root truth for hints
            env = collect_env_signals()
            auto_register()
            palette_name = config.get('palette_provider', 'system_theme')
            palette_prov = get_provider('palette', palette_name, config)
            color_mode = config.get('color_mode', 'balanced')

            seed_cfg = config.get('seed', 'auto')
            base_seed = generate_daily_seed(theme_name, seed_cfg)

            print(f"🎨 Palette Preview (Theme: {theme_name}, Mode: {color_mode})")
            
            out_dir = "/tmp/genwal_palette_preview"
            os.makedirs(out_dir, exist_ok=True)
            
            for i in range(5):
                iter_base_seed = derive_seed(base_seed, f"iter_{i}")
                color_seed = derive_seed(iter_base_seed, "color")
                
                base_palette = palette_prov.generate(iter_base_seed, env, theme_hints)
                strategy = compute_color_strategy(color_mode, color_seed)
                palette = apply_strategy(base_palette, strategy, color_seed)
                
                bg = palette.get("background", "#000000")
                sec = palette.get("secondary", "#555555")
                acc = palette.get("accent", "#ffffff")
                
                print(f"\nVariation {i+1} [{strategy}]:")
                print(f"  Background : {bg}")
                print(f"  Secondary  : {sec}")
                print(f"  Accent     : {acc}")
                
                img = Image.new('RGB', (300, 100))
                draw = ImageDraw.Draw(img)
                def h2rgb(h):
                    if not h: return (0,0,0)
                    h = h.lstrip('#')
                    return tuple(int(h[j:j+2], 16) for j in (0, 2, 4))
                
                draw.rectangle([0, 0, 100, 100], fill=h2rgb(bg))
                draw.rectangle([100, 0, 200, 100], fill=h2rgb(sec))
                draw.rectangle([200, 0, 300, 100], fill=h2rgb(acc))
                
                out_path = os.path.join(out_dir, f"preview_{i+1}_{strategy}.png")
                img.save(out_path)
                print(f"  saved -> {out_path}")
            
    elif args.command == "content":
        sys.exit(run_content_command(args))

    elif args.command == "composition":
        from src.composition.cli import run_composition_command
        sys.exit(run_composition_command(args))

    elif args.command == "ai":
        from src.ai_setup import run_ai_command
        sys.exit(run_ai_command(args))

    elif args.command in ("auto-compose", "automation"):
        from src.services.automation_service import (
            AutomationService,
            remove_systemd_units,
            write_systemd_units,
        )

        automation = AutomationService()
        sub = getattr(args, "subcommand", None) or "status"
        if sub == "check":
            result = automation.check(display=args.display, log=not args.json)
            if args.json:
                print(json.dumps(result, indent=2))
            elif result.get("message"):
                print(result["message"])
        elif sub == "enable":
            try:
                cfg = automation.configure(
                    enabled=True,
                    mode=args.mode,
                    delay_minutes=args.delay,
                    check_interval_minutes=args.interval,
                )
            except Exception as exc:
                print(f"❌ Could not enable auto-compose: {exc}")
                sys.exit(1)
            print(
                "✅ Auto-compose enabled "
                f"(mode {cfg['mode']}, delay {cfg['delay_minutes']} min, check every "
                f"{cfg['check_interval_minutes']} min)."
            )
            if not args.no_timer:
                cli_path = os.path.abspath(
                    os.path.join(os.path.dirname(__file__), "..", "genwal")
                )
                write_systemd_units(cli_path, cfg["check_interval_minutes"])
                subprocess.run(
                    ["systemctl", "--user", "daemon-reload"],
                    capture_output=True,
                )
                subprocess.run(
                    [
                        "systemctl",
                        "--user",
                        "enable",
                        "--now",
                        "gen-wal-auto-compose.timer",
                    ],
                    capture_output=True,
                )
                print("✅ Installed and started gen-wal-auto-compose.timer")
        elif sub == "disable":
            cfg = automation.configure(enabled=False)
            subprocess.run(
                [
                    "systemctl",
                    "--user",
                    "disable",
                    "--now",
                    "gen-wal-auto-compose.timer",
                ],
                capture_output=True,
            )
            remove_systemd_units()
            subprocess.run(
                ["systemctl", "--user", "daemon-reload"],
                capture_output=True,
            )
            print("✅ Auto-compose disabled and timer removed.")
        else:
            print(json.dumps(automation.status(), indent=2))

    elif args.command == "mcp":
        from src.mcp_server import run_stdio

        sys.exit(run_stdio())

    elif args.command == "doctor":
        print("🩺 Running Gen-Wal Diagnostics...")
        from src.config import CONFIG_DIR, THEMES_DIR, HISTORY_DIR, CONFIG_PATH, CONTENT_PATH
        
        print("\n📂 Directories:")
        print(f"  Config:  {CONFIG_DIR} {'✅' if os.path.exists(CONFIG_DIR) else '❌'}")
        print(f"  Themes:  {THEMES_DIR} {'✅' if os.path.exists(THEMES_DIR) else '❌'}")
        print(f"  History: {HISTORY_DIR} {'✅' if os.path.exists(HISTORY_DIR) else '❌'}")
        print(f"  Content: {CONTENT_PATH} {'✅' if os.path.exists(CONTENT_PATH) else '⚠️ (Using starter goals)'}")
        
        print("\n⚙️  Configuration:")
        print(f"  Path: {CONFIG_PATH} {'✅' if os.path.exists(CONFIG_PATH) else '⚠️ (Using Defaults)'}")
        try:
            cfg = load_config()
            print(f"  Theme: {cfg.get('theme', 'minimal')}")
            print(f"  Seed Mode: {cfg.get('seed', 'auto')}")
            from src.ai_setup import ai_status, short_summary
            status = ai_status(cfg)
            print(f"  Images: {short_summary(status)}")
            print(f"  Quotes: {status['quote_source']}")
        except Exception as e:
            print(f"  ❌ Failed to parse config: {e}")
            
        print("\n✨ Ready. Fix any ❌ marks manually or by running 'install.sh' again.")
        
    else:
        print(f"Executing placeholder: {args.command}")

if __name__ == "__main__":
    main()
