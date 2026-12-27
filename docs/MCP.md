# Gen-Wal MCP Server

Gen-Wal can expose its wallpaper and content services to AI agents through the
Python MCP SDK (`mcp>=2,<3`). The server is a local stdio process: it
validates transport-level input limits, delegates to `WallpaperService` and
`ContentService`, and returns structured JSON results. It provides 20 tools
(13 wallpaper tools and 7 content tools) and 2 resource templates.

The MCP server and the CLI share the same catalog and services. A wallpaper
created with `genwal run` or `genwal preview` has a catalog ID that works with
every MCP tool, and IDs created through MCP work with `genwal refresh`.

MCP support is **optional**. Base Gen-Wal installs, the CLI, and all existing
tests work without the `mcp` package.

## Install

The installer asks `Install MCP support for AI agents such as OpenCode and
Claude Code? [y/N]`. Answer `y` (or pass `--mcp`, or set `GENWAL_MCP=1` for
non-interactive installs) to install `requirements-mcp.txt` into
`~/.gen-wal/venv` and verify the SDK imports. Declining installs no MCP
dependencies. The installer then prints the OpenCode, Claude Code and generic
agent-prompt setup shown below.

**Install MCP before connecting an agent.** Confirm the installer reports
`MCP : installed`; if it says not installed, run the installer again with
`--mcp` before registering the server with your client.

```bash
# install Gen-Wal: answer y to the MCP prompt
curl -fsSL https://gen-wal.carboralabs.com/install | bash

# or install/upgrade with MCP support non-interactively
curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --mcp

# add MCP dependencies only, without re-running the installer
~/.gen-wal/venv/bin/python -m pip install -r ~/.gen-wal/requirements-mcp.txt
```

MCP clients keep the server process they started, so after upgrading Gen-Wal
reconnect or restart the `gen-wal` server in your client to pick up new tools,
schemas and instructions.

From a source checkout with an activated virtual environment:

```bash
pip install -r requirements-mcp.txt     # installs mcp>=2,<3
```

### Server entrypoint

`genwal mcp` is the stdio server entrypoint that MCP clients launch. It is not
the command to register the server with a client, and running it directly in a
terminal just waits for MCP input on stdin. Add the server using one of the
client setups below.

`genwal mcp` uses the MCP SDK's stdio transport only. It exposes no HTTP,
WebSocket, or network listener, and writes server diagnostics to stderr. If
the optional package is missing, `genwal mcp` exits with code `1` and prints the
exact command to install it into Gen-Wal's environment.

### OpenCode

Add a local MCP server entry to your OpenCode config (`opencode.json`):

```json
{
  "mcp": {
    "genwal": {
      "type": "local",
      "command": ["genwal", "mcp"],
      "enabled": true
    }
  }
}
```

The `genwal` command installed to `~/.local/bin` already runs Gen-Wal with
`~/.gen-wal/venv`. If your MCP client does not inherit a `PATH` that includes
`~/.local/bin`, use the absolute path (for example
`["/home/you/.local/bin/genwal", "mcp"]`).

### Claude Code

```bash
claude mcp add gen-wal -- genwal mcp
```

Use the absolute path (`~/.local/bin/genwal`) if `~/.local/bin` is not on the
`PATH` Claude Code sees.

### Any AI agent

Paste this prompt into any agent that can edit MCP configuration:

```text
Add the Gen-Wal MCP server (https://github.com/nicemit/gen-wal) to my MCP configuration:
local stdio server "genwal", command "genwal", args ["mcp"], enabled.
Use ~/.local/bin/genwal if genwal is not on PATH. Leave other servers unchanged.
```

### Other MCP clients

Any client that supports stdio MCP servers can launch `genwal mcp`. For
example:

```json
{
  "mcpServers": {
    "genwal": {
      "command": "genwal",
      "args": ["mcp"]
    }
  }
}
```

## Behavior

