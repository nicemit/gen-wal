import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from PIL import Image

from src.content.models import ContentError
from src.services.automation_service import (
    AutomationService,
    normalize_automation_config,
    render_systemd_units,
    write_systemd_units,
    remove_systemd_units,
)
from src.services.state import StateStore
from src.services.wallpaper_service import WallpaperService
from tests.fakes import FakeBackend, plain_snapshot
from tests.helpers import isolated_xdg, write_config

BASE_CONFIG = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 42,
    "resolution": {"width": 200, "height": 112},
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "color_mode": "balanced",
    "content": {
        "sources": [{"provider": "local_json", "enabled": True}]
    },
    "automation": {
        "enabled": True,
        "delay_minutes": 10,
        "check_interval_minutes": 5,
    },
}


def write_image(path, color=(30, 70, 110), size=(320, 180)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")
    return str(path)


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


class Clock:
    def __init__(self, start=None):
        self.now = start or datetime(2026, 1, 1, 12, 0, 0)

    def __call__(self):
        return self.now

    def advance(self, minutes):
        self.now += timedelta(minutes=minutes)


class TestAutomationConfig(unittest.TestCase):
    def test_defaults_disabled_and_validation(self):
        self.assertEqual(
            normalize_automation_config({}),
            {
                "enabled": False,
                "mode": "configured",
                "delay_minutes": 60,
                "check_interval_minutes": 15,
            },
        )
        with self.assertRaises(ContentError):
            normalize_automation_config({"automation": {"enabled": "yes"}})
        with self.assertRaises(ContentError):
            normalize_automation_config({"automation": {"delay_minutes": -1}})
        with self.assertRaises(ContentError):
            normalize_automation_config(
                {"automation": {"check_interval_minutes": 0}}
            )
        with self.assertRaises(ContentError):
            normalize_automation_config({"automation": {"mode": "unknown"}})

    def test_configure_and_systemd_units(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            service = AutomationService(backend=FakeBackend(), clock=Clock())
            cfg = service.configure(
                enabled=True,
                mode="background_only",
                delay_minutes=30,
                check_interval_minutes=7,
            )
            self.assertEqual(
                cfg,
                {
                    "enabled": True,
                    "mode": "background_only",
                    "delay_minutes": 30,
                    "check_interval_minutes": 7,
                },
            )
            saved = read_json(values["CONFIG_PATH"])["automation"]
            self.assertEqual(saved["delay_minutes"], 30)
            with tempfile.TemporaryDirectory() as tmp:
                service_path, timer_path = write_systemd_units(
                    "/home/user/genwal", 7, unit_dir=tmp
                )
                service_text = Path(service_path).read_text()
                timer_text = Path(timer_path).read_text()
                self.assertIn("/home/user/genwal auto-compose check", service_text)
                self.assertIn("OnUnitActiveSec=7min", timer_text)
                self.assertIn("Type=oneshot", service_text)
                removed = remove_systemd_units(unit_dir=tmp)
                self.assertEqual(len(removed), 2)
            text = render_systemd_units("/bin/genwal", 0)[1]
            self.assertIn("OnUnitActiveSec=1min", text)

    def test_disabled_check_does_not_touch_backend_or_create_state(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            cfg = {**BASE_CONFIG, "automation": {"enabled": False}}
            write_config(values, cfg)
            source = write_image(os.path.join(tmp, "bg.png"))
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(source)})
            automation = AutomationService(backend=backend, clock=Clock())
            result = automation.check()
            self.assertFalse(result["enabled"])
            self.assertEqual(result["action"], "disabled")
            self.assertEqual(backend.set_calls, [])
            self.assertFalse(Path(values["STATE_PATH"]).exists())


class TestAutomationWorkflow(unittest.TestCase):
    def test_external_change_delay_recheck_compose_apply_and_idempotency(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            first = write_image(os.path.join(tmp, "first.png"), color=(20, 40, 60))
            second = write_image(os.path.join(tmp, "second.png"), color=(120, 80, 30))
            first_before = Path(first).read_bytes()
            second_before = Path(second).read_bytes()
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(first)})
            clock = Clock()
            ws = WallpaperService(backend=backend)
            automation = AutomationService(wallpaper_service=ws, clock=clock)

            baseline = automation.check()
            self.assertEqual(baseline["action"], "baseline")
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(read_json(values["STATE_PATH"])["automation"]["pending"], {})

            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            scheduled = automation.check()
            self.assertEqual(scheduled["action"], "scheduled")
            pending = scheduled["pending"]
            self.assertEqual(pending["delay_minutes"], 10)
            self.assertEqual(pending["source_fingerprint"], scheduled["pending"]["source_fingerprint"])
            self.assertTrue(os.path.isfile(second))

            clock.advance(5)
            waiting = automation.check()
            self.assertEqual(waiting["action"], "waiting")
            self.assertEqual(backend.set_calls, [])

            clock.advance(5)
            applied = automation.check()
            self.assertEqual(applied["action"], "applied", applied)
            self.assertTrue(applied["applied"])
            self.assertTrue(os.path.isfile(applied["path"]))
            self.assertEqual(len(backend.set_calls), 1)
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), applied["path"])
            self.assertEqual(Path(first).read_bytes(), first_before)
            self.assertEqual(Path(second).read_bytes(), second_before)
            self.assertTrue(ws.get_status().applied_by_genwal)

            state = read_json(values["STATE_PATH"])
            self.assertNotIn("fake:DISPLAY-1", state["automation"]["pending"])
            original = state["displays"]["fake:DISPLAY-1"]["original_background"]
            self.assertEqual(original["source_path"], second)
            self.assertEqual(original["snapshot"], plain_snapshot(second))

            # Re-running the timer after apply must be idempotent and must
            # never compose over Gen-Wal's own output.
            again = automation.check()
            self.assertEqual(again["action"], "genwal_active")
            self.assertEqual(len(backend.set_calls), 1)
            restored = ws.restore_original_background()
            self.assertTrue(restored.restored)
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), second)
            self.assertEqual(Path(second).read_bytes(), second_before)
            self.assertEqual(Path(first).read_bytes(), first_before)

    def test_change_during_delay_cancels_stale_job_and_restarts_delay(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            first = write_image(os.path.join(tmp, "first.png"))
            second = write_image(os.path.join(tmp, "second.png"), color=(1, 2, 3))
            third = write_image(os.path.join(tmp, "third.png"), color=(200, 50, 20))
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(first)})
            clock = Clock()
            ws = WallpaperService(backend=backend)
            automation = AutomationService(wallpaper_service=ws, clock=clock)

            self.assertEqual(automation.check()["action"], "baseline")
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            job_a = automation.check()["pending"]
            clock.advance(5)
            backend.force_snapshot("DISPLAY-1", plain_snapshot(third))
            replaced = automation.check()
            self.assertEqual(replaced["action"], "scheduled")
            job_b = replaced["pending"]
            self.assertNotEqual(job_a["id"], job_b["id"])
            self.assertEqual(replaced["cancelled"]["id"], job_a["id"])
            self.assertEqual(replaced["cancelled"]["cancel_reason"], "source_changed")
            self.assertEqual(replaced["cancelled"]["source_path"], second)
            self.assertGreater(job_b["due_at_ts"], job_a["due_at_ts"])

            clock.advance(5)  # Original A due time: B is still waiting.
            still_waiting = automation.check()
            self.assertEqual(still_waiting["action"], "waiting")
            self.assertEqual(backend.set_calls, [])

            # New B due time (10 more minutes from t+5).
            clock.advance(5)
            applied = automation.check()
            self.assertEqual(applied["action"], "applied", applied)
            state = read_json(values["STATE_PATH"])
            self.assertEqual(
                state["displays"]["fake:DISPLAY-1"]["original_background"]["source_path"],
                third,
            )
            self.assertTrue(os.path.isfile(applied["path"]))

    def test_source_change_during_composition_discards_candidate(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            first = write_image(os.path.join(tmp, "first.png"))
            second = write_image(os.path.join(tmp, "second.png"), color=(5, 50, 90))
            third = write_image(os.path.join(tmp, "third.png"), color=(220, 200, 10))
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(first)})
            clock = Clock()
            ws = WallpaperService(backend=backend)
            automation = AutomationService(wallpaper_service=ws, clock=clock)
            automation.check()
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            automation.check()
            clock.advance(10)

            original_compose = ws.compose_current_wallpaper

            def compose_then_source_changes(**kwargs):
                result = original_compose(**kwargs)
                backend.force_snapshot("DISPLAY-1", plain_snapshot(third))
                return result

            with mock.patch.object(
                ws, "compose_current_wallpaper", side_effect=compose_then_source_changes
            ):
                result = automation.check()
            self.assertEqual(result["action"], "stale_cancelled")
            self.assertEqual(result["error"], "source_changed")
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), third)
            state = read_json(values["STATE_PATH"])
            self.assertEqual(state["automation"]["pending"], {})
            self.assertEqual(
                state["automation"]["cancelled"]["fake:DISPLAY-1"]["cancel_reason"],
                "source_changed",
            )
            # The new external background is picked up as a fresh delayed job.
            next_check = automation.check()
            self.assertEqual(next_check["action"], "scheduled")
            self.assertEqual(next_check["pending"]["source_path"], third)

    def test_crash_recovery_ready_candidate_is_applied_without_recomposing(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            first = write_image(os.path.join(tmp, "first.png"))
            second = write_image(os.path.join(tmp, "second.png"), color=(10, 100, 60))
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(first)})
            clock = Clock()
            ws = WallpaperService(backend=backend)
            automation = AutomationService(wallpaper_service=ws, clock=clock)
            automation.check()
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            scheduled = automation.check()
            job = scheduled["pending"]

            candidate = ws.compose_current_wallpaper()
            store = StateStore()
            with store.locked():
                state = store.load()
                pending = state["automation"]["pending"]["fake:DISPLAY-1"]
                pending["status"] = "ready"
                pending["candidate_wallpaper_id"] = candidate.wallpaper_id
                pending["candidate_path"] = candidate.path
                pending["composed_at"] = clock.now.isoformat(timespec="seconds")
                store.save(state)

            clock.advance(10)
            with mock.patch.object(
                ws,
                "compose_current_wallpaper",
                side_effect=AssertionError("must reuse ready candidate"),
            ):
                result = automation.check()
            self.assertEqual(result["action"], "applied", result)
            self.assertEqual(result["wallpaper_id"], candidate.wallpaper_id)
            self.assertEqual(result["job_id"], job["id"])
            self.assertEqual(len(backend.set_calls), 1)

    def test_crash_after_apply_with_missing_display_state_reconciles_from_catalog(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            first = write_image(os.path.join(tmp, "first.png"))
            second = write_image(os.path.join(tmp, "second.png"), color=(70, 20, 100))
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(first)})
            clock = Clock()
            ws = WallpaperService(backend=backend)
            automation = AutomationService(wallpaper_service=ws, clock=clock)
            automation.check()
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            automation.check()
            clock.advance(10)
            applied = automation.check()
            self.assertEqual(applied["action"], "applied")

            # Simulate a crash where the desktop points at the catalog image
            # but the display state write was lost.
            state = read_json(values["STATE_PATH"])
            del state["displays"]["fake:DISPLAY-1"]
            with open(values["STATE_PATH"], "w", encoding="utf-8") as handle:
                json.dump(state, handle)
            result = automation.check()
            self.assertEqual(result["action"], "genwal_active")
            repaired = read_json(values["STATE_PATH"])
            entry = repaired["displays"]["fake:DISPLAY-1"]
            self.assertEqual(entry["current"]["wallpaper_id"], applied["wallpaper_id"])
            self.assertEqual(entry["original_background"]["snapshot"], plain_snapshot(second))
            self.assertEqual(len(backend.set_calls), 1)

    def test_unsupported_dynamic_plugin_is_observed_without_composition(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            first = write_image(os.path.join(tmp, "first.png"))
            snapshot = {"plugin": "org.kde.potd", "parameters": {"Provider": "bing"}}
            backend = FakeBackend(initial={"DISPLAY-1": snapshot})
            from src.backgrounds.models import BackgroundSource

            backend.resolve_background = lambda snap, display=None: BackgroundSource(
                kind="current_desktop",
                provider="kde",
                display_id=getattr(display, "id", ""),
                plugin="org.kde.potd",
                parameters=dict(snap.get("parameters") or {}),
                snapshot=snap,
                fingerprint="potd-fp",
                supported=False,
                error="unsupported_wallpaper_plugin",
                message="KDE dynamic plugin org.kde.potd is not flattenable.",
            )
            automation = AutomationService(backend=backend, clock=Clock())
            result = automation.check()
            self.assertEqual(result["action"], "unsupported_source")
            self.assertEqual(result["error"], "unsupported_wallpaper_plugin")
            self.assertIn("org.kde.potd", result["message"])
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(backend.snapshots["DISPLAY-1"], snapshot)


if __name__ == "__main__":
    unittest.main()
