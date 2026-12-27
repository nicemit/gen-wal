# Gen-Wal Configuration Guide

Gen-Wal stores its settings in `~/.config/genwal/config.json`. This guide lists
the options and the CLI commands that read and change them.

## Quick Setup

Use the CLI to inspect and change configuration:

```bash
genwal config get              # Print entire active config as JSON
genwal config get seed         # Get a single key
genwal config set seed random  # Set a key (tab-completion shows valid values)
genwal config set noise.opacity 0.5    # Dot-notation for nested keys
genwal config edit             # Open in $EDITOR
genwal config load '{"image_provider": "mesh"}' # Load/Merge full JSON config
```

Config file lives at: `~/.config/genwal/config.json`

---

## How It Works

`genwal run` is triggered daily by the `gen-wal.timer` systemd user timer (and
can be run manually). There is no long-running daemon. Each run:

1. **Load Config** — Reads `~/.config/genwal/config.json` as the single source of truth.
2. **Derive Seed** — Generates a deterministic or random seed for the run.
3. **Generate Palette** — Creates a color scheme using the active palette provider.
4. **Apply Color Strategy** — Transforms the palette using seeded color theory rules.
5. **Fetch Content** — Resolves configured content sources (local goals/reminders by default for new installs), or falls back to the legacy quote provider.
6. **Generate Background** — Creates a background with the configured image provider (procedural or AI), then applies vignette and grain.
7. **Compose** — Renders the content document with Pillow through the selected visual preset, adaptive layout, typography, safe areas, and automatic contrast handling.
8. **Catalog** — Stores the image and metadata under a stable `wp_…` ID and writes the history file.
9. **Apply** — Captures the current desktop wallpaper configuration and applies the new wallpaper through the desktop backend.

`genwal preview` performs steps 1–8 only and never changes the desktop.

---

## Core Settings

| Key | Description | Options | Default |
| :--- | :--- | :--- | :--- |
| `theme` | Active theme name | any theme in `themes/` | `minimal` |
| `seed` | Generation seed mode | `auto`, `random`, or integer | `auto` |
| `color_mode` | Color variation intensity | `minimal`, `balanced`, `vibrant`, `wild` | `balanced` |
| `image_provider` | Background generator | `mesh`, `gradient`, `noise`, `flow`, `voronoi`, `aurora`, `waves`, `ribbons`, `reaction`, `ai` | `ai` (new installs); `mesh` fallback |
| `palette_provider` | Color scheme source | `system_theme`, `theme_palette`, `random` | `system_theme` |
| `quote_provider` | Legacy quote source (when content sources are not configured) | `csv`, `ai` | `csv` |
| `content.sources` | Ordered composable content sources | list of provider names or `{provider, enabled, limit, types, options}` | `local_json` (new installs); none (legacy quotes) |
| `composition.layout` | Override top-level `layout` | `minimal`, `centered` | falls back to `layout` |
| `composition.preset` | Visual composition preset | `minimal`, `editorial`, `artistic`, `futuristic`, `photography` | derived from `layout` |
| `composition.show_title` | Render the content document title | `true`, `false` | `true` |
| `composition.include_done` | Include done items in resolved content | `true`, `false` | `false` |
| `composition.max_items` | Maximum combined content items | integer or `null` | `null` |
| `composition.typography` | Heading, item and secondary sizes, family, weight, line height, letter spacing, alignment, wrapping | object | preset defaults |
| `composition.position` | `horizontal` (`left`/`center`/`right`/`"N%"`), `vertical` (`top`/`center`/`bottom`/`"N%"`), `offset_x`, `offset_y` | object | preset defaults |
| `composition.spacing` | `margin_x`, `margin_y` (lengths), `item`, `section` (em) | object | preset defaults |
| `composition.max_width` | Maximum text block width (length) | number, `"Npx"`, `"N%"` or `null` | preset measure |
| `composition.columns` | Column layout | `auto`, `1`, `2`, `3` | `auto` |
| `composition.design_version` | Layout system | `2` (adaptive), `1` (original) | `2` |
| `composition.safe_area` | Extra insets and icon/dock/panel/taskbar zones | object | preset margins |
| `composition.contrast` | Automatic contrast, tone, scrim, shadow | object | enabled, ratio 4.5, auto tone |
| `layout` | Legacy composition strategy | `minimal`, `centered` | `minimal` |
| `layout_hint` | Layout hint from theme | `minimal`, `centered` | `minimal` |
| `palette_hint` | Palette hint from theme | `dark`, `light`, `warm`, `cool` | `dark` |
| `quote_style` | Quote style hint from theme | `stoic`, `concise`, `builder`, `zen`, `deepwork` | `stoic` |
| `background` | Default background source | `{"kind": "generated" \| "image_provider" \| "user_file" \| "current_desktop", ...}` | `{"kind": "generated"}` |
| `automation` | Scheduled auto-compose | see [Background composition and auto-compose](#background-composition-and-auto-compose) | disabled |
| `wallpaper_backend` | Desktop backend override | `auto`, `kde`, `gnome` | `auto` |

Defaults are the values in `config.example.json`, which the installer copies
(mode `0600`, in a `0700` directory). A fresh config selects OpenRouter as the
image provider (`image_provider: "ai"`, `ai.backend: "openrouter"`) and the
bundled quotes. Until an OpenRouter key is added with `genwal ai key set
--provider openrouter`, scheduled runs use the local `mesh` background and
record that in the catalog; explicit AI background requests return an error.
`genwal ai provider local` switches to local backgrounds only. This file is the
only source of provider selection and API keys; environment variables are not
read. See [AI_SETUP.md](AI_SETUP.md).

Composition lengths: a number is reference pixels on a 1080p display (adapted
to the actual display), `"40px"` is exact pixels and `"5%"` is a percentage of
the canvas width or height. Run `genwal composition options` for every field,
its valid values and each preset's defaults.

---

## Resolution

```json
"resolution": "auto"
```

`"auto"` (the default) renders generated backgrounds at the primary display's
native size, for example 3440x1440 on an ultrawide, so the desktop never
upscales a smaller image. When the display size can't be detected (no
supported desktop), Gen-Wal falls back to 1920x1080.

