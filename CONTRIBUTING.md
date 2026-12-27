# Contributing to Gen-Wal

Thanks for considering contributing! This is a personal project, but issues and
pull requests are welcome.

## Development setup

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for setup, tests, project
layout and publishing details.

```bash
git clone https://github.com/nicemit/gen-wal.git
cd gen-wal
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python3 src/cli.py preview
```

Run the tests with:

```bash
python3 -m unittest discover -s tests -t .
```

Install `requirements-mcp.txt` first to include the optional MCP tests.

## How you can help

- **Add a theme**: see the bundled themes in `themes/`.
- **Fix desktop integration**: KDE Plasma and GNOME are supported; test fixes
  against your desktop session.
- **Add a provider**: use `genwal providers create` and see
  [docs/CREATE_PROVIDER.md](docs/CREATE_PROVIDER.md).
- **Improve docs or the website**: the website is the `docs/` directory.

## Pull requests

1. Fork the repository.
2. Create a branch from `dev` (for example
   `git checkout -b feature/amazing-theme`).
3. Keep changes focused and add or update tests when behavior changes.
4. Run the test suite and open a pull request.

## Philosophy

- **Keep it simple**: no GUI, no database, no cloud accounts.
- **Local-first**: core generation works offline by default.
- **One config**: settings live in `~/.config/genwal/config.json`.
- **Deterministic**: the same seed produces the same wallpaper.
