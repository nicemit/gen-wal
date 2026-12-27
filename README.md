# Gen-Wal

See your list of things on something you see every day.

Your desktop wallpaper.

Gen-Wal puts your goals, reminders and things you want to keep in mind right
on your Linux desktop wallpaper.

No app to open. No notifications to dismiss. Just a little reminder, where you
see it every day.

Website and documentation: **https://gen-wal.carboralabs.com**

Gen-Wal is an experiment I'm building for myself. I wanted a simple way to
keep the things that matter visible, instead of tucked away in another app or
forgotten in a list. So I started putting them on my wallpaper. It's still
evolving, and I'm sharing it in case someone else finds it useful too.

Gen-Wal does not replace a task manager, notes application or productivity
system. It makes information from your existing lists visible on your desktop
wallpaper. Goals, reminders and intentions are examples of things people might
want to keep visible. The `done` flag only changes how an item is displayed.

There are no accounts, analytics or tracking.

---

## What it does

Gen-Wal keeps a list and draws it onto a wallpaper.

- Stores goals, reminders, intentions, quotes or custom items in local JSON.
  Several content sources can be combined in order.
- Uses a procedural background, a local image, the current desktop wallpaper,
  or an optional image-generation provider.
- Offers five composition presets: `minimal`, `editorial`, `artistic`,
  `futuristic` and `photography`. Position, type size, spacing, margins and
  safe areas can be changed.
- Renders all text locally with Pillow, so the wording on the wallpaper is
  exact.
- Supports KDE Plasma and GNOME. `genwal unset` restores the original
  wallpaper while Gen-Wal's wallpaper is still active; `genwal restore` rolls
  back the last install or upgrade using the snapshot the installer saved.
- Works from the `genwal` CLI, and optionally from AI agents through MCP.
- Can run on a daily timer, and can recompose saved content when the desktop
  wallpaper is changed outside Gen-Wal.

Works without an API key. AI quotes and images are optional.

