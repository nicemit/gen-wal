# Gen-Wal Configuration Guide

## Quick Setup

Use the CLI to inspect and modify your configuration without ever opening a file:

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

Gen-Wal is a simple daemon that fires once per day via systemd. The pipeline:

1. **Load Config** — Reads `~/.config/genwal/config.json` as the single source of truth.
2. **Derive Seed** — Generates a deterministic or random seed for the run.
3. **Generate Palette** — Creates a color scheme using the active palette provider.
4. **Apply Color Strategy** — Transforms the palette using seeded color theory rules.
5. **Fetch Content** — Resolves configured content sources (local goals/reminders by default for new installs), or falls back to the legacy quote provider.
6. **Generate Image** — Creates a procedural background (mesh, voronoi, waves, ribbons, reaction, aurora, etc.).
7. **Post-Processing** — Applies vignette and grain effects.
8. **Compose** — Renders the content document through the selected visual preset, adaptive layout, typography, safe areas, and automatic contrast handling.
9. **Set Wallpaper** — Updates the desktop background.

---

## Core Settings

| Key | Description | Options | Default |
| :--- | :--- | :--- | :--- |
| `theme` | Active theme name | any theme in `themes/` | `minimal` |
| `seed` | Generation seed mode | `auto`, `random`, or integer | `auto` |
| `color_mode` | Color variation intensity | `minimal`, `balanced`, `vibrant`, `wild` | `balanced` |
| `image_provider` | Background generator | `mesh`, `gradient`, `noise`, `flow`, `voronoi`, `aurora`, `waves`, `ribbons`, `reaction`, `ai` | `ai` |
| `palette_provider` | Color scheme source | `system_theme`, `theme_palette`, `random` | `system_theme` |
| `quote_provider` | Legacy quote source (when content sources are not configured) | `csv`, `ai` | `ai` |
| `content.sources` | Ordered composable content sources | list of provider names or `{provider, enabled, limit, types, options}` | none (legacy quotes) |
| `composition.layout` | Override top-level `layout` | `minimal`, `centered` | falls back to `layout` |
| `composition.preset` | Visual composition preset | `minimal`, `editorial`, `artistic`, `futuristic`, `photography` | derived from `layout` |
| `composition.show_title` | Render the content document title | `true`, `false` | `true` |
| `composition.include_done` | Include done items in resolved content | `true`, `false` | `false` |
| `composition.max_items` | Maximum combined content items | integer or `null` | `null` |
| `composition.typography` | Font family/weight, scale, spacing, alignment, wrapping | object | preset defaults |
| `composition.safe_area` | Margins and icon/dock/panel/taskbar zones | object | 5.5% base margin |
| `composition.contrast` | Automatic contrast, tone, scrim, shadow | object | enabled, ratio 4.5, auto tone |
| `layout` | Legacy composition strategy | `minimal`, `centered` | `minimal` |
| `layout_hint` | Layout hint from theme | `minimal`, `centered` | `minimal` |
| `palette_hint` | Palette hint from theme | `dark`, `light`, `warm`, `cool` | `dark` |
| `quote_style` | Quote style hint from theme | `stoic`, `concise`, `builder`, `zen`, `deepwork` | `stoic` |

---

## Resolution

```json
"resolution": {
  "width": 1920,
  "height": 1080
}
```

Set via CLI: `genwal config set resolution.width 2560`

---

## Image Providers

### Local (No Network Required)

| Provider | Description |
|---|---|
| `mesh` | Apple-style mesh gradients (default) |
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
| `ai` | AI-generated images via OpenRouter (`ai.backend` = `openrouter`) |

Switch providers: `genwal config set image_provider voronoi`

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

### CSV (Local, Default)

```json
"quote_provider": "csv",
"csv": {
  "file": "~/.local/share/genwal/quotes.csv"
}
```

CSV format: one quote per line.

### AI (OpenRouter, Default)

```json
"quote_provider": "ai",
"ai": {
  "backend": "openrouter",
  "api_key": "YOUR_OPENROUTER_API_KEY",
  "model": "google/gemma-4-31b-it:free"
}
```

