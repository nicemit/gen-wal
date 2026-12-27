# Gen-Wal

See your list of things on something you see every day. Your desktop wallpaper.

Gen-Wal puts goals, reminders and things you want to keep in mind right on your
Linux desktop wallpaper. No app to open. No notifications to dismiss. Just a
little reminder, where you see it every day.

Website: **https://gen-wal.carboralabs.com**

Gen-Wal does not replace a task manager, notes app or productivity system; it
keeps information from your existing lists visible on your desktop. `done`
only changes how an item is displayed. There are no accounts, analytics or
tracking.

## What it does

- Stores goals, reminders, intentions, quotes or custom items in local JSON.
- Composes over procedural backgrounds, local images, the current desktop
  wallpaper or an optional AI image provider.
- Renders all text locally with Pillow, so the wording on the wallpaper is
  exact.
- Offers five visual presets plus typography, position, spacing, safe areas
  and automatic contrast controls.
- Works on KDE Plasma and GNOME, with safe restore of the previous wallpaper.
- Runs from the `genwal` CLI, optionally through MCP for AI agents, and on a
  daily systemd timer.
- Works without an API key; AI images and quotes are optional.

## Install

```bash
curl -fsSL https://gen-wal.carboralabs.com/install | bash
```

The installer downloads the latest published release and sets up Gen-Wal for
your user. Before changing anything, it saves your current wallpaper and
existing Gen-Wal files so `genwal restore` can roll back to the previous state
or version.

See [docs/INSTALLATION.md](docs/INSTALLATION.md) for requirements, installer
options, upgrades, restore, uninstall and MCP setup.

Optional MCP support is installed when the `curl` installer asks whether to
install MCP dependencies and you answer `y` (or pass `--mcp`). Make sure MCP
is installed before connecting an agent, then add the local stdio server named
`genwal` running `genwal mcp`. Clients launch `genwal mcp`; do not run it
directly in a terminal. See [docs/MCP.md](docs/MCP.md) for OpenCode, Claude
Code and a generic agent prompt.

## Quick start

```bash
genwal content list                         # Your goals and reminders
genwal content add "Protect focus time" --type goal
genwal content add "Call home" --type reminder
genwal preview --preset editorial           # Render without changing the desktop
genwal run                                  # Render and apply now
genwal history                              # History files with their catalog IDs
genwal unset                                # Restore your original wallpaper
genwal restore                              # Roll back the last install/upgrade
```

`genwal run` and `genwal preview` print the catalog ID of each new wallpaper.
Use it with `genwal refresh <id>` or an MCP tool.

## Documentation

| Document | Contents |
| :--- | :--- |
| [Installation](docs/INSTALLATION.md) | Requirements, installer options, MCP setup, upgrade, restore, uninstall |
| [Configuration](docs/CONFIGURATION.md) | Every config option and the full CLI reference |
| [Content](docs/CONTENT.md) | Content model, sources, storage and CLI |
| [Composition](docs/COMPOSITION.md) | Presets, typography, safe areas, contrast and examples |
| [Wallpaper service](docs/WALLPAPER_SERVICE.md) | Architecture, catalog, desktop backends, state and refresh |
| [Automation](docs/AUTOMATION.md) | Scheduled change detection and background-only refresh |
| [MCP server](docs/MCP.md) | Tools, resources, client setup and security |
| [AI providers](docs/AI_SETUP.md) | Optional AI backends, models and keys |
| [Custom providers](docs/CREATE_PROVIDER.md) | Write your own image, palette or quote provider |
| [Development](docs/DEVELOPMENT.md) | Source setup, tests and website publishing |

The same documents are published at
[gen-wal.carboralabs.com/documentation.html](https://gen-wal.carboralabs.com/documentation.html).

## Development

```bash
git clone https://github.com/nicemit/gen-wal
cd gen-wal
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python3 src/cli.py preview
python3 -m unittest discover -s tests -t .
```

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) and
[CONTRIBUTING.md](CONTRIBUTING.md) for the full workflow, MCP test setup and
website publishing.

## License

MIT
