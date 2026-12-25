# Historical Behavior Baseline (Phase 0)

> **Developer archive.** This document describes Gen-Wal *before* the
> goals-wallpaper redesign and is kept only as the reference for the
> characterization tests. It does not describe the current product. See the
> [README](https://github.com/nicemit/gen-wal#readme) and
> [CONFIGURATION.md](CONFIGURATION.md) for current behavior.

Captured before the goals-wallpaper redesign, at commit `63298c4`.
Production code was not changed in Phase 0. The tests in `tests/` lock in the
behavior described here so later phases can detect unintended regressions.

Run the baseline suite with:

```bash
python3 -m unittest discover -s tests -v
```

Baseline: **54 tests, all passing** (no pre-existing test failures).

---

## Entry points

- `genwal` (bash wrapper) handles `logs`, `run`, `status`, `profile` (legacy
  redirect to `theme`), `uninstall`, and forwards everything else to
  `src/cli.py`.
- `src/cli.py` is an argparse CLI: `run`, `preview`, `showcase`, `theme`,
  `config`, `schedule`, `providers`, `history`, `seed`, `palette`, `doctor`.
- `main.py` forwards to `src.cli.main`.
- `install.sh` (mirrored at `docs/install`) sets up a venv, XDG directories,
  config, a systemd oneshot service + daily timer, the `genwal` wrapper, and
  bash completion. It prompts for an OpenRouter API key and stores it in
  `ai.api_key`, selecting a `:free` text model when available and a low-cost
  image model otherwise.

---

## Configuration

- Config file: `~/.config/genwal/config.json` (`XDG_CONFIG_HOME` based).
- `src.config.load_config()`:
  - Creates XDG config/data/cache directories (and provider subdirectories) as
    a side effect.
  - If the file is missing, returns this exact fallback:
    ```json
    {
      "theme": "minimal",
      "layout": "minimal",
      "seed": "auto",
      "resolution": {"width": 1920, "height": 1080},
      "palette_provider": "system_theme",
      "image_provider": "ai",
      "quote_provider": "ai",
      "ai": {"backend": "openrouter"}
    }
    ```
  - Invalid JSON returns `{}` (no error raised).
- `src.config.update_config(key, value)` only sets a top-level key, preserving
  other keys. If the file is missing it starts from the fallback defaults.
- `genwal config set <key> <value>` supports dot notation and autocasts digits,
  floats, `true`/`false`. Everything else stays a string.
- `genwal config load <json-or-file>` recursively merges into the config.
- There is no schema validation and no file locking; concurrent writers
  (timer, CLI, future MCP) can race.

---

## Seeds

- `auto`: SHA-1 of `"<YYYY-MM-DD>-<theme>"` as an integer.
- Explicit integer (or numeric string): used as-is.
- `random`: `random.randint(1, 10**16)`.
- Invalid values fall back to the `auto` derivation.
- `derive_seed(base, label)` = SHA-1 of `"<base>-<label>"`, used for color,
  pattern, layout and per-provider sub-seeds.

---

## Provider system

- Registry in `src/providers/base.py`, categories `image`, `quote`, `palette`.
- `auto_register()` imports built-in provider modules then loads user plugins
  from `~/.local/share/genwal/providers/{images,palettes,quotes}/`.
- Precedence: a `user` provider overrides a `builtin` one; a later `builtin`
  registration does not replace a `user` one. `ai` providers register with
  origin `"ai"`.
- `get_provider(type, name, config)` passes `config.get(name, {})` to the
  provider constructor; unknown names raise `ValueError`.
- Built-in image providers: `ai`, `mesh`, `gradient`, `noise`, `flow`,
  `voronoi`, `aurora`, `waves`, `ribbons`, `reaction`.
- Built-in quote providers: `ai`, `csv`.
- Built-in palette provider: `system_theme`.
- All nine procedural image providers are deterministic for a given seed and
  palette, return RGB PIL images, and honor the requested width/height.

### Palette / color

- `system_theme` returns `text_color`, `shadow_color`, `accent_color`; it does
  **not** return `background`, `secondary`, `accent`, or `highlight`.
- `palette_hint` overrides the OS theme: `light`, `hacker`, or dark default.
- `apply_color_strategy` derives hex `background`, `secondary`, `accent`
  (using defaults when the palette lacks them) from the seed, shifting hue per
  run. Strategy is chosen from `color_mode`: `minimal`, `balanced`, `vibrant`,
  or `wild`.

### Quote providers

- `csv`: reads one quote per line from the configured `file`, else
  `~/.local/share/genwal/quotes.csv`, else a built-in list of 5 quotes.
  Selection is deterministic via `random.Random(seed).choice(...)`.
- `ai`: uses the `ai` block (`backend: openrouter`) through
  `src/providers/images/ai/openrouter.py` → `POST /chat/completions` with
  `model`; key from `ai.api_key` or `OPENROUTER_API_KEY`.
- On any failure, `ai` quotes print a warning and fall back to `csv`.

### Image providers

- Procedural providers consume `env["palette"]` and `theme_hints`.
- `ai` builds a background prompt via `src/ai_prompt.py`, which currently
  includes the quote text, palette hex colors, style and layout hints. It
  requests `POST https://openrouter.ai/api/v1/images` with `aspect_ratio`
  derived from the resolution, `response_format: b64_json`, and `image_model`
  (default `bytedance-seed/seedream-5-0-flash`) or `model` for text.
- Generated AI images are cached at
  `~/.cache/genwal/ai/<seed>_<backend>.jpg` (keyed only by seed + backend).
- On any failure, `ai` images print a warning and fall back to `mesh`.

### Legacy code

- `src/factory.py` is mostly legacy routing not used by the live registry
  pipeline; only `get_config_from_path` is covered by tests. Some legacy
  branches reference classes that no longer exist.
- `src/interfaces.py`, `src/providers/text/*`, `src/utils.py`, and `profiles/`
  are legacy/unused by the live pipeline.

---

## Pipeline (`src/pipeline.py`)

Single linear function `run_pipeline(preview=False, overrides=None)`:

1. Load config, apply overrides (no validation/merging of nested blocks).
2. Collect env signals (`time_of_day`, `weekday`, `day_of_year`,
   `system_theme`).
3. Compute deterministic theme seed and derived color/pattern/layout seeds.
4. Palette provider → `apply_color_strategy`; write final palette into
   `env["palette"]`.
5. Quote provider `.generate(seed, env, theme_hints)`.
6. Image provider `.generate(pattern_seed, env, theme_hints, width, height)`.
7. `apply_vignette(strength=0.2)` then `apply_grain(strength=8)`.
8. Layout `.compose(base_image, quote, palette, resolution)`.
9. Save JPEG quality 95 to
   `~/.cache/genwal/history/<YYYY-MM-DD>_<theme>_<seed>.jpg`
   (or `/tmp/genwal_preview_<filename>` when `preview=True`).
10. If not preview, call `set_wallpaper(path)`.
- Same config + content + seed produces byte-identical JPEG output.
- Results are printed to stdout, not returned as structured data.
- `preview=True` never calls `set_wallpaper`.

---

## Rendering and layouts

- `src/renderer.py`:
  - `clean_text` strips `**`, `__`, `*`, `_` and matching outer single/double
    quotes.
  - `load_font` tries `assets/fonts/Inter.ttf` (not present in repo) then a
    fixed list of DejaVu/FreeSans/Liberation/Ubuntu paths, then
    `ImageFont.load_default()` (which can ignore the requested size).
  - `wrap_text` wraps by estimated average character width
    (`font.size * 0.5`), not measured glyph widths.
  - `apply_overlay` alpha-composites a color over the full image.
  - `apply_grain` deterministically blends a 256px random patch scaled up
    (seed-based).
  - `apply_vignette` computes radial falloff per pixel in pure Python and
    darkens edges (slow at high resolutions).
- Layouts (`minimal`, `centered`) receive only `(background, quote, palette,
  resolution)`:
  - Resize background to exact target resolution.
  - `minimal`: 80-alpha black overlay; 32px font; bottom-right placement;
    padding 100px; max width 40%; shadow offset 2.
  - `centered`: 100-alpha black overlay; 48px font; centered; max width 60%.
  - Text color from `palette["text_color"]`, shadow from
    `palette["shadow_color"]`.
  - Unknown layout name prints a warning and falls back to `minimal`.
- No safe areas, item lists, adaptive type scaling, contrast checks, bundled
  fonts, or Unicode/RTL fallback yet.

---

## Wallpaper / OS integration

- Live `src/wallpaper.py:set_wallpaper` supports GNOME/Unity/Ubuntu via
  `gsettings` (`picture-options=zoom`, `picture-uri`, `picture-uri-dark`).
- Any other desktop prints "not fully supported yet" and leaves the wallpaper
  unchanged. KDE Plasma is currently **not** supported by the live module.
- `src/utils.py:set_wallpaper` has a separate, unused GNOME implementation
  that also toggles to an empty URI to force refresh.
- No record of the previously active wallpaper; no unset/restore operation.

---

## History, themes, CLI behavior

- History: `~/.cache/genwal/history/*.jpg`, listed newest-first by mtime.
  `genwal history apply <N>` re-applies via `set_wallpaper`; out-of-range
  indexes fail gracefully.
- Themes: Markdown with YAML frontmatter in repo `themes/` and user themes in
  `~/.local/share/genwal/themes/` (user overrides default). `use_theme` copies
  all frontmatter keys plus `theme` and `description` into config, preserving
  unrelated keys. Unknown theme prints an error and returns `False`.
- CLI characterization covers `config get/set` (including dot notation,
  numeric/boolean autocast, string values with `/` and `:`), `providers list`,
  and `doctor`.

---

## Known quirks relevant to later phases

1. Palette provider keys do not match what color strategies and image providers
   read; rendering currently relies on fallback values.
2. The AI background prompt includes quote text. For personal goals, external
   image prompts must not include goal text by default (privacy requirement for
   Phase 3).
3. `assets/fonts/Inter.ttf` is missing; font fallback may not honor requested
   size on systems without the listed system fonts.
4. Typography is fixed-size and character-count wrapped, with no safe areas,
   contrast handling, or list layouts.
5. Preview output is written directly to `/tmp`, not the XDG cache directory.
6. Config and state writes are not atomic or locked.
7. The wallpaper layer is GNOME-only, duplicated in `src/utils.py`, and has no
   previous-wallpaper persistence or restore.
8. The pipeline mixes generation, persistence, and application in one
   print-driven function; extracting services (Phase 1) is needed for MCP.
9. The AI image cache key ignores model, prompt, resolution, and content.
10. `apply_vignette` is a pure-Python per-pixel loop and is slow at typical
    desktop resolutions.

---

## Test coverage added in Phase 0

- `tests/helpers.py`: isolated XDG fixture with patched module-level path
  constants.
- `tests/test_config_seed.py`: fallback defaults, directory creation, missing/
  invalid config, update behavior, seed derivation and variants.
- `tests/test_providers.py`: registry contents, origin/precedence, config
  passing, palette shapes, CSV quotes, AI fallbacks, deterministic procedural
  image providers.
- `tests/test_rendering.py`: text cleanup, font fallback, wrapping, overlay,
  grain, vignette, layout resolution/determinism/fallback.
- `tests/test_pipeline.py`: save/apply behavior, filename format, preview,
  determinism, AI fallback integration.
- `tests/test_state_theme_wallpaper.py`: history sorting/list/apply, theme
  loading/override/use, current wallpaper behavior.
- `tests/test_cli.py`: `config get/set`, `providers list`, `doctor`.
- `tests/test_factory.py`: existing factory path helper tests (preserved).
