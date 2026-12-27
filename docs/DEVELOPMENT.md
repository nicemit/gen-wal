# Development

## Setup

Gen-Wal runs from the source tree with Python 3.10+.

```bash
git clone https://github.com/nicemit/gen-wal
cd gen-wal
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python3 src/cli.py preview
```

`main.py` is a legacy entrypoint that forwards to `src/cli.py`.

To install the local checkout in place with the normal user integration:

```bash
bash install.sh --source .
```

## Tests

```bash
# Base install; MCP tests are skipped
python3 -m unittest discover -s tests -t .

# Tests including the MCP server
pip install -r requirements-mcp.txt
python3 -m unittest discover -s tests -t .
```

The installer tests run `install.sh` end to end with GitHub, systemd and pip
stubbed out. They also assert that `docs/install` matches `install.sh`.

## Project structure

| Path | Contents |
| :--- | :--- |
| `src/cli.py` | CLI entry point (argparse) |
| `src/pipeline.py` | Generation and application pipeline |
| `src/config.py` | XDG paths and JSON config loading |
| `src/content/` | Content model, providers and local JSON storage |
| `src/composition/` | Presets, typography, safe areas, contrast and rendering |
| `src/services/` | `WallpaperService`, catalog, state, automation and install restore |
| `src/desktop/` | KDE Plasma, GNOME and capability model |
| `src/providers/` | Image, palette and quote providers |
| `src/mcp_server/` | Optional stdio MCP server |
| `themes/` | Bundled theme presets |
| `assets/fonts/` | Bundled fonts |
| `config.example.json` | Annotated configuration reference |
| `install.sh`, `uninstall.sh` | Installer and uninstaller |
| `docs/` | Documentation and website published by GitHub Pages |

## Providers

Write custom providers with:

```bash
genwal providers create image my-provider
genwal providers create palette my-palette
genwal providers create quote my-quotes
```

See [CREATE_PROVIDER.md](CREATE_PROVIDER.md) for the provider interface and
examples.

## Website and installer publishing

The website is published from `docs/` by `.github/workflows/pages.yml`. The
workflow copies `install.sh` to `docs/install` before deploying so
`https://gen-wal.carboralabs.com/install` always serves the repository
installer.

When changing `install.sh`, update the published copy too:

```bash
cp install.sh docs/install
```

The test suite checks that the two files are identical.
