import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import src.config as config
import src.pipeline as pipeline
from src.desktop.base import BackendError
import src.desktop as desktop
from src.desktop.models import DisplayInfo
from src.services import state as state_module
from src.services.storage import atomic_write_json, atomic_write_text, file_lock
from src.services.wallpaper_service import WallpaperService
from tests.fakes import FakeBackend, plain_snapshot
from tests.helpers import isolated_xdg, write_config


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)

BASE_CONFIG = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 42,
    "resolution": {"width": 160, "height": 90},
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "color_mode": "balanced",
}


class TestWallpaperServiceGeneration(unittest.TestCase):
    def test_generate_and_preview_never_touch_desktop(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            output = io.StringIO()
            with redirect_stdout(output):
                preview = service.preview(log=True)
            self.assertTrue(preview.preview)
            self.assertTrue(os.path.isfile(preview.path))
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(preview.width, 160)
            self.assertEqual(preview.height, 90)
            self.assertEqual(preview.seed, 42)
            self.assertEqual(preview.image_provider, "mesh")
            try:
                with redirect_stdout(io.StringIO()):
                    generated = service.generate(preview=False, log=False)
                self.assertFalse(generated.preview)
                self.assertTrue(os.path.isfile(generated.path))
                self.assertEqual(os.path.dirname(generated.path), values["HISTORY_DIR"])
                self.assertEqual(backend.set_calls, [])
                payload = json.loads(json.dumps(generated.to_dict()))
                self.assertEqual(payload["path"], generated.path)
            finally:
                if os.path.exists(preview.path):
                    os.remove(preview.path)

    def test_pipeline_compatibility_calls_set_wallpaper_hook(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            with mock.patch.object(pipeline, "set_wallpaper") as set_wall, redirect_stdout(io.StringIO()):
                result = pipeline.run_pipeline(preview=False)
            set_wall.assert_called_once_with(result.path)
            self.assertTrue(os.path.isfile(result.path))


class TestWallpaperServiceApplyUnset(unittest.TestCase):
    def test_apply_captures_previous_and_unset_restores_across_restart(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            target = os.path.join(values["HISTORY_DIR"], "new.jpg")
            os.makedirs(values["HISTORY_DIR"], exist_ok=True)
            open(target, "wb").close()

            result = service.apply_file(target)
            self.assertTrue(result.applied)
            self.assertTrue(result.previous_captured)
            self.assertFalse(result.preserved_previous)
            self.assertEqual(result.backend, "fake")
            self.assertEqual(result.display_id, "DISPLAY-1")
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), target)

            raw_state = read_json(values["STATE_PATH"])
            self.assertEqual(raw_state["version"], 1)
            entry = raw_state["displays"]["fake:DISPLAY-1"]
            self.assertEqual(entry["current"]["path"], target)
            self.assertEqual(entry["previous"]["source_path"], "/previous/wallpaper.jpg")
            self.assertEqual(entry["previous"]["snapshot"]["plugin"], "plain-image")

            # Simulated application restart: brand new service/state objects.
            backend2 = FakeBackend()
            backend2.force_snapshot("DISPLAY-1", plain_snapshot(target))
            service2 = WallpaperService(backend=backend2)
            status = service2.get_status()
            self.assertTrue(status.supported)
            self.assertTrue(status.applied_by_genwal)
            self.assertEqual(status.active_path, target)
            self.assertEqual(status.tracked_path, target)
            self.assertTrue(status.previous_available)
            self.assertEqual(status.previous_path, "/previous/wallpaper.jpg")

            unset = service2.unset()
            self.assertTrue(unset.restored, unset.message)
            self.assertEqual(unset.restored_path, "/previous/wallpaper.jpg")
            self.assertEqual(backend2.path_from_snapshot(backend2.snapshots["DISPLAY-1"]), "/previous/wallpaper.jpg")
            self.assertEqual(len(backend2.restore_calls), 1)
            remaining = read_json(values["STATE_PATH"])
            self.assertEqual(remaining["displays"], {})

    def test_second_apply_preserves_original_previous_wallpaper(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            first = "/tmp/genwal-first.jpg"
            second = "/tmp/genwal-second.jpg"

            r1 = service.apply_file(first)
            self.assertTrue(r1.previous_captured)
            r2 = service.apply_file(second)
            self.assertTrue(r2.applied)
            self.assertFalse(r2.previous_captured)
            self.assertTrue(r2.preserved_previous)

            unset = service.unset()
            self.assertTrue(unset.restored)
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), "/previous/wallpaper.jpg")
            self.assertNotEqual(unset.restored_path, first)

    def test_user_wallpaper_change_becomes_new_previous_on_next_apply(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            service.apply_file("/tmp/genwal-first.jpg")
            backend.force_snapshot("DISPLAY-1", plain_snapshot("/user/changed.jpg"))

            result = service.apply_file("/tmp/genwal-second.jpg")
            self.assertTrue(result.previous_captured)
            self.assertFalse(result.preserved_previous)
            unset = service.unset()
            self.assertTrue(unset.restored)
            self.assertEqual(unset.restored_path, "/user/changed.jpg")
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), "/user/changed.jpg")

    def test_unset_leaves_user_wallpaper_untouched_when_genwal_not_active(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            service.apply_file("/tmp/genwal-first.jpg")
            backend.force_snapshot("DISPLAY-1", plain_snapshot("/user/new.jpg"))

            result = service.unset()
            self.assertFalse(result.restored)
            self.assertEqual(result.reason, "wallpaper_changed")
            self.assertEqual(backend.restore_calls, [])
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), "/user/new.jpg")
            # State is kept, but status correctly reports Gen-Wal is not active.
            status = service.get_status()
            self.assertFalse(status.applied_by_genwal)
            self.assertEqual(status.active_path, "/user/new.jpg")
            self.assertEqual(status.tracked_path, "/tmp/genwal-first.jpg")

    def test_unset_without_state_is_error_not_default_wallpaper(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            result = service.unset()
            self.assertFalse(result.restored)
            self.assertEqual(result.reason, "no_state")
            self.assertEqual(backend.restore_calls, [])

    def test_apply_and_unset_failures_return_structured_errors_without_corrupting_state(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)

            backend.fail_get_snapshot = True
            result = service.apply_file("/tmp/x.jpg")
            self.assertFalse(result.applied)
            self.assertEqual(result.error, "snapshot_error")
            self.assertFalse(os.path.exists(values["STATE_PATH"]))
            backend.fail_get_snapshot = False

            backend.fail_set = True
            result = service.apply_file("/tmp/x.jpg")
            self.assertFalse(result.applied)
            self.assertEqual(result.error, "backend_error")
            self.assertFalse(os.path.exists(values["STATE_PATH"]))
            backend.fail_set = False

            service.apply_file("/tmp/x.jpg")
            backend.fail_restore = True
            result = service.unset()
            self.assertFalse(result.restored)
            self.assertEqual(result.reason, "restore_failed")
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), "/tmp/x.jpg")
            self.assertEqual(service.get_status().tracked_path, "/tmp/x.jpg")

    def test_multi_display_state_is_tracked_per_display(self):
        displays = [
            DisplayInfo(id="LEFT", index=0, name="LEFT", width=1920, height=1080, primary=True),
            DisplayInfo(id="RIGHT", index=1, name="RIGHT", width=2560, height=1440, x=1920),
        ]
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend(displays=displays)
            service = WallpaperService(backend=backend)
            primary = service.apply_file("/tmp/left.jpg")
            secondary = service.apply_file("/tmp/right.jpg", display="RIGHT")
            self.assertTrue(primary.applied)
            self.assertTrue(secondary.applied)
            self.assertEqual(secondary.display_id, "RIGHT")

            state = read_json(values["STATE_PATH"])
            self.assertEqual(sorted(state["displays"].keys()), ["fake:LEFT", "fake:RIGHT"])

            unset_left = service.unset()
            self.assertTrue(unset_left.restored)
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["LEFT"]), "/previous/wallpaper.jpg")
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["RIGHT"]), "/tmp/right.jpg")
            self.assertTrue(service.get_status(display="RIGHT").applied_by_genwal)

            unset_right = service.unset(display=1)
            self.assertTrue(unset_right.restored)
            self.assertEqual(unset_right.display_id, "RIGHT")
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["RIGHT"]), "/previous/wallpaper.jpg")

    def test_unsupported_desktop_returns_clear_errors(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            env = {"XDG_CURRENT_DESKTOP": "UnknownDE"}
            service = WallpaperService(env=env)
            result = service.apply_file("/tmp/x.jpg")
            self.assertFalse(result.applied)
            self.assertEqual(result.error, "unsupported_desktop")
            self.assertIn("not fully supported", result.message)
            unset = service.unset()
            self.assertFalse(unset.restored)
            self.assertEqual(unset.reason, "unsupported_desktop")
            status = service.get_status()
            self.assertFalse(status.supported)
            self.assertEqual(status.backend, "unsupported")

    def test_display_lookup_and_status_display_info_fallback_resolution(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend(
                displays=[DisplayInfo(id="primary", index=0, name="primary", width=0, height=0, primary=True)]
            )
            service = WallpaperService(backend=backend)
            info = service.get_display_info()
            self.assertEqual(info[0]["width"], 160)
            self.assertEqual(info[0]["height"], 90)
            result = service.apply_file("/tmp/x.jpg", display="missing-display")
            self.assertFalse(result.applied)
            self.assertEqual(result.error, "display_not_found")


class TestStatePersistence(unittest.TestCase):
    def test_state_is_versioned_and_unknown_future_version_is_rejected(self):
        state = state_module.default_state()
        self.assertEqual(state["version"], state_module.STATE_VERSION)
        self.assertEqual(state["displays"], {})
        with self.assertRaises(state_module.StateError):
            state_module.migrate_state({"displays": {}})
        with self.assertRaises(state_module.StateError):
            state_module.migrate_state({"version": 999, "displays": {}})
        with self.assertRaises(state_module.StateError):
            state_module.migrate_state({"version": 1, "displays": []})
        migrated = state_module.migrate_state({"version": 1, "displays": {}, "extra": True})
        self.assertEqual(migrated["version"], 1)

    def test_load_state_missing_returns_default_and_corrupt_raises(self):
        with isolated_xdg() as (_, values):
            self.assertEqual(state_module.load_state(), state_module.default_state())
            os.makedirs(os.path.dirname(values["STATE_PATH"]), exist_ok=True)
            with open(values["STATE_PATH"], "w") as f:
                f.write("{not json")
            with self.assertRaises(state_module.StateError):
                state_module.load_state()

    def test_atomic_write_cleans_up_temp_on_failure_and_preserves_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "data.json")
            atomic_write_json(path, {"value": 1})
            self.assertEqual(read_json(path), {"value": 1})
            self.assertEqual(os.listdir(tmp), ["data.json"])
            with mock.patch("src.services.storage.os.replace", side_effect=OSError("boom")):
                with self.assertRaises(OSError):
                    atomic_write_json(path, {"value": 2})
            self.assertEqual(read_json(path), {"value": 1})
            self.assertEqual(os.listdir(tmp), ["data.json"])

    def test_state_lock_and_atomic_save_no_temp_files(self):
        with isolated_xdg() as (_, values):
            store = state_module.StateStore()
            def mutate(state):
                state["displays"]["fake:X"] = {"marker": 1}
            store.update(mutate)
            state_dir = os.path.dirname(values["STATE_PATH"])
            names = sorted(os.listdir(state_dir))
            self.assertEqual(names, ["state.json", "state.json.lock"])
            with file_lock(values["STATE_PATH"] + ".lock"):
                self.assertTrue(True)

    def test_config_mutations_use_lock_and_nested_path_update(self):
        with isolated_xdg() as (_, values):
            with mock.patch("src.config.atomic_write_json", wraps=config.atomic_write_json) as atomic:
                config.update_config_path("noise.opacity", 0.4)
                atomic.assert_called_once()
            saved = read_json(values["CONFIG_PATH"])
            self.assertEqual(saved["noise"]["opacity"], 0.4)
            config.merge_config({"nested": {"a": 1}})
            config.merge_config({"nested": {"b": 2}})
            saved = read_json(values["CONFIG_PATH"])
            self.assertEqual(saved["nested"], {"a": 1, "b": 2})


class TestDesktopDetection(unittest.TestCase):
    def test_kde_and_gnome_detection_and_preference(self):
        with mock.patch.object(desktop.KdePlasmaBackend, "is_available", return_value=True), \
             mock.patch.object(desktop.GnomeBackend, "is_available", return_value=True):
            self.assertIsInstance(desktop.detect_backend({"XDG_CURRENT_DESKTOP": "KDE"}), desktop.KdePlasmaBackend)
            env = {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}
            self.assertIsInstance(desktop.detect_backend(env), desktop.GnomeBackend)
            self.assertIsNone(desktop.detect_backend({"XDG_CURRENT_DESKTOP": "XFCE"}))
            self.assertIsInstance(
                desktop.detect_backend(env, preferred="gnome"), desktop.GnomeBackend
            )
            self.assertIsNone(desktop.detect_backend(env, preferred="unknown"))

    def test_detection_uses_kde_full_session_only_without_desktop(self):
        with mock.patch.object(desktop.KdePlasmaBackend, "is_available", return_value=True):
            self.assertIsInstance(
                desktop.detect_backend({"KDE_FULL_SESSION": "true"}), desktop.KdePlasmaBackend
            )
            # Explicit desktop wins over stale KDE env vars.
            self.assertIsNone(
                desktop.detect_backend({"XDG_CURRENT_DESKTOP": "XFCE", "KDE_FULL_SESSION": "true"})
            )


if __name__ == "__main__":
    unittest.main()
