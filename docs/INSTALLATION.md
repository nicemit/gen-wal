# Installation

Gen-Wal installs per user from a published
[GitHub release](https://github.com/nicemit/gen-wal/releases). It never installs
an unreleased branch. The latest stable release is installed by default.

## Requirements

- Linux desktop with KDE Plasma or GNOME for wallpaper application. Other
  desktops can still generate and preview wallpapers.
- `python3`, `curl`, `tar` and a Python `venv`. On Debian/Ubuntu the installer
  installs missing `python3`, `python3-venv`, `python3-pip`, `curl` and `tar`
  with `apt-get`. On other distributions, install Python 3.10+ and its `venv`
  module yourself first. Git is not needed.
- Optional MCP support requires the `mcp>=2,<3` Python package, installed into
  Gen-Wal's virtual environment by the installer.

## Install

```bash
curl -fsSL https://gen-wal.carboralabs.com/install | bash
```

The installer:

1. Resolves the latest stable release (tags use the form `genwalv2.4.0`) or the
   requested version and stops with a clear error if it does not exist.
2. Saves the current desktop wallpaper and existing Gen-Wal files under
   `$XDG_STATE_HOME/genwal-restore` for `genwal restore`. This also applies on
   a fresh install, where no Gen-Wal files existed yet.
3. Unpacks the release to `~/.gen-wal`, reuses the existing virtual
   environment on upgrades or creates one, and installs `requirements.txt`.
4. Creates `~/.config/genwal/config.json` (mode `0600`, directory `0700`) and
   the starter goals at `~/.local/share/genwal/content.json` on first install.
   Existing configuration, provider choice and API keys are kept on upgrades.
5. Asks whether to install optional MCP support, which image provider to use
   and that provider's API key. Keys are typed without echo and stored only in
   `config.json`. Press Enter to skip a key and add it later with
   `genwal ai key set --provider NAME`.
6. Installs a systemd user service and daily timer (`gen-wal.timer`) at 06:30,
   or keeps your existing time on upgrades. Change it later with
   `genwal schedule set HH:MM`.
7. Installs the `genwal` command to `~/.local/bin` and bash completion.

No terminal? The installer runs non-interactively: OpenRouter is selected
without a key on a fresh install, and MCP is skipped unless `--mcp` or
`GENWAL_MCP=1` is given. API keys are never read from options or environment
variables.

## Options

Pass options after `bash -s --`:

```bash
curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --version 2.4.0
curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --mcp
curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --yes --no-mcp --provider pollinations
```

| Option | Environment variable | Meaning |
| :--- | :--- | :--- |
| `--version X` | `GENWAL_VERSION` | Install release `X` instead of the latest stable release |
| `--mcp` / `--no-mcp` | `GENWAL_MCP=1` / `0` | Install (or skip) optional MCP support without asking |
| `--provider NAME` | | Image provider: `openrouter` (default), `pollinations` or `local` |
| `--schedule HH:MM` | `GENWAL_SCHEDULE` | Daily refresh time (default `06:30`, or the current schedule) |
| `--yes`, `--non-interactive` | `GENWAL_NONINTERACTIVE=1` | Never prompt; use options and defaults |
| `--source DIR` | | Development: install in place from a local checkout |

## Upgrade

Run the same install command again. Existing configuration, provider keys,
schedule and the shared virtual environment are kept. The installer replaces
the restore snapshot with the state from just before that upgrade.

## Roll back

```bash
genwal restore
```

Restores the wallpaper, configuration, content, themes, catalog, cache,
CLI/systemd integration and previous release files saved before the last
install or upgrade. On a fresh install, it restores the original wallpaper and
removes the files created by the installer. The shared virtual environment is
preserved when returning to a previous release. A successful restore consumes
the snapshot; the next install or upgrade replaces it.

`genwal restore` is CLI-only and is not exposed as an MCP tool. Use
`genwal unset` to restore only the desktop wallpaper while Gen-Wal's wallpaper
is still active, and `unset_wallpaper` for the equivalent MCP tool.

## Files and paths

| Path | Contents |
| :--- | :--- |
| `~/.gen-wal` | Installed release, wrapper environment and `venv` |
| `~/.local/bin/genwal` | CLI wrapper |
| `~/.config/genwal/config.json` | Configuration and provider keys |
| `~/.local/share/genwal/content.json` | Goals, reminders and other content |
| `~/.local/share/genwal/themes/` | User themes |
| `~/.local/share/genwal/providers/` | User providers |
| `~/.local/state/genwal/` | Wallpaper state and catalog |
| `~/.local/state/genwal-restore/` | Pre-install restore snapshot |
| `~/.cache/genwal/` | History and AI response cache |

The CLI and installer honor XDG environment variables.

## Desktop compatibility

| Desktop | Status | Notes |
| :--- | :--- | :--- |
| KDE Plasma | Supported | Plasma DBus API through `gdbus`/`busctl`; per-display wallpapers; display geometry from `kscreen-doctor`. Restores the original wallpaper plugin and its parameters. |
| GNOME | Supported | `gsettings org.gnome.desktop.background`. GNOME wallpaper settings are global, so selecting a non-primary display returns `unsupported_capability`. |
| Other desktops | Not supported | Generation and preview still work. Applying returns a structured `unsupported_desktop` error; nothing is changed. |

Current-desktop composition needs a wallpaper that resolves to a local image.
Dynamic plugins such as KDE's `org.kde.potd` and remote image URLs are reported
as unsupported and are never flattened or replaced.

## Optional MCP server

MCP support is installed when you answer `y` to the installer's optional MCP
question or pass `--mcp`. It installs `requirements-mcp.txt` into Gen-Wal's
virtual environment and prints client snippets for OpenCode, Claude Code and a
generic agent prompt. **Make sure the installer reports `MCP : installed`
before connecting an agent.** Installing the dependency does not register the
server; add a local stdio server named `genwal` that runs `genwal mcp` to your
client. Do not run `genwal mcp` directly in a terminal; clients launch it.

```bash
# answer y to the MCP question
curl -fsSL https://gen-wal.carboralabs.com/install | bash

# or include MCP support non-interactively
curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --mcp

# add MCP dependencies only, without re-running the installer
~/.gen-wal/venv/bin/python -m pip install -r ~/.gen-wal/requirements-mcp.txt
```

Ask any coding agent to add it with this prompt:

```text
Add the Gen-Wal MCP server (https://github.com/nicemit/gen-wal) to my MCP configuration:
local stdio server "genwal", command "genwal", args ["mcp"], enabled.
Use ~/.local/bin/genwal if genwal is not on PATH. Leave other servers unchanged.
```

Without MCP dependencies, `genwal mcp` prints install instructions instead of
a traceback. See [MCP.md](MCP.md) for OpenCode, Claude Code and other client
configuration.

## Uninstall

```bash
genwal uninstall
```

Removes the installed release, CLI wrapper, bash completion, systemd units,
configuration, themes and cache for your user.