A fixed size is always honored instead:

```json
"resolution": {"width": 2560, "height": 1440}
```

```bash
genwal config set resolution auto        # match the display
genwal config set resolution 2560x1440   # fixed size
```

A `resolution` or `display` passed to an MCP call takes precedence for that
request. User image files and the
current desktop background keep their own size. Configs created before 2.1
contain a fixed `1920x1080`; switch them to `auto` for sharp output on larger
displays.

---

## Image Providers

### Local (No Network Required)

| Provider | Description |
|---|---|
| `mesh` | Deep tonal colour fields (fallback for unattended runs when the AI provider is unavailable) |
| `gradient` | Smooth linear/radial gradients |
| `noise` | Configurable geometric noise patterns |
| `flow` | Abstract vector field generative art |
| `voronoi` | Geometric Voronoi cell diagrams |
| `aurora` | Aurora borealis-style soft gradients |
| `waves` | Layered sine-wave shapes with transparency |
| `ribbons` | Elegant curved ribbon vector art |
| `reaction` | Gray-Scott reaction-diffusion cellular patterns |

### Remote

| Provider | Description |
|---|---|
| `ai` | AI-generated background from the provider in `ai.backend`: `openrouter` (default), `pollinations`, `openai`, `openai_compatible` or `ollama`. See [AI_SETUP.md](AI_SETUP.md). |

Switch providers with the CLI; stored keys of every provider are kept:

```bash
genwal ai provider openrouter            # or pollinations, openai, openai_compatible, ollama
genwal ai provider local                 # local procedural backgrounds
genwal config set image_provider voronoi # a specific local pattern
```

Provider keys and settings live in `ai.providers.<name>`:

```json
"image_provider": "ai",
"ai": {
  "backend": "openrouter",
  "providers": {
    "openrouter": {"api_key": "<set with genwal ai key set>", "image_model": "bytedance-seed/seedream-5-0-flash"},
    "pollinations": {"image_model": "flux"}
  }
}
```

Manage keys with `genwal ai key set --provider NAME` (prompted without echo, or
`--stdin`) and `genwal ai key remove --provider NAME`. `genwal config get` shows
stored keys as `<hidden>`, and `genwal config set` refuses `api_key` fields.

The AI prompt is built from the visual description, style, canvas shape and
text placement only. Your content is never included; all text is rendered
locally afterwards.

### Noise Provider Settings

```json
"noise": {
  "scale": 10,
  "opacity": 0.25,
  "style": "smooth"
}
```

`style` options: `smooth`, `blocky`

---

## Quote Providers

