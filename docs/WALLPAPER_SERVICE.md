# Wallpaper Service and Desktop Backends (Phase 1)

Phase 1 extracts wallpaper generation/application into application services
shared by the CLI and the future MCP server, and adds a proper desktop backend
boundary.

## Layers

```
CLI / future MCP
   │
   ▼
src.services.wallpaper_service.WallpaperService
   ├── generation + preview (no desktop mutation)
   ├── apply_file / apply    (capture previous snapshot, apply, persist state)
   ├── unset                 (safe restore previous snapshot)
   ├── get_status / get_current
   └── get_displays / get_display_info
          │
          ▼
src.desktop.detect_backend  ──►  KdePlasmaBackend  (primary, Plasma 6 DBus)
                                 GnomeBackend       (secondary, gsettings)
                                 UnsupportedBackend (clear errors, no-op)
```

`src.config` and `src.services.state` use advisory `flock` locks and atomic
temp-file + `os.replace` writes. The CLI `run`/`preview`/`history`/config/theme
behaviour is preserved; `run` and `history apply` still call the compatible
`src.wallpaper.set_wallpaper()` wrapper, which now delegates to the service.

## Generation vs. application

- `WallpaperService.generate(preview=False/True)` and `preview()` only create
  an image. They never read or write desktop wallpaper state.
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

## KDE Plasma backend

Uses Plasma's supported per-screen DBus API on `org.kde.plasmashell`:

- `org.kde.PlasmaShell.wallpaper(uint screen)` — read active plugin + params
- `org.kde.PlasmaShell.setWallpaper(QString plugin, a{sv} params, uint screen)`
  — apply/restore

Display geometry comes from `kscreen-doctor -j`. The DBus calls use
`busctl --json=short` (with a `gdbus` fallback for reads) and `gdbus` for
writes; no extra Python DBus dependency is required. Applying an image uses
the `org.kde.image` plugin with `FillMode=2`; restoring reopens the previous
plugin (for example `org.kde.potd`) with its saved non-default parameters.

## GNOME backend

Retains the existing `gsettings org.gnome.desktop.background` behaviour
(`picture-options=zoom`, `picture-uri`, `picture-uri-dark`) and snapshots those
settings for restore. Displays are parsed from `xrandr --query` when available.

## Multi-monitor model

`DisplayInfo` (`src/desktop/models.py`) describes id/name, backend screen
index, resolution, position, scale, primary flag and priority. Backends return
a list of displays; state entries are keyed by `backend:display_id`, so each
display can track its own current wallpaper and previous snapshot. CLI/pipeline
application defaults to the primary display; the service and KDE backend accept
an explicit display id/name/index.

## Persistent state format (v1)

Stored at `${XDG_STATE_HOME:-~/.local/state}/genwal/state.json`, mode `0600`:

```json
{
  "version": 1,
  "displays": {
    "kde:HDMI-A-1": {
      "backend": "kde",
      "display": { "id": "HDMI-A-1", "index": 0, "name": "HDMI-A-1", "width": 3440, "height": 1440, "...": "..." },
      "current": { "path": "/abs/genwal/wallpaper.jpg", "applied_at": "..." },
      "previous": {
        "snapshot": { "backend": "kde", "plugin": "org.kde.potd", "parameters": { "..." : "..." }, "screen": 0 },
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

An optional `wallpaper_backend` key (`"auto"` default, `"kde"`, or `"gnome"`)
can override auto-detection. Existing configs do not need changes.

## CLI additions

- `genwal unset` — restore the wallpaper that was active before Gen-Wal. Safe
  no-op with a message if Gen-Wal's wallpaper is no longer active.

## Content and composition integration (Phases 2–3)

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
