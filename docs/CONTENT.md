# Content Layer (Phase 2)

Phase 2 adds a generic content layer, composable content providers, local JSON
storage, a content service, and CLI commands for inspecting and editing content.
Content is kept completely separate from presentation: `ContentDocument`
contains no layout, typography, color, or rendering fields.

## Architecture

```
CLI / future MCP / future GUI
   │
   ▼
src.content.service.ContentService
   ├── CompositionPreferences (src.composition.preferences)
   │      ├── content.sources: ordered, composable provider list
   │      └── composition: layout/theme/include_done/max_items
   ├── ContentProvider registry ──► local_json (LocalJsonContentProvider)
   │                                   └── LocalJsonContentStore
   │                                         └── ~/.local/share/genwal/content.json
   ├── ContentDocument / ContentItem / ContentQuery (content only)
   └── local editing: add / update / set_done / remove

src.services.wallpaper_service.WallpaperService.generate()
   └── when content.sources is configured, calls ContentService.collect()
       and renders the resulting ContentDocument through the Phase 3
       composition engine; otherwise preserves the legacy quote_provider path.
```

`src.content` uses lazy package exports so content models can be imported by
the composition preferences module without import cycles.

## Content model

`src/content/models.py` defines pure content data:

```json
{
  "version": 1,
  "title": "My Goals",
  "items": [
    {
      "id": "starter-1",
      "type": "goal",
      "text": "Choose one meaningful task for today",
      "done": false
    }
  ]
}
```

- `ContentDocument`: `version` (integer, currently `1`), `title` (string) and
  `items` (list of `ContentItem`). It intentionally has no visual or rendering
  properties.
- `ContentItem`: `id` (non-empty, unique within a document), `type`, `text`,
  `done` (boolean) and optional `source` provenance (set by providers when
  fetching; included only when non-empty).
- Built-in item types are `goal`, `reminder`, `intention`, `quote`, and
  `custom`. Type names are normalized to lowercase, and arbitrary non-empty
  custom type names are accepted without a code change.
- `done` is a simple display-only flag. It is not a task workflow, recurrence,
  or productivity feature.
- `ContentQuery` filters by types, `include_done`, and `limit`. Filtering
  returns copies and never mutates the source document.
- `migrate_document()` validates version, title, item shape, empty text, and
  duplicate IDs. Newer unsupported versions and malformed data raise
  `ContentError`.

`starter_goals_document()` is the default goals-oriented local document used
for new installations.

## Content providers and composition

`src/content/base.py` defines:

```python
class ContentProvider(ABC):
    @classmethod
    @abstractmethod
    def name(cls) -> str: ...

    @abstractmethod
    def fetch(self, request: ContentRequest | None = None) -> ContentDocument: ...
```

`ContentRequest` carries content-only context: `seed`, `env`, `options` and a
`ContentQuery`. Providers are read-only fetchers. Writable local storage is
exposed through `LocalJsonContentStore` and `ContentService`, so not every
provider is assumed to be editable.

`src/content/registry.py` provides:

- `register_content_provider(provider_class, origin="builtin"|"user")`
- `auto_register_content_providers()`
- `get_content_provider(name, options)`
- `list_content_providers()`

Precedence matches the legacy provider registry: a `user` registration
overrides a `builtin` one, and a later builtin registration does not replace a
user provider. Unknown providers raise `ContentError`. The built-in provider is
`local_json`. Filesystem auto-discovery for user content plugins is not part
of Phase 2; custom providers can be registered programmatically.

### Multiple sources

A composition may enable any number of sources. `ContentService.collect()`
fetches enabled sources in declaration order, applies per-source type/limit
filters, and combines items into one `ContentDocument`. Disabled sources are
skipped. The first non-empty source title becomes the combined title. If two
providers return the same item ID, later IDs are deterministically
disambiguated (for example `dup@local_json`), so combined documents keep
unique stable IDs.

### Configuration

Content source selection and composition preferences live in `config.json`:

```json
{
  "content": {
    "sources": [
      {
        "provider": "local_json",
        "enabled": true,
        "limit": 5,
        "types": ["goal", "reminder"],
        "options": {}
      }
    ]
  },
  "composition": {
    "preset": "minimal",
    "show_title": true,
    "layout": "minimal",
    "theme": "minimal",
    "include_done": false,
    "max_items": null,
    "typography": {},
    "safe_area": {},
    "contrast": {
      "enabled": true,
      "min_ratio": 4.5,
      "tone": "auto",
      "shadow": true
    }
  }
}
```

- A source may also be a plain provider name string (for example
  `"local_json"`), which means enabled with no per-source filters.
- Each source supports `provider`, `enabled` (default `true`), `limit`,
  `types` (string or list), and `options`.
- Provider-wide options may be supplied under `content.<provider>` and are
  merged with `source.options` (source options win). For example:
  `"content": {"local_json": {"file": "/path/to/goals.json"}, "sources": ["local_json"]}`.
- `composition.layout`/`composition.theme` fall back to the legacy top-level
  `layout`/`theme` keys. `composition.include_done` defaults to `false`, and
  `composition.max_items` limits the final combined document.
- Phase 3 visual presentation lives under `composition.preset`,
  `composition.typography`, `composition.safe_area`, and
  `composition.contrast`; see [COMPOSITION.md](COMPOSITION.md).
- Existing configs with no `content.sources` keep their legacy quote behavior.

## Local JSON storage

`LocalJsonContentStore` in `src/content/local_json.py` stores content at:

```
${XDG_DATA_HOME:-~/.local/share}/genwal/content.json
```

- File format is versioned JSON (`version: 1`, `title`, `items`), written with
  mode `0600`.
- Writes use the shared atomic temp-file + `os.replace` helper, and read-modify
  -write operations are serialized with an advisory `flock` on
  `content.json.lock`.
- Loading a missing file returns the starter goals document in memory without
  writing. `ensure_local_initialized()` (CLI `genwal content init`) writes it.
  Edits perform an update and therefore persist the starter items together with
  the change.