Quote providers are only used when no content sources are configured, or when
the configured sources return no visible items.

### CSV (Local)

```json
"quote_provider": "csv",
"csv": {
  "file": "~/.local/share/genwal/quotes.csv"
}
```

CSV format: one quote per line.

### AI (OpenRouter by default)

```bash
genwal ai key set --provider openrouter   # prompted without echo
genwal ai enable                          # picks a free model, sets quote_provider/image_provider to ai
genwal ai enable --quotes-only            # AI quotes only
genwal ai status
genwal ai disable [--forget-key]          # back to csv/mesh; keys are kept unless --forget-key
```

Quotes use the selected provider's text model (`ai.providers.openrouter.model`).
Providers without a text API (Pollinations, Ollama) leave quotes on the CSV
list, and `genwal ai status` reports it. Without a key, or if the request
fails, quotes come from the CSV list.

---

## Color Strategies

Gen-Wal applies seeded color theory transforms to the base palette each run.

| `color_mode` | Strategies Used |
|---|---|
| `minimal` | monochrome |
| `balanced` | analogous, complementary, accent |
| `vibrant` | complementary, triadic, analogous |
| `wild` | all strategies randomly |

Set via: `genwal config set color_mode vibrant`

---

## Themes

Themes are Markdown files in `~/.local/share/genwal/themes/` (or `themes/` in the repo). Running `genwal theme use <name>` reads the frontmatter and writes those values directly into `config.json`.

**Example `~/.local/share/genwal/themes/deep_work.md`:**

```markdown
---
layout_hint: centered
palette_hint: dark
quote_style: deepwork
---
# Deep Work
Focus is the new IQ.
```

```bash
genwal theme use deep_work   # Applies frontmatter keys into config.json
genwal theme list            # List all available themes
genwal theme edit deep_work  # Edit or create a theme
genwal theme create deep_work  # Create a theme template and open it
```

The older "profiles" feature has been merged into themes. `genwal profile
list|use|edit` is still accepted and forwards to `genwal theme`.

---

## Content and Composition

Content lives in `~/.local/share/genwal/content.json` (versioned JSON with
`title` and `items`; item keys: `id`, `type`, `text`, `done`). Layout/theme and
display selection live in config, never in the content document:

```json
{
  "content": {
    "sources": [
      { "provider": "local_json", "enabled": true, "limit": 5, "types": ["goal"] }
    ]
  },
  "composition": {
    "preset": "minimal",
    "show_title": true,
    "layout": "minimal",
    "include_done": false,
    "max_items": null,
    "typography": {
      "family": "sans",
      "item_size": 28,
      "heading_size": 40,
      "alignment": "left",
      "wrap": "normal"
    },
    "position": { "horizontal": "left", "vertical": "center", "offset_x": 0, "offset_y": 0 },
    "spacing": { "margin_x": "7%", "margin_y": "8.5%", "item": 0.9, "section": 1.1 },
    "max_width": null,
    "columns": "auto",
    "safe_area": {
      "icons": { "side": "left", "size": 80 },
      "dock": 60,
      "panel": 36
    },
    "contrast": {
      "enabled": true,
      "min_ratio": 4.5,
      "tone": "auto",
      "shadow": true
    }
  }
}
```

Multiple sources are combined in order. If no `content.sources` are configured
(existing installations), Gen-Wal keeps using `quote_provider`. New
installations copy `config.example.json` with `local_json` enabled and create
the starter goals file. See [CONTENT.md](CONTENT.md) for the full content
model, provider interface, service API, and compatibility notes, and
[COMPOSITION.md](COMPOSITION.md) for presets, typography, safe areas, contrast
handling, adaptive layouts, and visual examples.

Composition values are validated before they are saved, whether they come from
`genwal composition set`, `genwal config set composition.*`,
`genwal config load` or the MCP `set_wallpaper_preferences` tool:

```bash
genwal composition show
genwal composition set position.vertical bottom
genwal composition set typography.item_size 26
genwal composition reset position
genwal composition options
```

```bash
genwal content list --json
genwal content add "Review the week" --type reminder
genwal content done <id>
genwal content enable
```

---

## Background composition and auto-compose

The background source and the optional scheduled auto-composition are
configured separately from content and composition:

```json
{
  "background": {
    "kind": "generated"
  },
  "automation": {
    "enabled": false,
    "mode": "configured",
    "delay_minutes": 60,
    "check_interval_minutes": 15
  }
}
```

