# Wallpaper Service and Desktop Backends

Wallpaper generation, cataloging, application and restoration live in
application services shared by the CLI and the MCP server, behind a desktop
backend boundary. Each desktop integration is a backend implementing the same
interface and declaring its own capabilities; KDE Plasma and GNOME backends
are included. The same services provide the wallpaper catalog,
background-source resolution, current-background composition, background-only
refresh and scheduled auto-composition.

## Layers

```
CLI / MCP
   │
   ▼
src.services.wallpaper_service.WallpaperService
   ├── generation + preview (no desktop mutation)
   ├── create / compose over current background (catalog only, no apply)
   ├── refresh_wallpaper (background-only refresh, catalog only, no apply)
   ├── apply_file / apply_wallpaper (capture snapshot, apply, persist state)
   ├── unset / restore_original_background (safe restore)
   ├── get_status / get_current_background / get_display_info
          │
          ▼
src.desktop.detect_backend (registry-driven; no desktop-name branches)
   ├── BACKENDS = ordered registry of WallpaperBackend implementations
   │      ├── KdePlasmaBackend (Plasma DBus)
   │      ├── GnomeBackend (gsettings)
   │      └── future backends (XFCE, Cinnamon, Sway, Hyprland, ...)
   └── no match -> structured unsupported_desktop error
```

`src.config` and `src.services.state` use advisory `flock` locks and atomic
temp-file + `os.replace` writes. The CLI `run`/`preview`/`history`/config/theme
behaviour is preserved; `run` and `history apply` still call the compatible
`src.wallpaper.set_wallpaper()` wrapper, which now delegates to the service.

CLI `run` and `preview` catalog every generated wallpaper with a stable
`wp_…` ID, the same as MCP `create_wallpaper`. Those IDs then work with
`preview_wallpaper`, `set_wallpaper`, `refresh_wallpaper`, `genwal refresh`
and the `genwal://wallpapers/<id>/…` resources. The legacy history file
(`HISTORY_DIR/<date>_<theme>_<seed>.jpg`) and the `/tmp/genwal_preview_*`
file are still written as byte-identical copies, and the CLI prints the ID.
`history list` shows the catalog ID for each cataloged file. `history apply`
and `run` apply cataloged files by ID. Older history files with no catalog
entry are still applied by path, as before.

## Backend capability model

`WallpaperBackend` (`src/desktop/base.py`) is the only desktop boundary.
Backends are responsible for desktop reads/writes, session detection
(`matches_session` / `is_available`), and explicit capability declarations.
They never contain application policy, catalog logic, composition, or
automation decisions.

Each backend reports a JSON-serializable capability map via
`get_capabilities()`. Capabilities not declared by a backend default to
`False` (fail closed):

| Capability | Meaning |
| :--- | :--- |
| `read_current_wallpaper` | Read the active wallpaper configuration snapshot. |
| `resolve_local_background` | Resolve the snapshot to a validated local image source. |
| `apply_wallpaper` | Apply a local image to the desktop. |
| `restore_configuration` | Restore a previously captured complete configuration snapshot. |
| `display_info` | Enumerate displays and their geometry. |
| `multiple_displays` | Target wallpaper operations on a specific non-primary display. |

`WallpaperService`, automation and composition consult the capability map
before touching the backend. Unsupported capabilities return structured
errors with `error: "unsupported_capability"`, `capability`, and the backend
id instead of silently substituting an approximation:

- Applying requires `read_current_wallpaper`, `apply_wallpaper`, and
  `restore_configuration` (so every applied wallpaper remains restorable).
- Restoring requires `read_current_wallpaper` and `restore_configuration`.
- Composing over the current desktop requires `read_current_wallpaper` and
  `resolve_local_background`.
- Resolving a display and running apply/compose/automation require
  `display_info`.
- Selecting a non-primary display on a backend with
  `multiple_displays: false` is rejected with `unsupported_capability`; it
  never falls back to applying the wallpaper globally.

Backends declare capabilities explicitly:

- **KDE Plasma**: all capabilities are declared; `multiple_displays` is
  advertised only when `kscreen-doctor` is available. Without it KDE can still
  address Plasma's primary/global screen 0, but it reports
  `multiple_displays: false` and falls back to a single primary display entry.
- **GNOME**: read, background resolution, apply, restore, and display info are
  declared; `multiple_displays` is `false` because the backend applies one
  global `org.gnome.desktop.background` wallpaper. Connected displays are still
  listed from `xrandr`, but selecting a secondary display for apply, compose,
  restore, or current-background inspection is a structured capability error.
- **UnsupportedBackend**: no capabilities; direct operations raise
  `BackendCapabilityError` with a clear message.
- Future backends declare only what they truly support. A backend cannot opt in
  to multi-display support implicitly.

Results and status payloads include the capability map (`capabilities` on
`WallpaperStatus`, `get_current_background`, `get_display_info`, and MCP
results).

## Generation vs. application

- `WallpaperService.generate(preview=False/True)`, `preview()`,
  `create_wallpaper()`, `preview_wallpaper()`, `compose_current_wallpaper()`
  and `refresh_wallpaper()` only create and catalog an image. They never write
  desktop wallpaper state.
- `apply_wallpaper(wallpaper_id)` applies an existing catalog image without
  regenerating it and marks the catalog entry as applied.
- `apply_file()` reads the active wallpaper snapshot, records it as the
  previous wallpaper, applies Gen-Wal's image, and persists state.
- If Gen-Wal applies another image while its own wallpaper is still active,
  the original previous snapshot is preserved. If the user changed the
  wallpaper outside Gen-Wal, the new active wallpaper becomes the next
  previous snapshot.
- `unset()` checks that Gen-Wal's tracked image is still active. If so it
  restores the saved snapshot (plugin + parameters/settings); otherwise it
  leaves the user's current wallpaper unchanged (`reason: wallpaper_changed`).
  This works across application restarts because the snapshot lives on disk.

## Desktop backends

### KDE Plasma backend

Uses Plasma's supported per-screen DBus API on `org.kde.plasmashell`:

- `org.kde.PlasmaShell.wallpaper(uint screen)` — read active plugin + params
- `org.kde.PlasmaShell.setWallpaper(QString plugin, a{sv} params, uint screen)`
  — apply/restore

Display geometry comes from `kscreen-doctor -j`. The DBus calls use
`busctl --json=short` (with a `gdbus` fallback for reads) and `gdbus` for
writes; no extra Python DBus dependency is required. Applying an image uses
the `org.kde.image` plugin with `FillMode=2`; restoring reopens the previous
plugin (for example `org.kde.potd`) with its saved parameters and raw
configuration.

### GNOME backend

Retains the existing `gsettings org.gnome.desktop.background` behaviour
(`picture-options=zoom`, `picture-uri`, `picture-uri-dark`) and snapshots those
settings for restore. Displays are parsed from `xrandr --query` when available,
and the backend declares `multiple_displays: false` because GNOME wallpaper
settings are global.

## Multi-monitor model

`DisplayInfo` (`src/desktop/models.py`) describes id/name, backend screen
index, resolution, position, scale, primary flag and priority. Backends return
a list of displays; state entries are keyed by `backend:display_id`, so each
display can track its own current wallpaper and previous snapshot when the
backend supports multiple displays. CLI/pipeline application defaults to the
primary display. The service accepts an explicit display id/name/index only
when the backend supports display selection (`multiple_displays: true`);
otherwise a structured `unsupported_capability` error is returned.

## Persistent state format (v1)

Stored at `${XDG_STATE_HOME:-~/.local/state}/genwal/state.json`, mode `0600`:

```json
{
  "version": 1,
  "displays": {
    "example:display-1": {
      "backend": "example",
      "display": { "id": "display-1", "index": 0, "name": "display-1", "width": 3440, "height": 1440, "...": "..." },
      "current": { "path": "/abs/genwal/wallpaper.jpg", "applied_at": "...", "wallpaper_id": "wp_0123456789abcdef" },
      "previous": {
        "snapshot": { "backend": "example", "...": "complete backend snapshot" },
        "captured_at": "...",
        "source_path": null
      }
    }
  }
}
```