- **Text-to-image is a background request**: `create_wallpaper` or
  `preview_wallpaper` with `background: {kind: "generated", prompt: "..."}`
  generates a new AI image from that description, then renders your text over
  it. There is no separate image tool; `set_wallpaper` applies the result.
- **Separated operations**: generation, preview, and composition never apply a
  wallpaper or mutate the desktop. Applying is an explicit `set_wallpaper`
  call with a catalog wallpaper ID, and it never regenerates the image.
- **Safe restore**: `unset_wallpaper` restores the saved original desktop
  snapshot (plugin identity, parameters, and settings) only while Gen-Wal's
  tracked wallpaper is still active. External changes are left untouched.
  `genwal restore` (full rollback to the state saved before the last
  install/upgrade) is CLI-only and intentionally not exposed as an MCP tool.
- **Transient vs. saved content**: passing `title`, `items`, or `types` (or
  `content_mode: "transient"`) builds an in-memory content document for that
  request only. It never writes or modifies `content.json`. `content_mode:
  "saved"` (the default when no transient fields are given) uses configured
  content sources.
- **Current background**: `compose_current_wallpaper` always composes over the
  original desktop background, never over a previous Gen-Wal output. Repeated
  compositions keep producing new catalog IDs over the same original source.
  External wallpaper changes are detected and become the new original source.
- **Structured results**: successful calls return structured JSON with
  `ok: true`, wallpaper ID, image path, resolution, preset, content summary,
  background metadata, and generation/application statuses. Failures return
  `{"ok": false, "error": "<code>", "message": "..."}` instead of crashing the
  server.

## Tools

### Wallpaper tools

| Tool | Purpose |
| :--- | :--- |
| `get_wallpaper` | Get a catalog wallpaper by ID, or current wallpaper/desktop status when `wallpaper_id` is omitted. |
| `create_wallpaper` | Generate and catalog a wallpaper without applying it. Supports saved content, transient content, presets, preferences, background selection, resolution, and display. |
| `preview_wallpaper` | Preview an existing wallpaper ID without regenerating it, or render a new preview. Returns structured JSON plus an MCP image content block (JPEG). Never applies. |
| `set_wallpaper` | Apply an existing catalog wallpaper by ID. Does not regenerate and preserves the original desktop configuration for restore. |
| `unset_wallpaper` | Restore the original desktop wallpaper configuration. Returns a safe no-op result when no Gen-Wal state exists or the desktop changed externally. |
| `get_display_info` | List connected displays, resolutions, primary/selected display, and backend capabilities. Selecting a display the backend cannot address returns `unsupported_capability`. |
| `get_wallpaper_preferences` | Read composition (position, typography, spacing, max width, columns, safe area, contrast, design version), resolution, background, automation (including mode), and preset preferences. `include_options: true` adds `composition_options`: every field with its valid values, units and per-preset defaults. Never returns AI/provider API keys or other secrets. |
| `set_wallpaper_preferences` | Validate and persist preference updates: `position`, `typography`, `spacing`, `max_width`, `columns`, `design_version`, `preset`, `show_title`, `include_done`, `max_items`, `safe_area`, `contrast`, `resolution`, `background` (as named arguments or one `updates` object). Nested objects merge with saved values. Uses the same validation as the CLI and config file. Secrets, content source configuration, and other config fields cannot be written. |
| `reset_wallpaper_preferences` | Reset composition fields (`fields: ["position", "typography.item_size"]`) or every composition field to preset defaults. |
| `list_presets` | List available composition presets and their visual settings. |
| `get_current_background` | Read-only inspection of the active background, original source, effective source, ownership, capabilities, and desktop snapshot. Unsupported dynamic wallpaper plugins, remote sources, and missing backend capabilities return a structured error and are never modified. |
| `compose_current_wallpaper` | Compose content over the current original background, save a new catalog wallpaper ID, and do not apply it. With `source_wallpaper_id`, compose over that catalog wallpaper's exact background and visual settings instead (see [Update an existing wallpaper](#update-an-existing-wallpapers-content)). |
| `refresh_wallpaper` | Refresh an existing catalog wallpaper's exact saved content, palette, typography and layout over a new background. Accepts optional `background` and `display`; saves a new catalog ID with image/metadata resource URIs and never applies it. |

