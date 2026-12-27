import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.desktop.models import DisplayInfo
from src.services.install_state import (
    capture_install_state,
    restore_dir,
    restore_install_state,
)
from tests.fakes import FakeBackend, plain_snapshot
from tests.helpers import isolated_xdg

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = str(REPO_ROOT / "src" / "cli.py")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class TestInstallStateRestore(unittest.TestCase):
    def _env_home(self, root: Path):
        home = root / "home"
        home.mkdir(parents=True, exist_ok=True)
        return home

    def _file_targets(self, root: Path, values):
        home = root / "home"
        return {
            "cli": home / ".local/bin/genwal",
            "completion": Path(values["XDG_DATA_HOME"])
            / "bash-completion/completions/genwal",
            "service": Path(values["XDG_CONFIG_HOME"])
            / "systemd/user/gen-wal.service",
            "timer": Path(values["XDG_CONFIG_HOME"])
            / "systemd/user/gen-wal.timer",
        }

    def test_fresh_install_restore_removes_new_state_and_restores_wallpaper(self):
        with isolated_xdg() as (root, values):
            home = self._env_home(root)
            with mock.patch.dict(os.environ, {"HOME": str(home)}):
                backend = FakeBackend(
                    initial={"DISPLAY-1": plain_snapshot("/original/desktop.jpg")}
                )
                install_dir = home / ".gen-wal"
                manifest = capture_install_state(
                    install_dir=str(install_dir),
                    include_install=True,
                    target_version="2.3.1",
                    backend=backend,
                )
                self.assertFalse(manifest["existed"]["config"])
                self.assertTrue(manifest["wallpaper"]["captured"])
                self.assertTrue((Path(restore_dir()) / "manifest.json").exists())

                # Simulate a fresh install creating config, data, state, cache,
                # the release tree and user integration files.
                write(Path(values["CONFIG_PATH"]), '{"theme": "minimal"}\n')
                write(Path(values["CONTENT_PATH"]), '{"items": []}\n')
                write(Path(values["STATE_PATH"]), '{"version": 1, "displays": {}}\n')
                write(Path(values["HISTORY_DIR"]) / "old.jpg", "history")
                write(install_dir / "src/version.py", '__version__ = "2.3.1"\n')
                write(install_dir / "venv/bin/python", "venv")
                for path in self._file_targets(root, values).values():
                    write(path, "generated")
                display = DisplayInfo(id="DISPLAY-1", index=0, primary=True)
                backend.set_wallpaper("/new/genwal.jpg", display)

                outcome = restore_install_state(backend=backend, run_commands=False)
                self.assertTrue(outcome.restored, outcome.message)
                self.assertTrue(outcome.wallpaper_restored)
                self.assertTrue(outcome.install_restored)
                self.assertEqual(
                    backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]),
                    "/original/desktop.jpg",
                )
                for path in (
                    values["CONFIG_PATH"],
                    values["CONTENT_PATH"],
                    values["STATE_PATH"],
                    values["HISTORY_DIR"],
                    str(install_dir),
                    *(str(path) for path in self._file_targets(root, values).values()),
                ):
                    self.assertFalse(os.path.exists(path), path)
                self.assertFalse(Path(restore_dir()).exists())

    def test_upgrade_restore_restores_previous_files_and_release_but_keeps_venv(self):
        with isolated_xdg() as (root, values):
            home = self._env_home(root)
            with mock.patch.dict(os.environ, {"HOME": str(home)}):
                backend = FakeBackend(
                    initial={"DISPLAY-1": plain_snapshot("/original/desktop.jpg")}
                )
                install_dir = home / ".gen-wal"
                write(Path(values["CONFIG_PATH"]), '{"image_provider": "waves"}\n')
                write(Path(values["CONTENT_PATH"]), '{"items": ["old"]}\n')
                write(Path(values["STATE_PATH"]), '{"version": 1, "displays": {}}\n')
                write(Path(values["HISTORY_DIR"]) / "keep.jpg", "old history")
                write(install_dir / ".genwal-release", "genwalv2.2.0\n")
                write(install_dir / "src/version.py", '__version__ = "2.2.0"\n')
                write(install_dir / "venv/old-dependency", "old dependency")
                files = self._file_targets(root, values)
                for index, path in enumerate(files.values()):
                    write(path, f"old-{index}")

                manifest = capture_install_state(
                    install_dir=str(install_dir),
                    include_install=True,
                    target_version="2.3.1",
                    previous_version="2.2.0",
                    backend=backend,
                )
                self.assertEqual(manifest["previous_version"], "2.2.0")
                self.assertTrue(manifest["existed"]["install"])
                self.assertTrue((Path(restore_dir()) / "install/src/version.py").exists())
                self.assertFalse((Path(restore_dir()) / "install/venv").exists())

                # Simulate the installer upgrading files and the new release.
                write(Path(values["CONFIG_PATH"]), '{"image_provider": "mesh"}\n')
                write(Path(values["CONTENT_PATH"]), '{"items": ["new"]}\n')
                write(install_dir / ".genwal-release", "genwalv2.3.1\n")
                write(install_dir / "src/version.py", '__version__ = "2.3.1"\n')
                write(install_dir / "venv/new-dependency", "new dependency")
                for index, path in enumerate(files.values()):
                    write(path, f"new-{index}")
                display = DisplayInfo(id="DISPLAY-1", index=0, primary=True)
                backend.set_wallpaper("/new/genwal.jpg", display)

                outcome = restore_install_state(backend=backend, run_commands=False)
                self.assertTrue(outcome.restored, outcome.message)
                self.assertTrue(outcome.wallpaper_restored)
                self.assertTrue(outcome.install_restored)
                self.assertEqual(
                    Path(values["CONFIG_PATH"]).read_text(),
                    '{"image_provider": "waves"}\n',
                )
                self.assertEqual(
                    Path(values["CONTENT_PATH"]).read_text(), '{"items": ["old"]}\n'
                )
                self.assertEqual(
                    (install_dir / ".genwal-release").read_text(),
                    "genwalv2.2.0\n",
                )
                self.assertEqual(
                    (install_dir / "src/version.py").read_text(),
                    '__version__ = "2.2.0"\n',
                )
                self.assertFalse((install_dir / "src/services/install_state.py").exists())
                self.assertTrue((install_dir / "venv/new-dependency").exists())
                self.assertEqual(
                    backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]),
                    "/original/desktop.jpg",
                )
                for index, path in enumerate(files.values()):
                    self.assertEqual(path.read_text(), f"old-{index}")

    def test_restore_without_snapshot_fails_cleanly(self):
        with isolated_xdg():
            outcome = restore_install_state(run_commands=False)
            self.assertFalse(outcome.restored)
            self.assertEqual(outcome.reason, "no_backup")
            self.assertIn("No saved state", outcome.message)

    def test_restore_wallpaper_failure_keeps_snapshot_for_retry(self):
        with isolated_xdg() as (root, values):
            home = self._env_home(root)
            with mock.patch.dict(os.environ, {"HOME": str(home)}):
                backend = FakeBackend()
                capture_install_state(
                    install_dir=str(home / ".gen-wal"),
                    include_install=True,
                    backend=backend,
                )
                backend.fail_restore = True
                outcome = restore_install_state(backend=backend, run_commands=False)
                self.assertFalse(outcome.restored)
                self.assertEqual(outcome.reason, "restore_failed")
                self.assertTrue(Path(restore_dir()).exists())

                backend.fail_restore = False
                retry = restore_install_state(backend=backend, run_commands=False)
                self.assertTrue(retry.restored, retry.message)


class TestRestoreCli(unittest.TestCase):
    def test_cli_restore_without_snapshot_reports_error(self):
        with tempfile.TemporaryDirectory(prefix="genwal-restore-cli-") as tmp:
            root = Path(tmp)
            env = os.environ.copy()
            env.update(
                {
                    "HOME": str(root / "home"),
                    "XDG_CONFIG_HOME": str(root / "config"),
                    "XDG_DATA_HOME": str(root / "data"),
                    "XDG_CACHE_HOME": str(root / "cache"),
                    "XDG_STATE_HOME": str(root / "state"),
                }
            )
            result = subprocess.run(
                [sys.executable, CLI, "restore"],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("No saved state", result.stderr)
            self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
