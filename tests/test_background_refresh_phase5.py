import copy
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from PIL import Image

from src.content.models import ContentError
from src.content.service import ContentService
from src.desktop.models import DisplayInfo
from src.services.automation_service import AutomationService
from src.services.creation import ContentPlanError
from src.services.state import StateStore
from src.services.wallpaper_catalog import CatalogError, WallpaperCatalog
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
}


def write_image(path, color=(30, 70, 110), size=(200, 112)):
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


def automation_config(mode="background_only", sources=True):
    config = copy.deepcopy(BASE_CONFIG)
    config["automation"] = {
        "enabled": True,
        "mode": mode,
        "delay_minutes": 10,
        "check_interval_minutes": 5,
    }
    if sources:
        config["content"] = {
            "sources": [{"provider": "local_json", "enabled": True}]
        }
    return config


class TestRefreshService(unittest.TestCase):
    def test_refresh_preserves_exact_content_palette_typography_and_layout(self):
        import src.providers as providers

        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            original = write_image(
                os.path.join(tmp, "original.png"), color=(12, 24, 40)
            )
            replacement = write_image(
                os.path.join(tmp, "replacement.png"), color=(20, 35, 55)
            )
            original_bytes = Path(original).read_bytes()
            replacement_bytes = Path(replacement).read_bytes()
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(original)})
            service = WallpaperService(backend=backend)
            preferences = {
                "preset": "editorial",
                "include_done": True,
                "show_title": True,
                "typography": {
                    "family": "sans",
                    "display_family": "serif",
                    "body_family": "mono",
                    "label_family": "mono",
                    "display_weight": "bold",
                    "body_weight": "medium",
                    "label_weight": "semibold",
                    "scale": 1.05,
                    "body_scale": 1.1,
                    "title_scale": 0.92,
                    "label_scale": 1.0,
                    "line_height": 1.46,
                    "letter_spacing": 0.025,
                    "alignment": "right",
                    "wrap": "balanced",
                },
                "safe_area": {"icons": {"side": "left", "size": 72}, "dock": 60},
                "contrast": {
                    "enabled": True,
                    "min_ratio": 4.5,
                    "tone": "auto",
                    "shadow": True,
                },
            }
            created = service.create_wallpaper(
                transient_content={
                    "title": "Sprint",
                    "items": [
                        {"id": "g2", "text": "Second goal", "type": "goal"},
                        {
                            "id": "r1",
                            "text": "Call home",
                            "type": "reminder",
                            "done": True,
                        },
                        {"id": "g1", "text": "First goal", "type": "intention"},
                    ],
                },
                preferences=preferences,
                background={"kind": "current_desktop"},
            )
            entry1 = service.get_wallpaper(created.wallpaper_id)
            plan1 = entry1["content_plan"]
            self.assertEqual(plan1["version"], 1)
            self.assertEqual(plan1["render_context"]["version"], 1)
            self.assertTrue(plan1["render_context"]["palette"])
            self.assertEqual(
                plan1["document"]["title"], "Sprint"
            )
            self.assertEqual(
                [item["id"] for item in plan1["document"]["items"]],
                ["g2", "r1", "g1"],
            )
            self.assertTrue(plan1["document"]["items"][1]["done"])
            composition1 = entry1["composition"]
            palette_snapshot = copy.deepcopy(plan1["render_context"]["palette"])

            backend.force_snapshot("DISPLAY-1", plain_snapshot(replacement))
            real_get_provider = providers.get_provider

            def guarded_get_provider(category, name, cfg):
                if category == "palette":
                    raise AssertionError("refresh must reuse the saved palette")
                return real_get_provider(category, name, cfg)

            with mock.patch(
                "src.providers.get_provider", side_effect=guarded_get_provider
            ):
                refreshed = service.refresh_wallpaper(
                    created.wallpaper_id, reason="unit-test"
                )

            self.assertTrue(refreshed.refreshed)
            self.assertNotEqual(refreshed.wallpaper_id, created.wallpaper_id)
            self.assertNotEqual(refreshed.path, created.path)
            self.assertFalse(refreshed.applied)
            self.assertEqual(refreshed.refresh_of, created.wallpaper_id)
            self.assertEqual(backend.set_calls, [])
            self.assertTrue(os.path.isfile(refreshed.path))

            entry2 = service.get_wallpaper(refreshed.wallpaper_id)
            plan2 = entry2["content_plan"]
            self.assertEqual(plan2["document"], plan1["document"])
            self.assertEqual(
                [item["id"] for item in plan2["document"]["items"]],
                [item["id"] for item in plan1["document"]["items"]],
            )
            self.assertEqual(
                [item["type"] for item in plan2["document"]["items"]],
                ["goal", "reminder", "intention"],
            )
            self.assertEqual(
                [item["done"] for item in plan2["document"]["items"]],
                [False, True, False],
            )
            self.assertEqual(entry2["content_summary"], entry1["content_summary"])
            self.assertEqual(entry2["quote"], entry1["quote"])
            self.assertEqual(entry2["content_mode"], entry1["content_mode"])
            self.assertEqual(plan2["composition"], plan1["composition"])
            self.assertEqual(plan2["resolution"], plan1["resolution"])
            self.assertEqual(plan2["preset"], plan1["preset"])
            self.assertEqual(
                plan2["render_context"]["palette"], palette_snapshot
            )
            self.assertEqual(
                plan2["render_context"]["palette_provider"],
                plan1["render_context"]["palette_provider"],
            )
            self.assertEqual(
                plan2["render_context"]["layout_snapshot"]["font_sizes"],
                plan1["render_context"]["layout_snapshot"]["font_sizes"],
            )
            self.assertEqual(
                plan2["render_context"]["layout_snapshot"]["typography"],
                plan1["render_context"]["layout_snapshot"]["typography"],
            )

            composition2 = entry2["composition"]
            for key in (
                "preset",
                "canvas",
                "safe_area",
                "content_rect",
                "columns",
                "items_total",
                "items_rendered",
                "items",
                "title_box",
                "title_omitted",
                "truncated",
                "dropped_items",
                "font_sizes",
                "typography",
                "fonts_used",
            ):
                self.assertEqual(composition2[key], composition1[key], key)
            self.assertEqual(composition2["text_color"], composition1["text_color"])
            if composition2["accent_color"] != composition1["accent_color"]:
                self.assertTrue(
                    entry2["refresh"]["contrast_adjustment"]["accent_changed"]
                )
            self.assertTrue(entry2["refresh"]["layout_reused"])
            self.assertEqual(entry2["refresh"]["layout_deviations"], [])
            self.assertTrue(entry2["refresh"]["palette_reused"])
            self.assertEqual(
                entry2["refresh"], refreshed.adjustments
            )
            self.assertEqual(entry2["background"]["path"], replacement)
            self.assertEqual(
                entry2["original_background"]["source_path"], replacement
            )
            self.assertEqual(entry2["refresh_of"], created.wallpaper_id)
            self.assertEqual(entry2["refresh_reason"], "unit-test")
            self.assertEqual(entry2["generation_status"], "completed")
            self.assertEqual(entry2["application_status"], "not_applied")
            self.assertEqual(Path(original).read_bytes(), original_bytes)
            self.assertEqual(Path(replacement).read_bytes(), replacement_bytes)

    def test_refresh_uses_saved_content_snapshot_without_fetching_or_mutating_saved_content(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, automation_config(sources=True))
            original = write_image(os.path.join(tmp, "original.png"))
            replacement = write_image(
                os.path.join(tmp, "replacement.png"), color=(50, 60, 70)
            )
            content_service = ContentService(
                config=read_json(values["CONFIG_PATH"])
            )
            content_service.add_item("Original saved goal", type="goal")
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(original)})
            service = WallpaperService(backend=backend)
            created = service.create_wallpaper(content_mode="saved")
            entry1 = service.get_wallpaper(created.wallpaper_id)
            self.assertIn("Original saved goal", entry1["quote"])

            # The user changes saved goals after generating the wallpaper.
            content_service.add_item("Later goal that must not appear", type="goal")
            items = content_service.list_items()
            original_item = next(
                item for item in items if item.text == "Original saved goal"
            )
            content_service.update_item(
                original_item.id, text="Edited original goal"
            )
            saved_after = Path(values["CONTENT_PATH"]).read_bytes()

            backend.force_snapshot("DISPLAY-1", plain_snapshot(replacement))
            with mock.patch(
                "src.content.service.ContentService.collect",
                side_effect=AssertionError("refresh must not fetch saved content"),
            ):
                refreshed = service.refresh_wallpaper(created.wallpaper_id)

            entry2 = service.get_wallpaper(refreshed.wallpaper_id)
            self.assertEqual(
                entry2["content_plan"]["document"],
                entry1["content_plan"]["document"],
            )
            texts = [
                item["text"]
                for item in entry2["content_plan"]["document"]["items"]
            ]
            self.assertIn("Original saved goal", texts)
            self.assertNotIn("Later goal that must not appear", texts)
            self.assertNotIn("Edited original goal", texts)
            self.assertEqual(entry2["content_summary"], entry1["content_summary"])
            self.assertEqual(Path(values["CONTENT_PATH"]).read_bytes(), saved_after)

    def test_repeated_refresh_never_stacks_and_restore_returns_latest_external(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            first = write_image(os.path.join(tmp, "first.png"), color=(10, 20, 30))
            second = write_image(os.path.join(tmp, "second.png"), color=(40, 50, 60))
            third = write_image(os.path.join(tmp, "third.png"), color=(70, 80, 90))
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(first)})
            service = WallpaperService(backend=backend)

            w1 = service.create_wallpaper(
                transient_content={"items": ["Stable content"]},
                background={"kind": "current_desktop"},
            )
            applied1 = service.apply_wallpaper(w1.wallpaper_id)
            self.assertTrue(applied1.applied, applied1.message)
            self.assertEqual(backend.set_calls, [(w1.path, "DISPLAY-1")])

            # Refreshing while Gen-Wal output is active uses the original
            # background, never the Gen-Wal output.
            repeat = service.refresh_wallpaper(w1.wallpaper_id)
            repeat_entry = service.get_wallpaper(repeat.wallpaper_id)
            self.assertEqual(repeat_entry["background"]["path"], first)
            self.assertEqual(
                repeat_entry["original_background"]["source_path"], first
            )
            self.assertNotEqual(repeat.path, w1.path)
            self.assertEqual(backend.set_calls, [(w1.path, "DISPLAY-1")])

            # External change to the second background becomes the new original.
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            w2 = service.refresh_wallpaper(w1.wallpaper_id)
            entry2 = service.get_wallpaper(w2.wallpaper_id)
            self.assertEqual(entry2["background"]["path"], second)
            self.assertEqual(entry2["original_background"]["source_path"], second)
            applied2 = service.apply_wallpaper(w2.wallpaper_id)
            self.assertTrue(applied2.applied, applied2.message)
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), w2.path)

            # While w2 is active, refresh again still uses the original second
            # background, not w2's composed output.
            repeat2 = service.refresh_wallpaper(w2.wallpaper_id)
            repeat2_entry = service.get_wallpaper(repeat2.wallpaper_id)
            self.assertEqual(repeat2_entry["background"]["path"], second)
            self.assertNotEqual(repeat2_entry["background"]["path"], w2.path)

            # External change to the third background, refresh, apply, restore.
            backend.force_snapshot("DISPLAY-1", plain_snapshot(third))
            w3 = service.refresh_wallpaper(w2.wallpaper_id)
            entry3 = service.get_wallpaper(w3.wallpaper_id)
            self.assertEqual(entry3["background"]["path"], third)
            self.assertEqual(entry3["original_background"]["source_path"], third)
            self.assertNotEqual(w3.wallpaper_id, w2.wallpaper_id)
            self.assertNotEqual(w3.wallpaper_id, w1.wallpaper_id)
            applied3 = service.apply_wallpaper(w3.wallpaper_id)
            self.assertTrue(applied3.applied, applied3.message)
            restored = service.restore_original_background()
            self.assertTrue(restored.restored, restored.message)
            self.assertEqual(restored.restored_path, third)
            self.assertEqual(
                backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), third
            )

    def test_contrast_adjustment_is_minimal_preserves_foreground_and_is_recorded(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            dark = write_image(os.path.join(tmp, "dark.png"), color=(10, 18, 30))
            bright = write_image(os.path.join(tmp, "bright.png"), color=(245, 245, 245))
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(dark)})
            service = WallpaperService(backend=backend)
            created = service.create_wallpaper(
                transient_content={"title": "Readable", "items": ["Contrast check"]},
                background={"kind": "current_desktop"},
            )
            entry1 = service.get_wallpaper(created.wallpaper_id)
            composition1 = entry1["composition"]
            backend.force_snapshot("DISPLAY-1", plain_snapshot(bright))
            refreshed = service.refresh_wallpaper(created.wallpaper_id)
            entry2 = service.get_wallpaper(refreshed.wallpaper_id)
            composition2 = entry2["composition"]

            # Foreground text color is preserved; the new background gets only
            # the contrast treatment needed to meet the configured target.
            self.assertEqual(composition2["text_color"], composition1["text_color"])
            self.assertEqual(
                entry2["content_plan"]["render_context"]["palette"],
                entry1["content_plan"]["render_context"]["palette"],
            )
            self.assertTrue(entry2["refresh"]["layout_reused"])
            self.assertTrue(entry2["refresh"]["contrast_adjusted"])
            adjustment = entry2["refresh"]["contrast_adjustment"]
            self.assertTrue(adjustment["text_color_preserved"])
            self.assertGreater(adjustment["veil_opacity"], adjustment["reference_veil_opacity"])
            self.assertGreater(adjustment["veil_delta"], 0)
            self.assertEqual(
                composition2["contrast"]["veil_opacity"],
                adjustment["veil_opacity"],
            )
            self.assertGreaterEqual(
                composition2["contrast"]["ratio"],
                composition2["contrast"]["min_ratio"] - 0.001,
            )
            self.assertLessEqual(composition2["contrast"]["ratio"], 5.5)
            for key in ("items", "title_box", "font_sizes", "typography", "columns"):
                self.assertEqual(composition2[key], composition1[key], key)

    def test_missing_and_malformed_content_plans_raise_structured_errors(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            original = write_image(os.path.join(tmp, "original.png"))
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(original)})
            service = WallpaperService(backend=backend)
            catalog = WallpaperCatalog()

            missing = service.create_wallpaper(transient_content={"items": ["A"]})
            catalog.update(missing.wallpaper_id, content_plan=None)
            with self.assertRaises(ContentPlanError) as ctx:
                service.refresh_wallpaper(missing.wallpaper_id)
            self.assertEqual(ctx.exception.code, "content_plan_unavailable")
            with self.assertRaises(ContentPlanError) as ctx:
                service.get_content_plan(missing.wallpaper_id)
            self.assertEqual(ctx.exception.code, "content_plan_unavailable")

            legacy = service.create_wallpaper(transient_content={"items": ["B"]})
            legacy_entry = service.get_wallpaper(legacy.wallpaper_id)
            old_plan = legacy_entry["content_plan"]
            catalog.update(
                legacy.wallpaper_id,
                content_plan={
                    "document": old_plan["document"],
                    "composition": old_plan["composition"],
                    "resolution": old_plan["resolution"],
                },
            )
            with self.assertRaises(ContentPlanError) as ctx:
                service.refresh_wallpaper(legacy.wallpaper_id)
            self.assertEqual(ctx.exception.code, "content_plan_unavailable")

            bad_version = service.create_wallpaper(
                transient_content={"items": ["C"]}
            )
            plan = copy.deepcopy(
                service.get_wallpaper(bad_version.wallpaper_id)["content_plan"]
            )
            plan["version"] = 999
            catalog.update(bad_version.wallpaper_id, content_plan=plan)
            with self.assertRaises(ContentPlanError) as ctx:
                service.refresh_wallpaper(bad_version.wallpaper_id)
            self.assertEqual(ctx.exception.code, "invalid_content_plan")

            bad_document = service.create_wallpaper(
                transient_content={"items": ["D"]}
            )
            plan = copy.deepcopy(
                service.get_wallpaper(bad_document.wallpaper_id)["content_plan"]
            )
            plan["document"] = {"version": 1, "title": "x", "items": "not-a-list"}
            catalog.update(bad_document.wallpaper_id, content_plan=plan)
            with self.assertRaises(ContentPlanError) as ctx:
                service.refresh_wallpaper(bad_document.wallpaper_id)
            self.assertEqual(ctx.exception.code, "invalid_content_plan")

            bad_palette = service.create_wallpaper(
                transient_content={"items": ["E"]}
            )
            plan = copy.deepcopy(
                service.get_wallpaper(bad_palette.wallpaper_id)["content_plan"]
            )
            plan["render_context"]["palette"] = None
            catalog.update(bad_palette.wallpaper_id, content_plan=plan)
            with self.assertRaises(ContentPlanError) as ctx:
                service.refresh_wallpaper(bad_palette.wallpaper_id)
            self.assertEqual(ctx.exception.code, "invalid_content_plan")

            with self.assertRaises(CatalogError) as ctx:
                service.refresh_wallpaper("wp_0000000000000000")
            self.assertEqual(ctx.exception.code, "wallpaper_not_found")
            self.assertEqual(backend.set_calls, [])