`src.services.state.migrate_state()` validates the version and rejects newer
unsupported versions, providing the hook for future migrations.

## Configuration

An optional `wallpaper_backend` key (`"auto"` default, or a backend id such as
`"kde"` or `"gnome"`; future backends add their own id) can override
auto-detection. Auto-detection is registry-driven: each backend checks whether
the current session belongs to it and whether its desktop tools are available.
Existing configs do not need changes.

## CLI additions

- `genwal unset` — restore the wallpaper that was active before Gen-Wal. Safe
  no-op with a message if Gen-Wal's wallpaper is no longer active.
- `genwal restore` — CLI-only rollback to the wallpaper and Gen-Wal files saved
  by the installer before the last install or upgrade (including the previous
  release). Not exposed through MCP.
- `genwal refresh <wallpaper_id> [--display SELECTOR] [--json]` — background-only
  refresh through `WallpaperService.refresh_wallpaper()`. Saves a new catalog ID
  and never applies. Structured JSON errors are returned with `--json`; errors
  exit non-zero.
- `genwal compose [--from WALLPAPER_ID] [--display SELECTOR] [--json]` — saved
  content over the current original background, or with `--from` over a
  catalog wallpaper's exact background and visual settings, through
  `WallpaperService.compose_current_wallpaper()`. Saves a new catalog ID and
  never applies.

## Content and composition integration

Generation now consults `CompositionPreferences` from config. When
`content.sources` is configured, `WallpaperService.generate()` resolves items
through `src.content.service.ContentService` and renders the resulting
`ContentDocument` through the composition engine instead of joining item text
into the legacy layout; if no visible items exist it falls back to
`quote_provider`. Configs without `content.sources` keep the legacy quote
provider source, wrapped as a single quote item and rendered by the engine with
the minimal preset by default. `GenerationResult` exposes `preset` and
`composition` metadata alongside the compatible `quote`/`layout` fields.
See [CONTENT.md](CONTENT.md) and [COMPOSITION.md](COMPOSITION.md).

## Catalog, background sources and current-background composition

### Wallpaper catalog

Every wallpaper created through `WallpaperService.create_wallpaper()`,
`preview_wallpaper()`, or `compose_current_wallpaper()` is saved as a stable
catalog entry:

```
${XDG_STATE_HOME:-~/.local/state}/genwal/wallpapers/<wp_id>/image.jpg
${XDG_STATE_HOME:-~/.local/state}/genwal/wallpapers/<wp_id>/metadata.json
```

- IDs use the format `wp_<16 hex>` and are validated before filesystem use to
  prevent path traversal.
- Metadata and image writes are atomic (`temp + os.replace`) and serialized
  with the catalog lock. Creation timestamps provide deterministic ordering.
- Metadata records resolution, preset, composition metadata, content mode and
  summary, background metadata, original-background snapshot, generation and
  application status, and a versioned `content_plan`. Content plan version 1
  stores the exact content document snapshot, composition preferences, preset,
  resolution, content mode/providers, and render-context version 1: resolved
  seed and style providers, the full resolved palette snapshot, and the
  original resolved composition/layout metadata (font sizes, typography,
  safe areas, boxes, columns, colors and contrast state).
- CLI `genwal run` and `genwal preview` store the generated wallpaper in the
  catalog, print its `wp_…` ID, and keep the history/preview file copies.
- **Apply by ID** (`apply_wallpaper(wallpaper_id)`) applies the catalog image
  without regenerating it. `preview_wallpaper(wallpaper_id)` previews the same
  image without applying it or regenerating. Previews of new requests are
  stored as preview catalog entries and never change the desktop.
- **Conservative cleanup** (`cleanup_wallpapers(keep_latest=...)`) protects
  wallpapers referenced by current, original, previous, source, or restoration
  state, never deletes files outside the catalog, and skips cleanup entirely
  if state cannot be read.

### Background sources

`src/backgrounds/` resolves and fingerprints background sources without
mutating them. Supported kinds:

| Kind | Description |
| :--- | :--- |
| `generated` | Background from the configured image provider (default). With `prompt` (plus optional `style`, `backend`, `model`), an AI image of that scene. |
| `image_provider` | Explicit image provider name (for example `mesh`). |
| `user_file` | Explicit local image file path. Read-only; never modified. |
| `current_desktop` | The active desktop background, resolved from the backend snapshot and composed as the background. |

Catalog metadata records what produced the background: `background.provider`
is the provider that actually made the image (`requested_provider` is added
when a fallback happened), and `background.generation` holds the AI backend,
model, expanded prompt, seed, request size, cache status and any limitations
or fallback reason. The prompt is built only from the description, style,
canvas size and text placement, never from the content. For photographic
`user_file` and `current_desktop` backgrounds without explicit horizontal
positioning, `background.placement` records the side chosen by the
background analysis in `src/composition/analysis.py`. Backgrounds are
cover-fitted to the canvas, and on design version 2 the contrast veil is a
feathered local darkening behind the text block rather than a full-image wash.

Validation accepts local JPEG, PNG, or WEBP images up to 50 MiB and 50
megapixels; remote URLs and other formats are rejected with structured errors.
Fingerprints combine a canonical hash of the desktop configuration snapshot
with the SHA-256 of the resolved local file, detecting parameter changes and
in-place file replacement.

Backends expose `resolve_background(snapshot, display)` only when they
declare `resolve_local_background`. The base implementation supports plain
local-image snapshots via `path_from_snapshot()`; backends that cannot resolve
a background report `error: "unsupported_capability"` instead of guessing.
KDE and GNOME override it with richer plugin/URI handling, and future backends
are capability-aware rather than assumed to expose a local image path.

### Backend-specific resolution examples

- **KDE Plasma**:
  - Supported: `org.kde.image` with a local `file://` URI or absolute path,
    resolved to a validated local file.
  - Unsupported dynamic plugins (for example `org.kde.potd`): reported as
    `supported: false` with `error: "unsupported_wallpaper_plugin"`. Gen-Wal
    never flattens, replaces, or modifies provider files or dynamic plugin
    configuration.
  - Remote sources (for example `https://...` in `org.kde.image`): reported as
    `unsupported_remote_source`.
  - Missing/invalid files: reported as `missing_file`, `invalid_image`,
    `image_too_large`, or unsupported format errors.
  - Complete restore: KDE snapshots store both cleaned `parameters` and
    `raw_parameters` (full plugin configuration). Restore reopens the original
    plugin identity and prefers `raw_parameters` overlaid with cleaned
    parameters, preserving defaults and unknown future keys.
- **GNOME**: local `file://`/absolute image URIs resolve to a local file;
  remote URIs and empty snapshots are reported as unsupported without
  modifying settings.

Backends that do not expose a directly accessible local image file, or that
cannot resolve their snapshot, return structured unsupported errors rather
than being assumed composable.

### Current background vs. Gen-Wal output

`get_current_background()` (and `get_background_source()`) is read-only and
reports:

- `snapshot`: the active desktop configuration
- `active_source` / `active_path`: what is currently displayed
- `source` / `effective_source`: the background composition should use
- `genwal_owned`: whether the active wallpaper matches Gen-Wal's tracked output
- `original_background`: the preserved original snapshot/source while Gen-Wal
  owns the active wallpaper

`compose_current_wallpaper()` composes content over the **original**
background and saves a new catalog ID without applying it. If the active
wallpaper is a Gen-Wal output, the stored original background is used, so
repeated composition never stacks over Gen-Wal output. If the desktop was
changed externally, the new wallpaper becomes the new original source.

`compose_current_wallpaper(source_wallpaper_id=...)` uses a catalog entry as
the template instead of the desktop. The entry's content plan supplies the
composition preferences, preset, resolution and render context (seed, palette
snapshot, style providers); its display and original-background metadata are
copied. Content is resolved again: saved content through the template's
composition sources (seeded with the template seed), or the transient
override, which never writes the content store. Unchanged content replays the
saved layout; changed content keeps only the resolved tone and colors and is
laid out afresh. `preset`, `preferences`, `resolution` and `display` are
rejected with a template.