- Malformed JSON and invalid document structure raise `ContentError`.
- `LocalJsonContentProvider` (`name() == "local_json"`) reads the store and
  applies the request query, setting `source` to `local_json` when absent.
  `content.local_json.file` (or a source's `options.file`) selects another
  file; `ContentService` local editing uses `content.local_json.file` when set.

## Content service

`src/content/service.py` is the shared application-service interface for the
CLI, the pipeline, and future MCP/GUI consumers:

- `collect(...)` / `get_document(...)`: resolve configured or explicit sources
  into one `ContentDocument`, with `seed`, `env`, `options`, and optional
  `ContentQuery`.
- `preferences()`: parse `CompositionPreferences` from config.
- `local_document()`, `list_items(...)`, `get_item(id)`: inspect local content.
- `add_item(...)`, `update_item(...)`, `set_done(id, bool)`, `remove_item(id)`:
  edit local content under the store lock.
- `ensure_local_initialized()`: create the starter local file if missing.
- `list_providers()`: inspect registered content providers.

All content errors are surfaced as `ContentError` (a `ValueError` subclass).

## Pipeline connection

`WallpaperService.generate()` builds `CompositionPreferences` from config and
uses `composition.theme`/`composition.layout` (with legacy fallbacks). When at
least one content source is enabled:

1. `ContentService.collect()` resolves visible items (`include_done` defaults
   to `false`, `max_items` optional).
2. If items exist, the resulting `ContentDocument` is passed to the Phase 3
   composition engine, which renders each item with the selected preset,
   adaptive layout, typography, safe areas, and automatic contrast. The
   legacy joined-text `quote` value is still exposed on `GenerationResult` for
   compatibility, and `GenerationResult.preset`/`composition` carry the visual
   metadata. `GenerationResult.content_providers` lists the source providers
   used. The legacy `quote_provider` is not called.
3. If no visible items exist (for example all items are marked done), Gen-Wal
   logs a warning and falls back to the legacy `quote_provider` (rendered as a
   single quote item).

When no content source is configured, the legacy quote flow wraps the quote as
a single `quote` item and renders it through the composition engine; the
default minimal preset preserves deterministic output and byte-identical
results for the same config and seed.

Privacy note: content text is not placed into the image provider environment
(`env["quote"]` remains unset as before), so personal goals/reminders are not
sent to external image generation. With content sources configured, the
external AI quote provider is skipped as well. All text, including personal
content, is rendered locally by the composition engine. This preserves the
approved default that personal content is not sent to external services.

## CLI

```bash
# Inspect local content
genwal content list                      # Show items (done marked [x])
genwal content list --active             # Hide done items
genwal content list --type goal --json   # Filter and print JSON
genwal content get <id> --json           # Show one item
genwal content path                      # Print local content file path
genwal content init [--json]             # Create starter local file

# Update local content
genwal content add "Protect focus time" --type goal
genwal content add "Call home" --type reminder --id call-home --json
genwal content update <id> --text "New text" --type intention
genwal content done <id>                 # Mark done (display-only flag)
genwal content done <id> --undo          # Mark not done
genwal content remove <id>

# Composition / providers
genwal content providers
genwal content resolve [--type goal] [--all] [--json]
genwal content enable [provider]         # Opt in an existing install (default local_json)

# Preview or render with a visual preset override
genwal preview --preset editorial
genwal run --preset photography
```

`genwal content resolve` combines configured `content.sources` and prints the
resulting document; `--all` includes done items. `genwal content enable` adds a
source to `config.json` only if it is not already present and preserves existing
configuration.

## New installations vs. existing installations

- **New installations** (`install.sh` creates `config.json` from
  `config.example.json`): `config.example.json` enables `content.sources:
  [{"provider": "local_json"}]`, and `install.sh` initializes the starter goals
  file at `${XDG_DATA_HOME}/genwal/content.json`. Wallpapers use the goals
  document by default.
- **Existing installations**: their existing `config.json` has no
  `content.sources`, so no automatic migration occurs and quote behavior is
  preserved. To opt in, run `genwal content enable` (or add the
  `content.sources` block manually) and optionally `genwal content init`.

## Compatibility guarantees

- Phase 0 characterization tests and Phase 1 service/desktop tests remain
  unchanged and passing.
- Legacy `quote_provider` (`csv`, `ai`) behavior, fallbacks, deterministic
  output, CLI commands, and config fallback shape are preserved.
- `WallpaperService` and `run_pipeline()` compatibility hooks remain intact.
- Content JSON is versioned; future schema migrations can extend
  `migrate_document()`.

## MCP content tools

Phase 4 adds an optional stdio MCP server (`genwal mcp`, see
[MCP.md](MCP.md)). Content is exposed through thin handlers over
`ContentService`:

- `list_content(types, include_done, limit)`
- `get_content(item_id, include_done, types, limit)`
- `add_content(text, type, id, done)`
- `update_content(item_id, text, type, done)`
- `remove_content(item_id)`
- `set_content_done(item_id, done)`
- `list_content_sources()` (read-only; provider option values are not exposed)

They reuse the same models, validation, provider registry, and atomic locked
store as the CLI. `done` remains display-only, and there are no task-management
features.

## Current limitations

Phases 3–4 added the composition engine, catalog, current-background
composition, automation, and optional MCP server; see
[COMPOSITION.md](COMPOSITION.md), [WALLPAPER_SERVICE.md](WALLPAPER_SERVICE.md),
[AUTOMATION.md](AUTOMATION.md), and [MCP.md](MCP.md). Not included yet:

- No GUI; `ContentService` and `WallpaperService` remain the shared service
  boundary for CLI and MCP consumers.
- No external content integrations (Todoist remains the first candidate).
- No user-plugin filesystem discovery for content providers.
- No task-management workflows; `done` is display-only.
- No per-display wallpaper composition or multi-monitor layout splitting yet;
  generation targets the selected/primary display resolution. Backends without
  `multiple_displays` capability reject non-primary display selection with a
  structured `unsupported_capability` error.
- Background-only refresh is implemented at the service, CLI, MCP and
  automation layers (`WallpaperService.refresh_wallpaper()`, `genwal refresh`,
  MCP `refresh_wallpaper`, and `automation.mode: "background_only"`),
  preserving the exact saved content snapshot, palette and resolved layout.
  Content-plan migration for pre-Phase-5 entries is not implemented.
- Dynamic wallpaper plugins (for example `org.kde.potd`), remote image
  sources, and missing backend capabilities are detected/reported as
  unsupported rather than composed over or replaced.
