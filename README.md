# Gen-Wal 🧠

![Python Version](https://img.shields.io/badge/python-3.10%2B-blue?style=for-the-badge&logo=python&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green?style=for-the-badge)
![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen?style=for-the-badge&logo=github)

A **personal experiment in ambient computing**.

Gen-Wal explores a simple question:

> What if the desktop itself could act as a passive environmental cue — instead of another app, notification, or dashboard?

---

## What this is NOT

Gen-Wal is **not**:
- a productivity app
- a motivational tool
- a notification system
- a dashboard or tracker

There is nothing to click.
Nothing to dismiss.
Nothing to optimize.

---

## The Experiment

I spend a large portion of my day in front of my machine. Keeping goals in my head wasn't enough, but I also didn't want yet another app demanding attention.

Gen-Wal changes **one visual element of the environment** once per day.

Quietly.

It uses a *theme* (a simple text file describing a mindset or focus) and generates a daily background that acts as a passive reference frame — something you see repeatedly without being interrupted.

This is not meant to push behavior. It's meant to **exist**.

---

## What It Is

Gen-Wal is a small local daemon written in Python that:

- Reads a text-based theme (e.g. Stoic, Builder, Terminal) and applies it to `config.json`
- Reads local goals/reminders (or a legacy CSV/AI quote) as wallpaper text
- Generates a matching procedural background image (mesh, voronoi, gradient, flow, aurora, waves, ribbons, reaction…)
- Composes each item with adaptive layout, typography, safe areas, automatic contrast, and five visual presets (`minimal`, `editorial`, `artistic`, `futuristic`, `photography`)
- Applies post-processing effects (vignette, grain)
- Updates the desktop wallpaper automatically via systemd
- Catalogs generated/composed wallpapers with stable IDs so generation, preview, and application are separate
- Composes over your current desktop wallpaper while preserving the original background, plugin identity, and parameters for restore
- Optionally watches for external wallpaper changes and recomposes after a delay via a lightweight systemd user timer, including a background-only refresh mode that preserves the exact content, palette, typography and layout
- Exposes wallpaper and content tools to AI agents through an optional local MCP server (stdio)

You can use it, modify it, or ignore it.

---

## Privacy & Local Execution

**Gen-Wal runs as a local daemon.** It has no accounts, no analytics, and no tracking code.

- **Default**: Fully local procedural image generation. No network required.
- **Optional**: Can use remote APIs (OpenRouter, Ollama) for AI-generated quotes and images.
- **MCP**: The optional MCP server runs over local stdio only (no network listener). It exposes no shell or raw config editing tools, never returns API keys or other secrets, and only writes whitelisted preferences. Saved and transient content is rendered locally and is never sent to external image generation.
- **Desktop changes**: Read-only operations and previews never apply wallpapers. Restore is safe and explicit, and external wallpaper changes are never overwritten by `genwal unset`.

You control where the data goes.

---

## Installation

One-line install for Linux (desktop backends for KDE Plasma and GNOME; other desktops report clear unsupported capability errors):

```bash
curl -sL https://gen-wal.laptopserver.dev/install | bash
```

This sets up:

- The `genwal` CLI (installed to `~/.local/bin/genwal`)
- A systemd timer (daily update, configurable)
- XDG-compliant data directories
- Bash autocompletion (including dynamic config key suggestions)

The MCP server is optional and is not installed by the base install script:

```bash
pip install -r requirements-mcp.txt   # mcp>=2,<3
genwal mcp                            # stdio MCP server
```

See [docs/MCP.md](docs/MCP.md) for OpenCode and other client configuration.

---

## Configuration

All configuration lives in a single JSON file at `~/.config/genwal/config.json`.

You can edit it directly, or use the CLI:

```bash
genwal config edit             # Open in $EDITOR
genwal config get              # Print entire config as JSON
genwal config get seed         # Print a specific key
genwal config set seed random  # Set a key (supports dot notation)
genwal config set noise.opacity 0.4
```

---

## Content (Goals & Reminders)

New installations start with a local goals document at
`~/.local/share/genwal/content.json`. Content is separate from presentation:
items are generic text (`goal`, `reminder`, `intention`, `quote`, or custom)
with a display-only `done` flag. Existing configs keep their quote behaviour
until content sources are enabled.

```bash
genwal content list                      # Show local items
genwal content add "Protect focus time" --type goal
genwal content add "Call home" --type reminder
genwal content done <id>                 # Mark an item done
genwal content resolve --json            # Resolve combined content sources
genwal content enable                    # Opt an existing install into local goals
```

See [docs/CONTENT.md](docs/CONTENT.md) for the content model, provider
registry, storage format, CLI, and compatibility details.

Visual presentation is configured separately under `composition`:

```json
{
  "composition": {
    "preset": "editorial",
    "show_title": true,
    "include_done": false,
    "max_items": null,
    "typography": { "alignment": "left", "wrap": "balanced" },
    "safe_area": { "icons": { "side": "left", "size": 80 }, "dock": 72 },
    "contrast": { "enabled": true, "min_ratio": 4.5, "tone": "auto" }
  }
}
```

Presets: `minimal`, `editorial`, `artistic`, `futuristic` (alias
`cyberpunk`), and `photography`. Override the preset for one run with
`genwal preview --preset <name>` or `genwal run --preset <name>`. See
[docs/COMPOSITION.md](docs/COMPOSITION.md) for typography, safe-area, contrast,
adaptive layout, metadata, and visual examples.

Key config options with their valid values:

```json
{
  "theme": "stoic",
  "seed": "auto",
  "color_mode": "balanced",
  "image_provider": "mesh",
  "palette_provider": "system_theme",
  "quote_provider": "csv",
  "layout": "minimal",
  "resolution": { "width": 1920, "height": 1080 }
}
```

| Key | Options |
|---|---|
| `seed` | `auto`, `random` |
| `image_provider` | `mesh`, `gradient`, `noise`, `flow`, `voronoi`, `aurora`, `waves`, `ribbons`, `reaction`, `ai` |
| `color_mode` | `minimal`, `balanced`, `vibrant`, `wild` |
| `layout` | `minimal`, `centered` |
| `composition.preset` | `minimal`, `editorial`, `artistic`, `futuristic`, `photography` |
| `palette_provider` | `system_theme`, `theme_palette`, `random` |
| `quote_provider` | `csv`, `ai` |

---

## Themes (Mindsets)

Themes are not just aesthetic tweaks — they define **mental reference frames**.

Running `genwal theme use <name>` applies the theme's preset values directly into your `config.json` as a one-time macro. The pipeline runs entirely off the JSON, with no runtime file parsing.

Included themes:

- **stoic** — *Restraint, impermanence, control*
- **minimal** — *Clean, understated, clear*
- **terminal** — *Code, craft, iteration*

---

## Create Your Own Theme

Themes are Markdown files stored in `~/.local/share/genwal/themes/`.

```markdown
---
layout_hint: centered
palette_hint: dark
quote_style: concise
---
# Deep Work
Focus is the new IQ.
```

Apply it with `genwal theme use deep_work`. The frontmatter keys get written directly into your config.

---

## CLI Reference

```bash
# Generation
genwal run                         # Generate and apply wallpaper now (--preset)
genwal preview                     # Generate to /tmp, don't apply (--provider, --preset)

# Themes
genwal theme list                  # List available themes
genwal theme use <name>            # Switch active theme
genwal theme edit <name>           # Create/edit a theme file

# Configuration
genwal config get                  # Print full config as JSON
genwal config get <key>            # Print a specific value (supports dot.notation)
genwal config set <key> <value>    # Set a config key (with tab-completion!)
genwal config edit                 # Open config in $EDITOR

# Scheduling
genwal schedule list               # Show current schedule and status
genwal schedule set 08:00          # Set daily run time (HH:MM)
genwal schedule remove             # Remove the schedule
genwal schedule show               # Full systemd timer status

# Content
genwal content list                # List local goals/reminders/quotes
genwal content add "<text>"        # Add content (--type goal|reminder|...)
genwal content done <id>           # Toggle the display-only done flag
genwal content resolve             # Resolve configured content sources

# Scheduled auto-compose (disabled by default; systemd user timer)
genwal auto-compose status         # Show automation config and state
genwal auto-compose enable         # Enable and install user timer (--delay, --interval)
genwal auto-compose disable        # Disable and remove user timer
genwal auto-compose check          # One external-change check (used by timer)

# Optional MCP server (requires requirements-mcp.txt)
genwal mcp                         # Run stdio MCP server

# Utilities
genwal seed                        # Inspect the active deterministic seed
genwal palette preview             # Preview 5 color palette variations
genwal history                     # View generated wallpaper history
genwal history apply <N>           # Restore a previous wallpaper
genwal unset                       # Safely restore the original desktop wallpaper
genwal refresh <wallpaper_id>      # Refresh saved content over a new background (never applies; --display, --json)
genwal providers list              # List all registered providers
genwal doctor                      # Diagnose paths and config health
genwal logs                        # Tail the systemd service logs
genwal uninstall                   # Completely remove Gen-Wal
```

---

## Phase 4: Catalog, Current Background & Agent Access

- **Wallpaper catalog**: every created or composed wallpaper gets a stable
  `wp_<16 hex>` ID and lives under the XDG state directory. Generation,
  preview, and application are separate; applying by ID never regenerates.
- **Background sources**: generated, explicit image provider, user image file,
  or `current_desktop`. Local images are validated for format, size, and pixel
  limits.
- **Desktop-agnostic backends**: each desktop backend declares explicit
  capabilities (`read_current_wallpaper`, `resolve_local_background`,
  `apply_wallpaper`, `restore_configuration`, `display_info`,
  `multiple_displays`). Unsupported capabilities return structured errors
  rather than silent approximations. KDE Plasma and GNOME backends are
  included.
- **Compose over the current desktop**: `compose_current_wallpaper()` resolves
  your original desktop background, composes content over it, and saves a new
  ID without applying it. Repeated composition always uses the original
  background, never a Gen-Wal output. Backends resolve supported local
  backgrounds (for example KDE `org.kde.image` files and GNOME local URIs);
  dynamic plugins such as `org.kde.potd` and remote URLs return clear
  structured errors and are never flattened or replaced.
- **Safe restore**: Gen-Wal preserves the complete original desktop wallpaper
  configuration (including plugin identity, parameters, and raw plugin keys
  where the backend exposes them). `genwal unset` restores only if Gen-Wal's
  tracked wallpaper is still active.
- **Auto-compose**: opt-in scheduled detection of external wallpaper changes,
  delayed recomposition (default 60 minutes), fingerprint rechecks, stale-job
  cancellation, conditional apply, and crash recovery. `automation.mode`
  supports `configured` (existing behavior) and `background_only` (refresh the
  previously applied Gen-Wal wallpaper with its exact saved content, palette
  snapshot and resolved layout over the new background). Background-only
  refresh is also exposed manually through `genwal refresh` and the MCP
  `refresh_wallpaper` tool. See [docs/AUTOMATION.md](docs/AUTOMATION.md).
- **MCP server**: optional stdio server with wallpaper and content tools plus
  image/metadata resources. See [docs/MCP.md](docs/MCP.md).

Additional documentation:

- [Wallpaper Service & Desktop Backends](docs/WALLPAPER_SERVICE.md)
- [Content Layer](docs/CONTENT.md)
- [Composition Engine](docs/COMPOSITION.md)
- [Configuration Guide](docs/CONFIGURATION.md)
- [MCP Server](docs/MCP.md)
- [Scheduled Auto-Composition](docs/AUTOMATION.md)

---

## Uninstall

```bash
genwal uninstall
```

Or directly:

```bash
cd /path/to/gen-wal && ./uninstall.sh
```

---

## Developing

```bash
git clone https://github.com/nicemit/gen-wal
cd gen-wal
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python3 main.py run
```

---

## License

MIT

If you find this experiment interesting, a GitHub star helps others discover it.