The background is never fetched or regenerated. Every catalog entry records
`background_snapshot`: `{"kind": "file", "path", "sha256"}` for local file
backgrounds, or `{"kind": "image", "file": "background.png", "sha256", ...}`
with the exact pre-composition image stored losslessly for procedural and
image-provider backgrounds. A missing or modified background raises
`source_background_changed`; older procedural entries without a snapshot raise
`source_background_unavailable`. Older file-backed entries are verified
against their stored source fingerprint. The result is a new entry with
`revision_of` and `revision` metadata, and cleanup protects the `revision_of`
lineage like `refresh_of`.

`unset()` / `restore_original_background()` restore only while Gen-Wal's
tracked wallpaper is still active; the original plugin identity and full
parameters are restored. External changes are left alone
(`reason: "wallpaper_changed"`), and missing state is a safe no-op.

### Background-only refresh

`WallpaperService.refresh_wallpaper(wallpaper_id, *, background=None, display=None, reason="manual")`
recomposes an existing catalog entry's **exact saved content snapshot** over a
new background and saves a **new catalog ID**. It never regenerates or mutates
the source entry and never applies the result. The default background is the
current original desktop background (using the entry's display when recorded).

Refresh behavior:

- **Exact content snapshot**: content, item ordering, IDs, types, done state,
  title, composition preferences, preset and resolution come from the source
  entry's versioned content plan. Refresh never calls `ContentService.collect`
  and never reads or writes the saved content store, so later goal edits do not
  change a refreshed wallpaper.
- **Palette snapshot**: the original resolved palette is reused; refresh does
  not consult the current system theme or palette provider. Foreground text
  color and tone are preserved from the original render context.
- **Layout reuse**: the composition engine reconstructs the original resolved
  layout plan from the saved metadata (`layout_snapshot`) rather than choosing
  new sizes, columns, font families/weights or safe areas. Metadata records
  `refresh.layout_reused`, `refresh.layout_deviations`, and
  `refresh.palette_reused`.
- **Minimal contrast adjustment**: if the new background needs readability
  protection, the existing contrast solver applies the smallest uniform veil
  and adjusts accent lightness only when required. The adjustment is recorded
  in `composition.refresh.contrast_adjusted` and
  `composition.refresh.contrast_adjustment` (applied/reference veil opacity,
  delta, accent-change flag, text-color-preserved flag) and copied to the
  catalog entry's top-level `refresh` metadata.
- **No overlay stacking**: if Gen-Wal output is active, refresh resolves the
  stored original background, never the composed output. After an external
  change, the new external background becomes the new original background and
  `unset()` restores it.
- **Structured plan errors**: legacy entries without a versioned plan report
  `content_plan_unavailable`; malformed or unsupported plans report
  `invalid_content_plan`. Refresh never guesses or falls back to configured
  content.
- **Catalog retention**: metadata records `refresh_of` and `refresh_reason`;
  cleanup protects pending refresh templates and the `refresh_of` lineage of
  protected wallpapers in addition to applied/restore references. Pending
  automation jobs also store a `template_plan_fingerprint` so a changed target
  plan is rejected before composition/application.

The service is exposed through the thin CLI command `genwal refresh` and the
MCP tool `refresh_wallpaper`; neither applies the refreshed wallpaper
automatically. Catalog entries created before content plans were introduced
cannot be refreshed (`content_plan_unavailable`); there is no migration for
them.

### Automation, MCP and preferences

- Scheduled external-change detection and delayed composition/refresh
  (`automation.mode` = `configured` or `background_only`) are documented in
  [AUTOMATION.md](AUTOMATION.md).
- The optional stdio MCP server and its tools/resources are documented in
  [MCP.md](MCP.md).
- `WallpaperService.get_wallpaper_preferences()` returns composition,
  resolution, background, automation, and preset preferences while excluding
  `ai`/provider secrets. `set_wallpaper_preferences()` accepts only whitelisted
  composition/resolution/background fields and preserves all other config
  values, including secrets and content sources.