`background.kind` can be:

- `"generated"` — use the configured `image_provider` (default). Add
  `"prompt": "<scene description>"` (and optionally `style`, `backend`,
  `model`) to request an AI image of that scene; see
  [AI_SETUP.md](AI_SETUP.md#prompts)
- `"image_provider"` with `"image_provider": "<name>"` — use a specific image
  provider
- `"user_file"` with `"path": "/absolute/image.png"` — read-only local image
  background
- `"current_desktop"` — compose over the current desktop background (original
  background preserved; see [WALLPAPER_SERVICE.md](WALLPAPER_SERVICE.md))

Current-background composition depends on the active desktop backend's
declared capabilities (`resolve_local_background`). Supported backends resolve
their snapshot to a validated local image file; backends or wallpaper plugins
that do not expose a local image (for example dynamic KDE plugins such as
`org.kde.potd`, remote image URLs, or unsupported desktop integrations) report
structured unsupported-source or `unsupported_capability` errors and are never
flattened or replaced. See [WALLPAPER_SERVICE.md](WALLPAPER_SERVICE.md) for the
capability model.

Auto-compose is disabled by default, waits `delay_minutes` (default 60) after
detecting an external wallpaper change, rechecks the desktop, and only
automation applies the result. `automation.mode` selects what is applied:

- `"configured"` (default) composes configured/saved content over the new
  original background.
- `"background_only"` refreshes the previously applied Gen-Wal wallpaper using
  its exact saved content, palette snapshot and resolved layout. It requires a
  valid previous Gen-Wal wallpaper content plan and returns a structured
  `no_refresh_target` error otherwise; it never falls back to configured content.

It uses a systemd user oneshot/timer instead of a daemon:

```bash
genwal auto-compose status
genwal auto-compose enable                  # --mode configured|background_only --delay N --interval N --no-timer
genwal auto-compose disable
genwal auto-compose check --json
```

`genwal automation` is an alias. See [AUTOMATION.md](AUTOMATION.md) for the
state machine, stale-job/race/crash recovery, and safety details.

## MCP server (optional)

The optional MCP server exposes wallpaper and content tools to AI agents over
stdio. It requires `mcp>=2,<3`; the base install works without it. Answer `y`
to the installer's MCP question (or pass `--mcp`) to install the dependency,
and **make sure it is installed before connecting an agent** (the installer
reports `MCP : installed`). Installing the dependency does not register the
server; add a local stdio server named `genwal` that runs `genwal mcp` to your
MCP client (see below). Do not run `genwal mcp` directly in a terminal —
clients launch it and talk over stdio.

```bash
# install Gen-Wal: answer y to the optional MCP question
curl -fsSL https://gen-wal.carboralabs.com/install | bash

# or install/upgrade with MCP support directly
curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --mcp

# add MCP dependencies only, without re-running the installer
~/.gen-wal/venv/bin/python -m pip install -r ~/.gen-wal/requirements-mcp.txt
```

For example, in Claude Code:

```bash
claude mcp add gen-wal -- genwal mcp
```

Or for any agent:

```text
Add the Gen-Wal MCP server (https://github.com/nicemit/gen-wal) to my MCP configuration:
local stdio server "genwal", command "genwal", args ["mcp"], enabled.
Use ~/.local/bin/genwal if genwal is not on PATH. Leave other servers unchanged.
```

See [MCP.md](MCP.md) for OpenCode and other client setup, tools, resource
templates, input limits, workflows, and security/privacy guarantees.

---

## Scheduling

```bash
genwal schedule list           # Show current schedule and systemd status
genwal schedule set 08:00      # Set daily run time (validates HH:MM format)
genwal schedule remove         # Remove the timer entirely
genwal schedule show           # Full systemd debug output
```

---

## CLI Reference

| Command | Description |
| :--- | :--- |
| `genwal run [--preset <name>]` | Generate, catalog and apply a wallpaper now; prints its catalog ID |
| `genwal preview [--provider <name>] [--preset <name>]` | Generate and catalog to `/tmp/genwal_preview_*.jpg`; never applies. `--provider` takes an AI service (`openrouter`, `pollinations`, ...), `local` or a pattern for this run only |
| `genwal unset` | Restore the original desktop wallpaper (only while Gen-Wal's wallpaper is active) |
| `genwal restore` | Restore the wallpaper, Gen-Wal state and previous version saved before the last install or upgrade (CLI-only) |
| `genwal refresh <wallpaper_id>` | Background-only refresh into a new catalog ID; never applies (`--display`, `--json`) |
| `genwal compose [--from <wallpaper_id>]` | Saved content over the current background, or over a catalog wallpaper's exact background and settings; new catalog ID, never applies (`--display`, `--json`) |
| `genwal theme list` | List available themes |
| `genwal theme use <name>` | Switch active theme (writes to config) |
| `genwal theme edit <name>` | Create/edit a theme file |
| `genwal theme create <name>` | Create a theme template |
| `genwal config get` | Print full config as JSON |
| `genwal config get <key>` | Print a specific value |
| `genwal config set <key> <val>` | Set any config key (dot.notation supported) |
| `genwal config edit` | Open config in `$EDITOR` |
| `genwal config load <file-or-json>` | Merge a JSON config |
| `genwal schedule list` | Show current schedule and status |
| `genwal schedule set <HH:MM>` | Set daily run time |
| `genwal schedule show` | Full systemd timer status |
| `genwal schedule remove` | Remove the schedule |
| `genwal palette preview` | Preview 5 color palette variations |
| `genwal history` | List history files, with catalog IDs where available |
| `genwal history apply <N>` | Re-apply a history entry (by catalog ID when available, otherwise by path) |
| `genwal content list` | List local content items (`--json`, `--active`, `--type`) |
| `genwal content get <id>` | Show one item (`--json`) |
| `genwal content add "<text>"` | Add a local content item (`--type`, `--id`, `--done`) |
| `genwal content update <id>` | Update text/type/done for an item |
| `genwal content done <id>` | Mark item done or `--undo` |
| `genwal content remove <id>` | Remove a local content item |
| `genwal content resolve` | Resolve combined content sources (`--all`, `--json`) |
| `genwal content enable [provider]` | Opt an existing config into a content source |
| `genwal content init` | Create the starter local goals file |
| `genwal content providers` | List registered content providers |
| `genwal content path` | Print the local content file path |
| `genwal auto-compose status` | Show auto-compose config/state (`automation` alias) |
| `genwal auto-compose enable` | Enable auto-compose and install user timer |
| `genwal auto-compose disable` | Disable auto-compose and remove user timer |
| `genwal auto-compose check` | Run one external-change check (`--json`, `--display`) |
| `genwal composition show` | Show saved composition preferences (`--json`) |
| `genwal composition set <key> <value>` | Set a composition value, e.g. `position.horizontal right` |
| `genwal composition reset [field...]` | Reset fields (or everything) to preset defaults |
| `genwal composition options` | List every composition field, valid values and preset defaults |
| `genwal ai status` | Show the image provider and model, the quote source and text model, whether the key is set, available providers, problems and fallback state (`--json`, `--short`); never shows keys |
| `genwal ai configure` | Interactively choose the provider and enter its key (`--provider`, `--no-key`) |
| `genwal ai provider [NAME]` | Show or switch the provider: `openrouter`, `pollinations`, `openai`, `openai_compatible`, `ollama`, `local`; keys are kept |
| `genwal ai model [NAME] [--provider NAME] [--text]` | Show or set a provider's image model, or its text model for AI quotes with `--text` (`--list` shows the provider's catalog, `--reset` restores the default, `--force` skips the catalog check) |
| `genwal ai key set [--provider NAME]` | Add or replace a provider key, prompted without echo (`--stdin` for scripts) |
| `genwal ai key remove [--provider NAME]` | Delete a provider key; the selected provider does not change |
| `genwal ai enable [--provider NAME]` | Use AI for images and, where supported, quotes (`--quotes-only`, `--images-only`, `--no-model-lookup`) |
| `genwal ai disable` | Use local images and quotes again; keys are kept unless `--forget-key` |
| `genwal mcp` | Run optional stdio MCP server (requires `requirements-mcp.txt`) |
| `genwal providers list` | List every image, quote and palette provider, AI services included, with their models and key state; `*` marks the ones in use |
| `genwal providers create <image\|palette\|quote> <name>` | Scaffold a user provider |
| `genwal seed` | Inspect the active deterministic seed |
| `genwal doctor` | Diagnose paths and config health |
| `genwal status` | Show the daily systemd timer status |
| `genwal logs` | Tail systemd service logs |
| `genwal uninstall` | Completely remove Gen-Wal |
| `genwal --version` | Print the installed version |