### Content tools

| Tool | Purpose |
| :--- | :--- |
| `get_content` | Get one local content item by `item_id`, or resolve the content document used for compositions (with optional type/done/limit filters). |
| `list_content` | List editable items from the local content store with optional type, done, and limit filters. |
| `update_content` | Update `text`, `type`, and/or `done` for a local content item. |
| `add_content` | Add an item (`text`, optional `type`, `id`, `done`) to the local content store. |
| `remove_content` | Remove a local content item by ID. |
| `set_content_done` | Set the display-only `done` flag on a local content item. |
| `list_content_sources` | List configured content sources and registered providers (read-only; provider option values are not exposed). |

Content tools reuse the same content models, validation, provider registry,
and atomic locked local store. `done` is display-only; there are no task
management features.

### Key input shapes

`create_wallpaper` and `compose_current_wallpaper` (and `preview_wallpaper` for
new previews) accept:

```json
{
  "title": "Optional transient title",
  "items": ["Text item", {"text": "Typed item", "type": "reminder"}],
  "types": ["goal", "reminder"],
  "content_mode": "saved",
  "preset": "editorial",
  "preferences": {
    "show_title": true,
    "max_items": 6,
    "position": {"horizontal": "right", "vertical": "bottom", "offset_y": -40},
    "typography": {"heading_size": 44, "item_size": 26},
    "spacing": {"margin_x": "6%", "item": 1.0},
    "max_width": "40%",
    "columns": "auto"
  },
  "background": {"kind": "generated"},
  "resolution": {"width": 2560, "height": 1440},
  "display": null
}
```

- `content_mode`: `"saved"` or `"transient"`. Supplying `title`/`items`/`types`
  implies transient mode and cannot be combined with `content_mode: "saved"`.
- `resolution`: `{"width": W, "height": H}`, `"WxH"`, or explicit `width` and
  `height`. Do not combine `resolution` with `width`/`height`.
- `display`: a display ID, name, or index selector; its native resolution is
  used when no explicit resolution is given.
- With neither `resolution` nor `display`, generated backgrounds use the
  configured `resolution`; the default `"auto"` matches the primary display.
