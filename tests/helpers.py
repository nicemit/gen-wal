"""Shared test helpers (not a test module)."""
import contextlib
import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import src.config as config
import src.history as history
import src.pipeline as pipeline
import src.providers as providers
import src.providers.quotes.csv_prov as csv_prov
import src.themes as themes


@contextlib.contextmanager
def isolated_xdg():
    """Point every Gen-Wal XDG path at a throwaway directory.

    Modules that do ``from src.config import HISTORY_DIR`` snapshot the value at
    import time, so each one is patched explicitly.
    """
    tmp = tempfile.mkdtemp(prefix="genwal-test-")
    try:
        root = Path(tmp)
        config_home = root / "config"
        data_home = root / "data"
        cache_home = root / "cache"
        state_home = root / "state"

        values = {
            "XDG_CONFIG_HOME": str(config_home),
            "CONFIG_DIR": str(config_home / "genwal"),
            "CONFIG_PATH": str(config_home / "genwal" / "config.json"),
            "XDG_DATA_HOME": str(data_home),
            "THEMES_DIR": str(data_home / "genwal" / "themes"),
            "CONTENT_PATH": str(data_home / "genwal" / "content.json"),
            "XDG_CACHE_HOME": str(cache_home),
            "HISTORY_DIR": str(cache_home / "genwal" / "history"),
            "XDG_STATE_HOME": str(state_home),
            "STATE_DIR": str(state_home / "genwal"),
            "STATE_PATH": str(state_home / "genwal" / "state.json"),
            "RESTORE_DIR": str(state_home / "genwal-restore"),
            "PROVIDERS_DIR": str(data_home / "genwal" / "providers"),
        }

        with contextlib.ExitStack() as stack:
            for name, value in values.items():
                stack.enter_context(mock.patch.object(config, name, value))
            stack.enter_context(mock.patch.object(providers, "PROVIDERS_DIR", values["PROVIDERS_DIR"]))
            stack.enter_context(mock.patch.object(history, "HISTORY_DIR", values["HISTORY_DIR"]))
            stack.enter_context(mock.patch.object(pipeline, "HISTORY_DIR", values["HISTORY_DIR"]))
            stack.enter_context(mock.patch.object(themes, "THEMES_DIR", values["THEMES_DIR"]))
            stack.enter_context(mock.patch.object(csv_prov, "XDG_DATA_HOME", str(data_home)))
            yield root, values
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def write_config(values, data):
    path = Path(values["CONFIG_PATH"])
    path.parent.mkdir(parents=True, exist_ok=True)
    import json

    path.write_text(json.dumps(data))
    return path
