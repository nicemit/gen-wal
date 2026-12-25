# Scheduled Auto-Composition and Background-Only Refresh

Auto-compose watches for external wallpaper changes and, after a delay,
composes configured Gen-Wal content (`mode: "configured"`) or refreshes the
previously applied Gen-Wal wallpaper (`mode: "background_only"`) over the
**new original background**, then applies the result. It is disabled by
default, uses no daemon, and is driven by a lightweight systemd user timer
running a oneshot check.

## Configuration

`config.json`:

```json
{
  "automation": {
    "enabled": false,
    "mode": "configured",
    "delay_minutes": 60,
    "check_interval_minutes": 15
  }
}
```

| Key | Default | Meaning |
| :--- | :--- | :--- |
| `enabled` | `false` | Master switch. When disabled, checks observe and record state but never compose or apply. |
| `mode` | `"configured"` | `configured` composes configured/saved content (existing behavior). `background_only` refreshes the previously applied Gen-Wal wallpaper using its exact saved content plan and requires a valid refresh target. |
| `delay_minutes` | `60` | Non-negative delay between detecting an external change and composing/applying. `0` composes on the next check. |
| `check_interval_minutes` | `15` | Positive timer check cadence written into the systemd timer. |

Unknown or invalid values are rejected with a clear error by
`normalize_automation_config`.

## CLI

```bash
genwal auto-compose status                 # Config, pending/observed/completed state
genwal auto-compose enable                 # Enable configured mode + timer
genwal auto-compose enable --mode background_only
genwal auto-compose enable --delay 30 --interval 10
genwal auto-compose enable --no-timer      # Enable without installing systemd units
genwal auto-compose disable                # Disable + remove user timer units
genwal auto-compose check                  # Run one check (used by the timer)
genwal auto-compose check --display DP-1 --json
```

`genwal automation` is an alias for `genwal auto-compose`.

`enable` writes:

- `~/.config/systemd/user/gen-wal-auto-compose.service` — `Type=oneshot`,
  `ExecStart=<cli> auto-compose check`
- `~/.config/systemd/user/gen-wal-auto-compose.timer` — `OnBootSec=2min`,
  `OnUnitActiveSec=<interval>min`, `Persistent=true`

and best-effort runs `systemctl --user daemon-reload` and
`systemctl --user enable --now gen-wal-auto-compose.timer`. `disable` removes
the unit files and best-effort stops/disables the timer.

## State and lifecycle

Automation state lives under the existing locked state file
(`${XDG_STATE_HOME:-~/.local/state}/genwal/state.json`, version still `1`) in
an `automation` object with `observed`, `pending`, `cancelled`, and `completed`
records per display, plus `last_error` when relevant.

Each check:

1. **Observe** the active desktop snapshot and resolve its source/fingerprint
   without mutating the desktop. Unsupported plugins/remote sources are
   observed but never composed or flattened.
2. **Distinguish ownership**: active wallpapers whose path matches Gen-Wal's
   tracked current wallpaper are Gen-Wal changes, not external changes.
3. **Record external changes**: a new external original background updates the
   observation and schedules a pending job (`due_at = now + delay_minutes`) in
   persisted state. Gen-Wal does not apply anything during the delay. In
   `background_only` mode the job records `template_wallpaper_id` from the
   previously applied Gen-Wal wallpaper. If no such wallpaper with a valid
   content plan exists, the check returns structured `error: "no_refresh_target"`
   (with `detail` such as `no_template` or `invalid_content_plan`) and never
   falls back to configured content.
4. **Stale cancellation**: if the desktop changes again before the pending job
   is due, the old job is cancelled with a reason and a fresh delay starts for
   the new background.
5. **Recheck and compose/refresh**: when a pending job is due, verify the
   observed fingerprint still matches the desktop and the job is still current,
   claim the job, and render outside the state lock. In `configured` mode this
   composes configured/saved content over the new original background. In
   `background_only` mode it calls `WallpaperService.refresh_wallpaper()` with
   the job's `template_wallpaper_id`: exact saved content, palette snapshot and
   resolved layout are reused, saved content is not fetched, and only the
   background changes (plus minimal contrast adjustment if required). A
   changed template plan returns `no_refresh_target` with
   `detail: "template_plan_changed"`. Either mode creates a new catalog
   wallpaper ID and does not apply it by itself.
6. **Conditional apply**: inside the state lock, verify the source fingerprint,
   Gen-Wal ownership, and job identity are still valid, then apply only if
   automation is enabled and the job is still pending. If anything changed, the
   candidate is discarded/cancelled and nothing is applied.
7. **Crash recovery**: a stale `composing` claim (older than 10 minutes) is
   considered abandoned and is reset/recovered; an already-generated candidate
   for the current job is reconciled (reused and conditionally applied) instead
   of being left orphaned. The catalog is consulted so a crash between catalog
   creation and state update does not lose track of the candidate.

Only automation applies wallpapers automatically. Manual generation, preview,
composition, and MCP calls never apply.

## Safety properties

- Disabled by default; `check` without `enabled: true` never applies.
- Delay default is 60 minutes; the desktop is rechecked before composition and
  again before applying.
- Fingerprint checks cover both snapshot configuration and local image file
  contents (detecting in-place overwrites).
- Stale jobs are cancelled; conditional apply rejects changed fingerprints,
  changed ownership, or cancelled job IDs.
- State remains version `1` and is written atomically under the existing
  advisory file lock.
- Catalog cleanup protects wallpapers referenced by current/original/restore
  state, including automation candidates, pending `background_only` refresh
  templates, and the `refresh_of` lineage of protected wallpapers.
- Unsupported dynamic wallpaper plugins, remote sources, and missing backend
  capabilities are recorded as unsupported and are never replaced or
  flattened. Automation requires `read_current_wallpaper`,
  `resolve_local_background`, `apply_wallpaper`, and `restore_configuration`;
  checks return a structured `unsupported_capability` error otherwise. A
  backend without `multiple_displays` rejects non-primary display selection
  rather than applying globally.
- Each catalog entry stores a versioned content plan with exact content,
  composition preferences, palette snapshot and resolved layout metadata.
  Background-only refresh preserves these exactly; missing legacy or malformed
  plans return structured `content_plan_unavailable` / `invalid_content_plan`
  errors and automation maps them to `no_refresh_target`.

## Manual verification

```bash
genwal auto-compose status          # always prints JSON
genwal auto-compose check --json
systemctl --user list-timers 'gen-wal-auto-compose*'
journalctl --user -u gen-wal-auto-compose.service -n 50
```

To test without waiting, enable with `--delay 0`, change the desktop wallpaper
outside Gen-Wal, then run `genwal auto-compose check`. `check --json` returns
the structured action and reason for each display. For background-only mode,
apply a Gen-Wal wallpaper first, then enable with
`--mode background_only --delay 0` and change the desktop wallpaper externally.