- `preferences` override composition fields for that request only and never
  change saved preferences: `preset`, `show_title`, `include_done`,
  `max_items`, `typography`, `position`, `spacing`, `max_width`, `columns`,
  `safe_area`, `contrast`, `design_version`, `layout`, `theme`. Nested objects
  are merged over the saved preferences, and values are validated exactly like
  `set_wallpaper_preferences`. Lengths are numbers (reference pixels at 1080p,
  adapted to the display), `"Npx"` (exact) or `"N%"` (of the canvas); see
  [COMPOSITION.md](COMPOSITION.md#position-sizes-margins-and-spacing).
- The full composition used for a wallpaper is stored in its content plan, so
  `refresh_wallpaper` re-renders with the same layout even after preferences
  change.

Background request kinds:

```json
{"kind": "generated"}
{"kind": "generated", "prompt": "fog over a pine valley at dawn", "style": "landscape"}
{"kind": "image_provider", "image_provider": "mesh"}
{"kind": "user_file", "path": "/absolute/path/wallpaper.png"}
{"kind": "current_desktop"}
```

`image_provider` is one of the procedural patterns `mesh`, `gradient`, `noise`,
`flow`, `voronoi`, `aurora`, `waves`, `ribbons` or `reaction`, or `ai`.
`generated` without a prompt uses the configured default provider; if that is
`ai` and it is unavailable, it falls back to `mesh` and records the reason in
`background.generation.fallback`.

A `prompt` (alias `description`, at most 600 characters) requests an AI image
of that scene. It describes only the visual scene: Gen-Wal expands it with
lighting, depth, palette, aspect ratio, and negative space where the text will
sit, and always asks for background art without text or logos. The wallpaper's
own goals, reminders and title must not appear in it (`ContentError`). Optional
fields: `style` (`landscape`, `architecture`, `abstract`, `scifi`, `minimal`),
`backend` (`openrouter`, `pollinations`, `openai`, `openai_compatible`,
`ollama`) and `model`. Without `backend` the provider configured with
`genwal ai provider` is used; MCP has no provider settings or credentials of
its own, and a `backend` override uses that provider's key from the same
config file. With an explicit prompt a provider failure is returned as
`image_provider_unavailable` or `image_generation_failed`, never a silent
fallback. The error's `details` name the `provider` and the `reason`, such as
`no OpenRouter API key is configured. Add one with: genwal ai key set
--provider openrouter`; keys are removed from every message. The result's `background.generation` records the backend, model,
expanded prompt, seed, request size and any limitations; the image itself is
kept as `background.png` in the catalog entry, so revisions and refreshes reuse
it without regenerating. See [AI_SETUP.md](AI_SETUP.md).

For `user_file` and `current_desktop` photographs, when no horizontal position
or alignment is given, Gen-Wal measures detail on each side of the image and
moves the text block to the calmer side; the decision is recorded in
`background.placement`. Explicit positioning always wins.

Image files must be local JPEG, PNG, or WEBP files within the size and pixel
limits (50 MiB / 50 megapixels). Remote image URLs are rejected.

### Input limits and validation

The MCP boundary enforces conservative limits in addition to service
validation:

- At most 100 transient items and 20 type names.
- Title at most 300 characters; item text at most 2000 characters; item IDs
  at most 80 characters; type names at most 40 characters.
- Transient content payload at most 128 KiB; preference payloads at most
  64 KiB.
- Wallpaper IDs must match `wp_<16 hex>`; path traversal and malformed IDs are
  rejected with `invalid_wallpaper_id`.
- Unknown item fields, null bytes, unknown preference fields, invalid presets,
  oversized resolutions, disallowed background kinds, and unsupported desktop
  sources are rejected with structured errors.

## Resources

For catalog wallpapers, the server exposes resource templates:

| URI | MIME type | Content |
| :--- | :--- | :--- |
| `genwal://wallpapers/{wallpaper_id}/image` | `image/jpeg` | The catalog JPEG image bytes. |
| `genwal://wallpapers/{wallpaper_id}/metadata` | `application/json` | The catalog metadata JSON (IDs, paths, resolution, preset, content summary, background metadata, statuses). |

Both templates validate the wallpaper ID and require an existing catalog entry.

## Typical workflows

### Transient content, preview, then apply

1. `create_wallpaper` with `title`/`items` and optionally `preset`.
2. Inspect the returned `wallpaper_id`, `image_path`, `resolution`,
   `content_summary`, and statuses.
3. Optionally `preview_wallpaper` with `wallpaper_id` to get an image content
   block without regenerating or applying.
4. `set_wallpaper` with that `wallpaper_id` to apply it.
5. `unset_wallpaper` to restore the captured original background.

### Describe a wallpaper in natural language

A user asks: "make me a wallpaper of a misty Nordic fjord with my three goals
for this week on the right, and put it on my desktop".

1. `get_display_info` for the native resolution (or pass `display`).
2. `create_wallpaper` with the user's exact items, the layout, and a visual
   description only:

   ```json
   {
     "title": "This week",
     "items": ["Finish the grant draft", "Two long runs", "Call the landlord"],
     "preset": "editorial",
     "preferences": {"position": {"horizontal": "right"}},
     "background": {"kind": "generated", "prompt": "misty Nordic fjord at blue hour, still water", "style": "landscape"}
   }
   ```

Gen-Wal builds the prompt (asking for calm space on the right), generates
the background, renders the items exactly with Pillow, and catalogs the
result without applying it. `background.generation.description` keeps the
scene you asked for and `background.generation.prompt` the exact text sent.
Unknown background keys are rejected with a message naming them, so a typo
such as `promt` fails loudly instead of being ignored.
3. `preview_wallpaper` with the returned `wallpaper_id` and show it.
4. `set_wallpaper` only when the user asks to apply it.

To change the text later without generating a new picture, use
`compose_current_wallpaper` with `source_wallpaper_id`.

### Use an image the agent generated itself

An agent with its own image tool can save the picture locally (for example
`~/Pictures/fjord.png`) and pass `{"kind": "user_file", "path": "..."}`. Gen-Wal
validates the file (local JPEG, PNG or WEBP within the limits), composes the
text and catalogs it. No Gen-Wal API key is involved. Do not put the user's
content into the image prompt you give your own tool either.

### Saved content

1. Use the content tools (`list_content`, `add_content`, `update_content`,
   `set_content_done`, `remove_content`) or `genwal content ...` to edit local
   content.
2. `create_wallpaper` with `content_mode: "saved"` (or no transient fields).
3. Apply by ID with `set_wallpaper`.

### Compose over the current desktop background

1. `get_current_background` to verify the source is supported.
2. `compose_current_wallpaper` with saved or transient content. A new
   wallpaper ID is saved and is **not** applied.
3. `set_wallpaper` with the new ID when ready.
4. Future `compose_current_wallpaper` calls continue to use the original
   background, even while a Gen-Wal composition is active.

### Update an existing wallpaper's content

1. `get_wallpaper` (no ID) to find the active `wallpaper_id`, or pass a
   catalog ID to inspect it.
2. Edit content with `update_content` (or the other content tools).
3. `compose_current_wallpaper` with `source_wallpaper_id` set to that ID. The
   source is the template: its exact pre-text background, seed, palette
   snapshot, preset, typography, position, spacing, margins, safe areas,
   resolution, render context and display are reused, and nothing is fetched
   or regenerated. Content comes from saved content, or from `title`/`items`/
   `types` to change only this wallpaper without touching `content.json`.
   `preset`, `preferences`, `width`/`height`/`resolution` and `display` cannot
   be combined with `source_wallpaper_id`.
4. Optionally `preview_wallpaper` with the new ID, then `set_wallpaper` to
   apply it. The source entry is never modified, so `set_wallpaper` with the
   old ID rolls back.

The new entry records `revision_of` (the source ID) and `revision`
(`content_source`, `content_changed`, `layout_reused`, `background_preserved`,
`background_snapshot`, `seed`). Unchanged content replays the source layout
exactly; changed content keeps the source's style (tone, text and accent
colors) and lays the new text out with the same composition settings.