Uses the OpenRouter chat API. The key can also come from `OPENROUTER_API_KEY`. Falls back to CSV if the request fails.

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
```

---

## Profiles

Profiles are `.md` files that define detailed **AI prompting templates** for quote or image generators. Unlike Themes (which are config presets), Profiles feed explicit instruction contexts directly into LLMs.

Profiles live in `~/.config/genwal/profiles/`.

### Profile Format

Profiles can contain a dynamic YAML frontmatter to override prompt templates layout:

```markdown
---
quote_prompt_template: "Act as a curator of wisdom. Select a specific quote relating to this focus. Max 15 words."
image_prompt_template: "Generate a visual description for a minimalist wallpaper. sparse, serious, quiet."
---
# My Profile

## Core Philosophy
This text describes your focus frame. The LLM interprets this context when generating quotes.
```

### Profile CLI Commands

```bash
genwal profile create <name>   # Generates a skeleton profile safely
```

To tell the pipeline to use your custom file, point your config to it:
```bash
genwal config set profile_path "~/.config/genwal/profiles/my_profile.md"
```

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
      "alignment": "left",
      "wrap": "normal",
      "scale": 1.0
    },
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

```bash
genwal content list --json
genwal content add "Review the week" --type reminder
genwal content done <id>
genwal content enable
```

---

## Background composition and auto-compose

Phase 4 adds a source-independent background preference and opt-in scheduled
auto-composition:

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

- `"generated"` — use configured procedural image providers (default)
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
stdio. It requires `mcp>=2,<3`; the base install works without it:

```bash
pip install -r requirements-mcp.txt
genwal mcp
```

See [MCP.md](MCP.md) for client configuration, tools, resource templates,
input limits, workflows, and security/privacy guarantees.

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
| `genwal run [--preset <name>]` | Generate and apply wallpaper now |
| `genwal preview [--provider <name>] [--preset <name>]` | Generate to `/tmp`, don't apply to OS |
| `genwal theme list` | List available themes |
| `genwal theme use <name>` | Switch active theme (writes to config) |
| `genwal theme edit <name>` | Create/edit a theme file |
| `genwal config get` | Print full config as JSON |
| `genwal config get <key>` | Print a specific value |
| `genwal config set <key> <val>` | Set any config key (dot.notation supported) |
| `genwal config edit` | Open config in `$EDITOR` |
| `genwal schedule list` | Show current schedule and status |
| `genwal schedule set <HH:MM>` | Set daily run time |
| `genwal schedule remove` | Remove the schedule |
| `genwal palette preview` | Preview 5 color palette variations |
| `genwal history` | View generated wallpaper history |
| `genwal history apply <N>` | Restore a previous wallpaper |
| `genwal content list` | List local content items (`--json`, `--active`, `--type`) |
| `genwal content add "<text>"` | Add a local content item (`--type`, `--id`, `--done`) |
| `genwal content update <id>` | Update text/type/done for an item |
| `genwal content done <id>` | Mark item done or `--undo` |
| `genwal content remove <id>` | Remove a local content item |
| `genwal content resolve` | Resolve combined content sources (`--all`, `--json`) |
| `genwal content enable [provider]` | Opt an existing config into a content source |
| `genwal content init` | Create the starter local goals file |
| `genwal content providers` | List registered content providers |
| `genwal auto-compose status` | Show auto-compose config/state (`automation` alias) |
| `genwal auto-compose enable` | Enable auto-compose and install user timer |
| `genwal auto-compose disable` | Disable auto-compose and remove user timer |
| `genwal auto-compose check` | Run one external-change check (`--json`, `--display`) |
| `genwal mcp` | Run optional stdio MCP server (requires `requirements-mcp.txt`) |
| `genwal providers list` | List all registered providers |
| `genwal seed` | Inspect the active deterministic seed |
| `genwal doctor` | Diagnose paths and config health |
| `genwal logs` | Tail systemd service logs |
| `genwal uninstall` | Completely remove Gen-Wal |