The website is a short overview. Installation, configuration and the full
command and MCP references are below and in the
[documentation](https://gen-wal.carboralabs.com/documentation.html).

---

## Desktop compatibility

| Desktop | Status | Notes |
| :--- | :--- | :--- |
| KDE Plasma | Supported | Plasma DBus API through `gdbus`/`busctl`; per-display wallpapers; display geometry from `kscreen-doctor`. Restores the original wallpaper plugin and its parameters. |
| GNOME | Supported | `gsettings org.gnome.desktop.background`. GNOME wallpaper settings are global, so selecting a non-primary display returns `unsupported_capability`. |
| Other desktops | Not supported | Generation and preview still work. Applying returns a structured `unsupported_desktop` error; nothing is changed. |

Current-desktop composition needs a wallpaper that resolves to a local image.
Dynamic plugins such as KDE's `org.kde.potd` and remote image URLs are reported
as unsupported and are never flattened or replaced.

---

## Installation

```bash
curl -fsSL https://gen-wal.carboralabs.com/install | bash
```

The installer always installs a published
[GitHub release](https://github.com/nicemit/gen-wal/releases), the latest stable
one by default, and never an unreleased branch. It:

1. Looks up the release (tags use the form `genwalv2.0.0`), prints the version it
   is installing, and stops with a clear error if the release does not exist.
2. On Debian/Ubuntu, installs `python3`, `python3-venv`, `python3-pip` and `curl`
   with `apt-get` if they are missing. On other distributions, install Python
   3.10+ and its `venv` module yourself first. Git is not needed.
3. Unpacks the release to `~/.gen-wal`, creates (or reuses) the virtual
   environment at `~/.gen-wal/venv` and installs `requirements.txt`.
4. Creates `~/.config/genwal/config.json` (mode `0600`, directory `0700`) and
   the starter goals document at `~/.local/share/genwal/content.json` on first
   install. Existing configuration, provider choice and API keys are kept on
   upgrades.
5. Asks up to three questions:
   `Install MCP support for AI agents such as OpenCode and Claude Code? [y/N]`,
   which image provider to use (1. OpenRouter, the default; 2. Pollinations;
   3. local procedural backgrounds), and that provider's API key. The key is
   typed without echo and stored only in `config.json`. Press Enter to skip it
   and add it later with `genwal ai key set`. Pollinations works without a key
   on its rate-limited free tier.
6. Installs a systemd user service and a daily timer (`gen-wal.timer`) at
   06:30, or your existing time on upgrades. Change it later with
   `genwal schedule set HH:MM`.
7. Installs the `genwal` command to `~/.local/bin` and bash completion.

Options (pass them after `bash -s --`):

```bash
curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --version 2.0.0   # a specific release
curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --mcp             # include MCP support
curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --yes --no-mcp --provider pollinations
```

| Option | Environment variable | Meaning |
| :--- | :--- | :--- |
| `--version X` | `GENWAL_VERSION` | Install release `X` instead of the latest stable release |
| `--mcp` / `--no-mcp` | `GENWAL_MCP=1` / `0` | Install (or skip) optional MCP support without asking |
| `--provider NAME` | | Image provider: `openrouter` (default), `pollinations` or `local` |
| `--schedule HH:MM` | `GENWAL_SCHEDULE` | Daily refresh time (default `06:30`, or the current schedule) |
| `--yes`, `--non-interactive` | `GENWAL_NONINTERACTIVE=1` | Never prompt; use options and defaults |

API keys are never taken from options or environment variables. Add them in
the installer prompt or later with `genwal ai key set --provider NAME`.

Without a terminal (for example in CI), the installer runs non-interactively:
OpenRouter is selected without a key on a fresh install, and MCP is skipped
unless `--mcp` or `GENWAL_MCP=1` is given. To update, run the same
command again. To uninstall, run `genwal uninstall`. `genwal --version` prints
the installed version.

Before installing or upgrading, the installer saves the current desktop
wallpaper and the existing Gen-Wal files under
`$XDG_STATE_HOME/genwal-restore`. To roll back to the wallpaper, state and
version from before the last install or upgrade, run `genwal restore`. This
snapshot is replaced by the next install or upgrade and is CLI-only (not an
MCP tool).

### Optional: MCP server

MCP support is optional and is only installed when you answer `y` to the
installer question or pass `--mcp`. It installs `requirements-mcp.txt` (the
official Python MCP SDK, `mcp>=2,<3`) into Gen-Wal's virtual environment and
prints setup snippets for OpenCode and Claude Code. To add it later:

```bash
curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --mcp
# or
~/.gen-wal/venv/bin/python -m pip install -r ~/.gen-wal/requirements-mcp.txt
genwal mcp    # stdio MCP server
```

Without MCP support, `genwal mcp` prints these install instructions instead of
a traceback. See [docs/MCP.md](docs/MCP.md) for client configuration.

---

## Quick start

```bash
genwal content list                         # Your goals and reminders
genwal content add "Protect focus time" --type goal
genwal content add "Call home" --type reminder
genwal preview --preset editorial           # Render without changing the desktop
genwal run                                  # Render and apply now
genwal history                              # History files with their catalog IDs
genwal unset                                # Restore your original wallpaper (Gen-Wal only)
genwal restore                              # Roll back the last install/upgrade, wallpaper and state
```

`genwal run` and `genwal preview` print the catalog ID of the new wallpaper.
Use it with `genwal refresh <id>` or any MCP tool.

---

## How it works

```
content sources ─► ContentDocument ─┐
                                    ├─► composition engine (Pillow) ─► catalog (wp_… ID)
background source ─► background ────┘                                   │
                                                          preview / apply / refresh
                                                                        │
                                       desktop backend (KDE Plasma, GNOME) ◄┘
```

1. **Content** is resolved from the configured content sources (by default the
   local `content.json`). Configs without content sources fall back to the
   legacy quote provider.
2. **Background** comes from the configured source: a generated image provider,
   a user image file, or the current desktop wallpaper.
3. **Composition** renders the content with the selected preset, safe areas and
   automatic contrast.
4. **Catalog** stores the image and metadata, including a versioned content plan
   for later refreshes, under a stable ID.
5. **Application** captures the current desktop configuration, applies the
   wallpaper, and records state for safe restoration.

The CLI (`src/cli.py`) and the MCP server (`src/mcp_server/`) are thin layers
over `WallpaperService` and `ContentService`. See
[docs/WALLPAPER_SERVICE.md](docs/WALLPAPER_SERVICE.md) for the full
architecture.

---

## Content

Content lives in `~/.local/share/genwal/content.json`. Items are generic text
(`goal`, `reminder`, `intention`, `quote` or custom) with a display-only `done`
flag. Multiple sources are combined in order through `content.sources`.

```bash
genwal content list [--active] [--type goal] [--json]
genwal content add "<text>" --type goal
genwal content update <id> --text "New text"
genwal content done <id> [--undo]
genwal content remove <id>
genwal content resolve [--all] [--json]    # The combined document used for rendering
genwal content enable                      # Opt an older config into local content
```

See [docs/CONTENT.md](docs/CONTENT.md).

## Composition

Visual settings live under `composition` in `config.json`, never in the content
document:

```json
{
  "composition": {
    "preset": "editorial",
    "position": { "horizontal": "right", "vertical": "bottom", "offset_y": -40 },
    "typography": { "heading_size": 44, "item_size": 26, "alignment": "right" },
    "spacing": { "margin_x": "6%", "item": 1.0 },
    "max_width": "40%",
    "columns": "auto",
    "safe_area": { "icons": { "side": "left", "size": 80 }, "dock": 72 },
    "contrast": { "enabled": true, "min_ratio": 4.5, "tone": "auto" }
  }
}
```

Presets: `minimal`, `editorial`, `artistic`, `futuristic` (alias `cyberpunk`)
and `photography`. Every value you leave out uses the preset's default. Text
sizes adapt to the display instead of scaling linearly, and on ultrawide
screens the text stays within a centred focus area instead of stretching
across the panel.

```bash
genwal composition show                          # Saved composition
genwal composition set position.horizontal right # left | center | right | "30%"
genwal composition set typography.item_size 26   # px at 1080p, adapted; "26px" = exact
genwal composition set spacing.margin_x 6%       # number, "Npx" or "N%"
genwal composition reset position                # Back to the preset default
genwal composition options                       # Every field, valid values and preset defaults
```

`genwal config set composition.<field> <value>` uses the same validation.
Override the preset for one run with `--preset`. Wallpapers already in the
catalog keep their own composition when refreshed. See
[docs/COMPOSITION.md](docs/COMPOSITION.md) for examples.

## Backgrounds

`background.kind` in `config.json` selects the default background:

| Kind | Meaning |
| :--- | :--- |
| `generated` | Use `image_provider` (default) |
| `image_provider` | Use a specific provider, e.g. `{"kind": "image_provider", "image_provider": "voronoi"}` |
| `user_file` | A local image, e.g. `{"kind": "user_file", "path": "/abs/photo.jpg"}` (read-only) |
| `current_desktop` | Compose over your current desktop wallpaper; the original is preserved |

## Catalog, history and refresh

Every wallpaper Gen-Wal creates is stored in the catalog under
`~/.local/state/genwal/wallpapers/<id>/` with its metadata. `genwal run` also
writes the familiar history file to `~/.cache/genwal/history/`, and
`genwal preview` writes `/tmp/genwal_preview_*.jpg`.

```bash
genwal history                     # History files, with catalog IDs where available
genwal history apply <N>           # Re-apply a history entry
genwal refresh <wallpaper_id>      # Same content and layout over the current background (never applies)
genwal compose --from <wallpaper_id>  # Updated content over that wallpaper's exact background (never applies)
genwal unset                       # Restore the original desktop wallpaper
genwal restore                     # Roll back the last install/upgrade, wallpaper and state
```

History files created before the catalog existed are still listed and applied by
path.

## Scheduled auto-compose

Disabled by default. When enabled, a systemd user timer checks for external
wallpaper changes and, after a delay, composes your content over the new
background (`configured` mode) or refreshes the last Gen-Wal wallpaper with its
exact saved content and layout (`background_only` mode).

```bash
genwal auto-compose enable --mode background_only --delay 60 --interval 15
genwal auto-compose status
genwal auto-compose disable
```

See [docs/AUTOMATION.md](docs/AUTOMATION.md).

## MCP server

`genwal mcp` exposes 20 tools (13 wallpaper, 7 content) and two resource
templates (`genwal://wallpapers/{id}/image` and `.../metadata`) over local stdio.
It has no network listener, no shell or raw config tools, and never returns API
keys. See [docs/MCP.md](docs/MCP.md).

---

## AI providers and privacy

Gen-Wal is local-first:

- Procedural backgrounds, content storage, composition and text rendering all
  run locally.
- **OpenRouter** is the default image provider. **Pollinations** is the
  alternative; it works without a key on a free tier (1024 px, a small
  watermark, about one image per 45 s) or with a key at up to 2048 px.
  **Local procedural** backgrounds need no network or key. OpenAI,
  OpenAI-compatible servers (such as LM Studio) and Ollama use the same
  adapter interface.
- Choose the provider during installation or at any time:

  ```bash
  genwal ai status                            # provider, image and text models, key state; never shows keys
  genwal ai configure                         # choose a provider and enter its key
  genwal ai provider openrouter|pollinations|local
  genwal ai model --list                      # the provider's current image models
  genwal ai model google/gemini-3.1-flash-image
  genwal ai model --text --list               # text models for AI quotes
  genwal ai key set --provider openrouter     # prompted without echo
  genwal ai key remove --provider openrouter
  ```

  Each provider keeps its own key, so switching never loses one.
- Provider selection and keys live only in `~/.config/genwal/config.json`
  (`ai.backend`, `ai.providers.<name>.api_key`). Environment variables such as
  `OPENROUTER_API_KEY` are not read. The CLI, the daily timer and the MCP
  server share this file.
- If the selected provider has no key, the daily run uses a local background
  and records why in the catalog. An explicit AI background request returns
  an error naming the provider and the missing key. Gen-Wal never switches
  to a different provider on its own.
- Your content is never placed in AI prompts or sent to image generation. All
  text is rendered locally after the background is created.

See [docs/AI_SETUP.md](docs/AI_SETUP.md).

---

## Configuration

Everything lives in `~/.config/genwal/config.json`:

```bash
genwal config get [key]            # Print config or one key (dot notation)
genwal config set <key> <value>    # e.g. genwal config set composition.preset minimal
genwal config edit                 # Open in $EDITOR
```

See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for every option.

## Themes

Themes are Markdown files with YAML frontmatter in
`~/.local/share/genwal/themes/`. `genwal theme use <name>` writes the
frontmatter values into `config.json`. Included: `stoic`, `minimal`,
`terminal`. Ready-made themes are in the
[gallery](https://gen-wal.carboralabs.com/gallery.html).

---

## CLI reference

```bash
# Generation and application
genwal run [--preset NAME]                     # Render, catalog and apply
genwal preview [--provider NAME] [--preset NAME]  # Render and catalog; never applies
genwal unset                                   # Restore the original desktop wallpaper
genwal restore                                 # Roll back the last install/upgrade, wallpaper and state (CLI-only)
genwal refresh <wallpaper_id> [--display SEL] [--json]  # Background-only refresh; never applies
genwal compose [--from ID] [--display SEL] [--json]     # Compose saved content; --from keeps ID's exact background and settings
genwal history [list]                          # History files with catalog IDs
genwal history apply <N>                       # Re-apply a history entry

# Content and layout
genwal content list|get|add|update|done|remove|resolve|providers|init|path|enable
genwal composition show|set KEY VALUE|reset [FIELD...]|options

# Optional AI
genwal ai status|configure|enable|disable
genwal ai provider openrouter|pollinations|local
genwal ai model [NAME] [--list|--reset] [--text] [--provider NAME]
genwal ai key set|remove --provider NAME        # key prompted without echo

# Automation
genwal auto-compose status|enable|disable|check   # alias: genwal automation

# Configuration and themes
genwal config get|set|edit|load
genwal theme list|use|edit|create
genwal providers list|create image|palette|quote NAME

# Scheduling (daily run)
genwal schedule list|set HH:MM|show|remove
genwal status                                  # systemd timer status
genwal logs                                    # Follow service logs

# Utilities
genwal mcp                                     # Optional stdio MCP server
genwal palette preview                         # Five palette variations
genwal seed                                    # Active deterministic seed
genwal doctor                                  # Paths and config health
genwal --version                               # Installed version
genwal uninstall                               # Remove Gen-Wal
```

---

## Documentation

| Document | Contents |
| :--- | :--- |
| [Configuration](docs/CONFIGURATION.md) | Every config option and the full CLI |
| [Content](docs/CONTENT.md) | Content model, sources, storage and CLI |
| [Composition](docs/COMPOSITION.md) | Presets, typography, safe areas, contrast, examples |
| [Wallpaper service](docs/WALLPAPER_SERVICE.md) | Architecture, catalog, backends, state, refresh |
| [Automation](docs/AUTOMATION.md) | Scheduled change detection and recomposition |
| [MCP server](docs/MCP.md) | Tools, resources, client setup, guarantees |
| [AI providers](docs/AI_SETUP.md) | Optional AI backends |
| [Custom providers](docs/CREATE_PROVIDER.md) | Write your own image, palette or quote provider |

The same documents are published at
[gen-wal.carboralabs.com/documentation.html](https://gen-wal.carboralabs.com/documentation.html).

---

## Development

```bash
git clone https://github.com/nicemit/gen-wal
cd gen-wal
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python3 src/cli.py preview                     # Run from the source tree

# Tests (base install; MCP tests are skipped)
python3 -m unittest discover -s tests -t .

# Tests including the MCP server
pip install -r requirements-mcp.txt
python3 -m unittest discover -s tests -t .
```

The website is the `docs/` directory, deployed to GitHub Pages by
`.github/workflows/pages.yml`, which also publishes `install.sh` as
`https://gen-wal.carboralabs.com/install`.

---

## License

MIT