The exact background comes from the catalog: procedural and image-provider
backgrounds are stored losslessly as `background.png` in the entry directory,
and local file backgrounds (desktop or user file) are referenced by path and
SHA-256. A missing or changed background is reported as
`source_background_changed`; entries with procedural backgrounds created
before background snapshots existed report `source_background_unavailable`
(use `refresh_wallpaper` or `create_wallpaper` for those).

### Background-only refresh

1. Create/apply a wallpaper (or use an existing catalog wallpaper ID).
2. Optionally change the desktop background externally, or pass an explicit
   `background` object to `refresh_wallpaper`.
3. Call `refresh_wallpaper` with the source `wallpaper_id` (and optional
   `display`). The service preserves the exact saved content snapshot, palette,
   typography and resolved layout, saves a **new** wallpaper ID, and returns
   the new image/metadata resource URIs. It never applies automatically and
   never reads or mutates the saved content store.
4. Apply the new ID explicitly with `set_wallpaper` when ready.

## Background sources and desktop support

See [WALLPAPER_SERVICE.md](WALLPAPER_SERVICE.md) for the full desktop backend
capability model, background source model, and restore semantics. Gen-Wal is
desktop-agnostic; each backend declares which capabilities it supports.

Backends report a `capabilities` map with these keys:
`read_current_wallpaper`, `resolve_local_background`, `apply_wallpaper`,
`restore_configuration`, `display_info`, and `multiple_displays`. Operations
that require an unavailable capability return a structured
`unsupported_capability` error with `capability` (and backend id) instead of
silently falling back.