class TestBackgroundOnlyAutomation(unittest.TestCase):
    def _setup(self, tmp, config, color=(20, 40, 70), initial=None):
        first = write_image(
            os.path.join(tmp, "first.png"), color=color
        )
        backend = FakeBackend(
            initial=initial or {"DISPLAY-1": plain_snapshot(first)}
        )
        clock = Clock()
        service = WallpaperService(backend=backend)
        automation = AutomationService(wallpaper_service=service, clock=clock)
        return first, backend, clock, service, automation

    def test_no_refresh_target_does_not_fall_back_to_configured_content(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, automation_config("background_only", sources=True))
            first, backend, clock, service, automation = self._setup(tmp, {})
            content = ContentService(config=read_json(values["CONFIG_PATH"]))
            content.add_item("Configured fallback must not be used", type="goal")
            self.assertEqual(automation.check()["action"], "baseline")
            second = write_image(
                os.path.join(tmp, "second.png"), color=(200, 120, 20)
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            with mock.patch(
                "src.services.wallpaper_service.render_wallpaper_asset",
                side_effect=AssertionError("must not compose configured content"),
            ), mock.patch.object(
                service,
                "compose_current_wallpaper",
                side_effect=AssertionError("must not compose configured content"),
            ):
                result = automation.check()
            self.assertEqual(result["action"], "no_refresh_target")
            self.assertEqual(result["error"], "no_refresh_target")
            self.assertEqual(result["detail"], "no_template")
            self.assertTrue(result["checked"])
            self.assertEqual(backend.set_calls, [])
            state = read_json(values["STATE_PATH"])
            self.assertEqual(state["automation"]["pending"], {})
            self.assertEqual(state["automation"]["last_error"]["code"], "no_refresh_target")
            # The error remains visible on repeated checks instead of silently
            # switching to configured composition.
            again = automation.check()
            self.assertEqual(again["action"], "no_refresh_target")

    def test_malformed_refresh_target_returns_no_refresh_target(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, automation_config("background_only", sources=False))
            first, backend, clock, service, automation = self._setup(tmp, {})
            self.assertEqual(automation.check()["action"], "baseline")
            created = service.create_wallpaper(
                transient_content={"items": ["Target content"]},
                background={"kind": "current_desktop"},
            )
            service.apply_wallpaper(created.wallpaper_id)
            plan = copy.deepcopy(
                service.get_wallpaper(created.wallpaper_id)["content_plan"]
            )
            plan["render_context"]["layout_snapshot"] = {}
            WallpaperCatalog().update(created.wallpaper_id, content_plan=plan)
            second = write_image(
                os.path.join(tmp, "second.png"), color=(25, 25, 25)
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            result = automation.check()
            self.assertEqual(result["action"], "no_refresh_target")
            self.assertEqual(result["error"], "no_refresh_target")
            self.assertEqual(result["detail"], "invalid_content_plan")
            self.assertEqual(result["template_wallpaper_id"], created.wallpaper_id)
            self.assertEqual(len(backend.set_calls), 1)
            self.assertEqual(read_json(values["STATE_PATH"])["automation"]["pending"], {})

    def test_background_only_schedules_and_applies_exact_content_snapshot(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, automation_config("background_only", sources=True))
            first, backend, clock, service, automation = self._setup(tmp, {})
            content = ContentService(config=read_json(values["CONFIG_PATH"]))
            content.add_item("Original saved goal", type="goal")
            self.assertEqual(automation.check()["action"], "baseline")
            created = service.create_wallpaper(
                content_mode="saved", background={"kind": "current_desktop"}
            )
            entry1 = service.get_wallpaper(created.wallpaper_id)
            service.apply_wallpaper(created.wallpaper_id)
            self.assertEqual(automation.check()["action"], "genwal_active")

            content.add_item("Later saved goal", type="goal")
            saved_after = Path(values["CONTENT_PATH"]).read_bytes()
            second = write_image(
                os.path.join(tmp, "second.png"), color=(230, 230, 230)
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            scheduled = automation.check()
            self.assertEqual(scheduled["action"], "scheduled", scheduled)
            self.assertEqual(scheduled["mode"], "background_only")
            pending = scheduled["pending"]
            self.assertEqual(pending["mode"], "background_only")
            self.assertEqual(pending["template_wallpaper_id"], created.wallpaper_id)
            self.assertEqual(backend.set_calls, [(created.path, "DISPLAY-1")])

            clock.advance(5)
            with mock.patch(
                "src.content.service.ContentService.collect",
                side_effect=AssertionError("refresh must not fetch content"),
            ):
                waiting = automation.check()
                self.assertEqual(waiting["action"], "waiting")
                clock.advance(5)
                applied = automation.check()
            self.assertEqual(applied["action"], "applied", applied)
            self.assertEqual(applied["mode"], "background_only")
            self.assertEqual(applied["refresh_of"], created.wallpaper_id)
            entry2 = service.get_wallpaper(applied["wallpaper_id"])
            self.assertEqual(entry2["refresh_of"], created.wallpaper_id)
            self.assertEqual(entry2["refresh_reason"], "automation_external_change")
            self.assertEqual(
                entry2["content_plan"]["document"],
                entry1["content_plan"]["document"],
            )
            texts = [
                item["text"]
                for item in entry2["content_plan"]["document"]["items"]
            ]
            self.assertIn("Original saved goal", texts)
            self.assertNotIn("Later saved goal", texts)
            self.assertEqual(entry2["background"]["path"], second)
            self.assertEqual(entry2["original_background"]["source_path"], second)
            self.assertEqual(Path(values["CONTENT_PATH"]).read_bytes(), saved_after)
            self.assertEqual(len(backend.set_calls), 2)
            restored = service.restore_original_background()
            self.assertTrue(restored.restored, restored.message)
            self.assertEqual(restored.restored_path, second)

    def test_configured_mode_still_uses_configured_content(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, automation_config("configured", sources=True))
            first, backend, clock, service, automation = self._setup(tmp, {})
            content = ContentService(config=read_json(values["CONFIG_PATH"]))
            content.add_item("First saved goal", type="goal")
            self.assertEqual(automation.check()["action"], "baseline")
            content.add_item("Second saved goal", type="goal")
            second = write_image(
                os.path.join(tmp, "second.png"), color=(40, 80, 120)
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            scheduled = automation.check()
            self.assertEqual(scheduled["action"], "scheduled", scheduled)
            self.assertEqual(scheduled["mode"], "configured")
            self.assertEqual(scheduled["pending"]["template_wallpaper_id"], "")
            clock.advance(10)
            applied = automation.check()
            self.assertEqual(applied["action"], "applied", applied)
            self.assertEqual(applied["mode"], "configured")
            self.assertNotIn("refresh_of", applied)
            entry = service.get_wallpaper(applied["wallpaper_id"])
            self.assertEqual(entry.get("refresh_of", ""), "")
            self.assertIn("Second saved goal", entry["quote"])
            self.assertEqual(entry["background"]["path"], second)

    def test_stale_background_only_job_is_cancelled_when_external_changes(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, automation_config("background_only", sources=False))
            first, backend, clock, service, automation = self._setup(tmp, {})
            self.assertEqual(automation.check()["action"], "baseline")
            created = service.create_wallpaper(
                transient_content={"items": ["Stable"]},
                background={"kind": "current_desktop"},
            )
            service.apply_wallpaper(created.wallpaper_id)
            backend.force_snapshot(
                "DISPLAY-1",
                plain_snapshot(
                    write_image(os.path.join(tmp, "second.png"), color=(1, 2, 3))
                ),
            )
            job_a = automation.check()["pending"]
            self.assertEqual(job_a["template_wallpaper_id"], created.wallpaper_id)
            clock.advance(5)
            third = write_image(
                os.path.join(tmp, "third.png"), color=(200, 50, 20)
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(third))
            replaced = automation.check()
            self.assertEqual(replaced["action"], "scheduled", replaced)
            job_b = replaced["pending"]
            self.assertNotEqual(job_a["id"], job_b["id"])
            self.assertEqual(replaced["cancelled"]["id"], job_a["id"])
            self.assertEqual(replaced["cancelled"]["cancel_reason"], "source_changed")
            self.assertEqual(job_b["template_wallpaper_id"], created.wallpaper_id)
            clock.advance(5)
            self.assertEqual(automation.check()["action"], "waiting")
            clock.advance(5)
            applied = automation.check()
            self.assertEqual(applied["action"], "applied", applied)
            entry = service.get_wallpaper(applied["wallpaper_id"])
            self.assertEqual(entry["background"]["path"], third)
            self.assertEqual(entry["original_background"]["source_path"], third)

    def test_template_plan_change_cancels_pending_refresh_job(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, automation_config("background_only", sources=False))
            first, backend, clock, service, automation = self._setup(tmp, {})
            self.assertEqual(automation.check()["action"], "baseline")
            created = service.create_wallpaper(
                transient_content={"items": ["Stable"]},
                background={"kind": "current_desktop"},
            )
            service.apply_wallpaper(created.wallpaper_id)
            second = write_image(
                os.path.join(tmp, "second.png"), color=(80, 50, 20)
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            scheduled = automation.check()
            self.assertEqual(scheduled["action"], "scheduled")
            self.assertTrue(scheduled["pending"]["template_plan_fingerprint"])
            plan = copy.deepcopy(
                service.get_wallpaper(created.wallpaper_id)["content_plan"]
            )
            plan["document"]["title"] = "Changed after scheduling"
            WallpaperCatalog().update(created.wallpaper_id, content_plan=plan)
            clock.advance(10)
            result = automation.check()
            self.assertEqual(result["action"], "no_refresh_target")
            self.assertEqual(result["error"], "no_refresh_target")
            self.assertEqual(result["detail"], "template_plan_changed")
            self.assertEqual(len(backend.set_calls), 1)
            state = read_json(values["STATE_PATH"])
            self.assertEqual(state["automation"]["pending"], {})
            self.assertEqual(
                state["automation"]["cancelled"]["fake:DISPLAY-1"]["cancel_reason"],
                "no_refresh_target:template_plan_changed",
            )

    def test_source_change_during_refresh_discards_candidate(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, automation_config("background_only", sources=False))
            first, backend, clock, service, automation = self._setup(tmp, {})
            self.assertEqual(automation.check()["action"], "baseline")
            created = service.create_wallpaper(
                transient_content={"items": ["Stable"]},
                background={"kind": "current_desktop"},
            )
            service.apply_wallpaper(created.wallpaper_id)
            second = write_image(os.path.join(tmp, "second.png"), color=(5, 50, 90))
            third = write_image(os.path.join(tmp, "third.png"), color=(220, 200, 10))
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            scheduled = automation.check()
            self.assertEqual(scheduled["action"], "scheduled")
            clock.advance(10)
            original_refresh = service.refresh_wallpaper
            captured = {}

            def refresh_then_change(wallpaper_id, **kwargs):
                result = original_refresh(wallpaper_id, **kwargs)
                captured["candidate_id"] = result.wallpaper_id
                backend.force_snapshot("DISPLAY-1", plain_snapshot(third))
                return result

            with mock.patch.object(
                service, "refresh_wallpaper", side_effect=refresh_then_change
            ):
                result = automation.check()
            self.assertEqual(result["action"], "stale_cancelled")
            self.assertEqual(result["error"], "source_changed")
            self.assertEqual(len(backend.set_calls), 1)
            self.assertEqual(
                backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), third
            )
            self.assertIsNone(WallpaperCatalog().get(captured["candidate_id"]))
            next_check = automation.check()
            self.assertEqual(next_check["action"], "scheduled")
            self.assertEqual(next_check["pending"]["source_path"], third)
            self.assertEqual(
                next_check["pending"]["template_wallpaper_id"],
                created.wallpaper_id,
            )

    def test_ready_candidate_crash_recovery_does_not_refresh_again(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, automation_config("background_only", sources=False))
            first, backend, clock, service, automation = self._setup(tmp, {})
            self.assertEqual(automation.check()["action"], "baseline")
            created = service.create_wallpaper(
                transient_content={"items": ["Stable"]},
                background={"kind": "current_desktop"},
            )
            service.apply_wallpaper(created.wallpaper_id)
            second = write_image(
                os.path.join(tmp, "second.png"), color=(10, 100, 60)
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            scheduled = automation.check()
            job = scheduled["pending"]
            candidate = service.refresh_wallpaper(created.wallpaper_id)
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
                service,
                "refresh_wallpaper",
                side_effect=AssertionError("must reuse ready candidate"),
            ), mock.patch.object(
                service,
                "compose_current_wallpaper",
                side_effect=AssertionError("must reuse ready candidate"),
            ):
                result = automation.check()
            self.assertEqual(result["action"], "applied", result)
            self.assertEqual(result["wallpaper_id"], candidate.wallpaper_id)
            self.assertEqual(result["job_id"], job["id"])
            self.assertEqual(result["refresh_of"], created.wallpaper_id)
            self.assertEqual(len(backend.set_calls), 2)

    def test_abandoned_composing_claim_recovers_for_background_only(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, automation_config("background_only", sources=False))
            first, backend, clock, service, automation = self._setup(tmp, {})
            self.assertEqual(automation.check()["action"], "baseline")
            created = service.create_wallpaper(
                transient_content={"items": ["Stable"]},
                background={"kind": "current_desktop"},
            )
            service.apply_wallpaper(created.wallpaper_id)
            second = write_image(
                os.path.join(tmp, "second.png"), color=(90, 40, 40)
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            job = automation.check()["pending"]
            store = StateStore()
            with store.locked():
                state = store.load()
                pending = state["automation"]["pending"]["fake:DISPLAY-1"]
                pending["status"] = "composing"
                pending["claimed_at"] = "2000-01-01T00:00:00"
                pending["claimed_at_ts"] = clock.now.timestamp() - 10000
                store.save(state)
            clock.advance(10)
            result = automation.check()
            self.assertEqual(result["action"], "applied", result)
            self.assertEqual(result["job_id"], job["id"])
            self.assertEqual(result["mode"], "background_only")
            entry = service.get_wallpaper(result["wallpaper_id"])
            self.assertEqual(entry["refresh_of"], created.wallpaper_id)
            self.assertEqual(len(backend.set_calls), 2)


class TestRefreshCatalogRetention(unittest.TestCase):
    def test_cleanup_protects_pending_refresh_template(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            template = service.create_wallpaper(
                transient_content={"items": ["Pending template"]}
            )
            unused = service.create_wallpaper(
                transient_content={"items": ["Unused"]}
            )
            store = StateStore()
            with store.locked():
                state = store.load()
                state["automation"] = {
                    "pending": {
                        "fake:DISPLAY-1": {
                            "id": "job_pending",
                            "template_wallpaper_id": template.wallpaper_id,
                        }
                    }
                }
                store.save(state)
            removed = service.cleanup_wallpapers()
            self.assertEqual(removed, [unused.wallpaper_id])
            self.assertIsNotNone(
                WallpaperCatalog().get(template.wallpaper_id)
            )
            self.assertIsNone(WallpaperCatalog().get(unused.wallpaper_id))

    def test_cleanup_protects_applied_refresh_lineage(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            original = write_image(os.path.join(tmp, "original.png"))
            replacement = write_image(
                os.path.join(tmp, "replacement.png"), color=(40, 60, 80)
            )
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(original)})
            service = WallpaperService(backend=backend)
            parent = service.create_wallpaper(
                transient_content={"items": ["Parent"]},
                background={"kind": "current_desktop"},
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(replacement))
            child = service.refresh_wallpaper(parent.wallpaper_id)
            service.apply_wallpaper(child.wallpaper_id)
            unused = service.create_wallpaper(
                transient_content={"items": ["Unused"]}
            )
            removed = service.cleanup_wallpapers()
            self.assertEqual(removed, [unused.wallpaper_id])
            catalog = WallpaperCatalog()
            self.assertIsNotNone(catalog.get(parent.wallpaper_id))
            self.assertIsNotNone(catalog.get(child.wallpaper_id))
            self.assertIsNone(catalog.get(unused.wallpaper_id))


if __name__ == "__main__":
    unittest.main()