- **KDE Plasma**:
  - Supported: `org.kde.image` with a local file (`file://...` or absolute
    path). The snapshot preserves the plugin identity, cleaned parameters, and
    the original `raw_parameters` for restore.
  - Unsupported: dynamic wallpaper plugins such as `org.kde.potd` return
    `unsupported_wallpaper_plugin`; remote `org.kde.image` URLs return
    `unsupported_remote_source`; missing/invalid images return
    `missing_file`, `invalid_image`, or related codes. Gen-Wal never flattens
    or replaces dynamic plugin configurations and never modifies provider
    files.
  - Multi-display support is advertised only when `kscreen-doctor` is
    available; without it KDE falls back to Plasma's primary/global screen 0
    and reports `multiple_displays: false`.
- **GNOME**: local `file://`/absolute image URIs are supported; remote URIs
  return `unsupported_remote_source`. GNOME applies one global wallpaper, so
  it reports `multiple_displays: false`; selecting a secondary display for
  apply, compose, restore, current-background inspection, or display
  selection returns `unsupported_capability`.
- **Future backends**: declare only implemented capabilities. The base
  implementation defaults undeclared capabilities to `false`. Backends whose
  snapshots do not expose a local image return structured unsupported errors
  instead of being assumed composable.

## Automation (scheduled composition)

Scheduled auto-compose is separate from MCP and drives the same services. It
is disabled by default and uses a lightweight systemd user timer. It supports
`configured` and `background_only` modes; `refresh_wallpaper` exposes the same
background-only refresh operation manually. See [AUTOMATION.md](AUTOMATION.md).

## Security and privacy

- **Local stdio only**: no network listener or custom JSON-RPC server; `mcp`
  SDK is imported lazily. `genwal mcp` fails clearly without the optional
  package.
- **No arbitrary execution**: MCP exposes no shell, provider-installation, or
  raw config-file editing tools. Preferences updates are whitelisted.
- **Managed outputs**: generated wallpapers are written only to the Gen-Wal
  catalog under the XDG state directory. Image paths supplied as user
  backgrounds are validated read-only and never modified.
- **Secrets stay private**: `get_wallpaper_preferences` and preference writes
  never expose or modify `ai`, LLM, Hugging Face, or provider secrets. Provider
  option values are not returned by `list_content_sources`. Error messages and
  `background.generation` never contain API keys. Keys are managed only with
  `genwal ai key set|remove` in a terminal.
- **One configuration**: the MCP server reads `~/.config/genwal/config.json`,
  the same file as the CLI and the daily timer. It does not read API keys or
  provider selection from environment variables, so the `env` block of an
  agent's MCP entry needs no credentials.
- **Personal content stays local**: saved and transient content is rendered
  locally by the composition engine. Personal content is never included in
  provider environment signals or sent to external image generation. With
  configured content sources, the external AI quote provider is skipped.
- **Read-only operations do not mutate the desktop**: `get_*`, `list_*`,
  `create_wallpaper`, `preview_wallpaper`, `compose_current_wallpaper`,
  `refresh_wallpaper`, `list_presets`, and all content read tools never apply
  wallpapers or change desktop configuration.
- **Restore safety**: `unset_wallpaper` restores only when Gen-Wal's tracked
  wallpaper is still active; external changes win.

## Error codes

Common structured error codes include:

- `invalid_input`, `payload_too_large`, `invalid_resolution`
- `invalid_wallpaper_id`, `wallpaper_not_found`
- `invalid_content`, `content_not_found`
- `missing_file`, `invalid_image`, `image_too_large`, `unsupported_format`
- `unsupported_desktop`, `unsupported_capability`, `display_not_found`,
  `backend_error`
- `unsupported_wallpaper_plugin`, `unsupported_remote_source`,
  `unsupported_source`
- `content_plan_unavailable`, `invalid_content_plan`
- `state_error`, `io_error`, `apply_failed`, `job_cancelled`

Every error result includes a non-empty `message`; resource reads raise an MCP
error containing the code and message.
