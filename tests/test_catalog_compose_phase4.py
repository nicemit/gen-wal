import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from src.backgrounds import BackgroundError
from src.content.models import ContentError
from src.desktop.models import DisplayInfo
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


def write_image(path, color=(30, 70, 110), size=(320, 180)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")
    return str(path)


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


class TestWallpaperCatalogPhase4(unittest.TestCase):
    def test_transient_creation_catalogs_unique_ids_without_touching_content_or_desktop(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            saved_before = Path(values["CONTENT_PATH"]).exists()

            first = service.create_wallpaper(
                transient_content={
                    "title": "Sprint",
                    "items": [
                        {"text": "Ship catalog", "type": "goal"},
                        "Review tests",
                    ],
                    "types": ["goal", "intention"],
                },
                preset="editorial",
            )
            second = service.create_wallpaper(
                transient_content={"items": ["Another ephemeral goal"]},
            )
            self.assertTrue(first.wallpaper_id.startswith("wp_"))
            self.assertNotEqual(first.wallpaper_id, second.wallpaper_id)
            self.assertTrue(os.path.isfile(first.path))
            self.assertEqual(os.path.dirname(first.path), os.path.join(values["STATE_DIR"], "wallpapers", first.wallpaper_id))
            self.assertEqual(first.preset, "editorial")
            self.assertEqual(first.content_mode, "transient")
            self.assertEqual(first.content_summary["item_count"], 2)
            self.assertEqual(first.generation_status, "completed")
            self.assertEqual(first.application_status, "not_applied")
            self.assertFalse(saved_before)
            self.assertFalse(Path(values["CONTENT_PATH"]).exists())
            self.assertEqual(backend.set_calls, [])
            self.assertFalse(Path(values["STATE_PATH"]).exists())

            entry = service.get_wallpaper(first.wallpaper_id)
            self.assertEqual(entry["id"], first.wallpaper_id)
            self.assertEqual(entry["content_plan"]["document"]["title"], "Sprint")

    def test_saved_content_workflow_uses_content_service(self):
        with isolated_xdg() as (_, values):
            write_config(
                values,
                {
                    **BASE_CONFIG,
                    "content": {
                        "sources": [
                            {"provider": "local_json", "enabled": True, "limit": 5}
                        ]
                    },
                },
            )
            from src.content.local_json import LocalJsonContentStore

            store = LocalJsonContentStore()
            store.add_item("Saved goal", type="goal")
            service = WallpaperService(backend=FakeBackend())
            result = service.create_wallpaper(preset="minimal")
            self.assertEqual(result.content_mode, "saved")
            self.assertGreaterEqual(result.content_summary["item_count"], 1)
            self.assertIn("Saved goal", result.quote)
            self.assertEqual(len(store.load().items), 4)

    def test_preview_existing_and_apply_by_id_never_regenerates(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            generated = service.create_wallpaper(
                transient_content={"items": ["Do not regenerate"]}
            )
            before = Path(generated.path).read_bytes()
            with mock.patch(
                "src.services.wallpaper_service.render_wallpaper_asset",
                side_effect=AssertionError("must not regenerate"),
            ):
                preview = service.preview_wallpaper(wallpaper_id=generated.wallpaper_id)
                self.assertEqual(preview.wallpaper_id, generated.wallpaper_id)
                self.assertTrue(preview.preview)
                applied = service.apply_wallpaper(generated.wallpaper_id)
            self.assertTrue(applied.applied, applied.message)
            self.assertEqual(applied.wallpaper_id, generated.wallpaper_id)
            self.assertEqual(Path(generated.path).read_bytes(), before)
            self.assertEqual(backend.set_calls, [(generated.path, "DISPLAY-1")])
            self.assertTrue(service.get_status().applied_by_genwal)
            entry = service.get_wallpaper(generated.wallpaper_id)
            self.assertEqual(entry["application_status"], "applied")

    def test_catalog_validation_and_conservative_cleanup(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            applied = service.create_wallpaper(transient_content={"items": ["Keep applied"]})
            old = service.create_wallpaper(transient_content={"items": ["Remove me"]})
            latest = service.create_wallpaper(transient_content={"items": ["Keep latest"]})
            service.apply_wallpaper(applied.wallpaper_id)

            with self.assertRaises(CatalogError) as ctx:
                service.get_wallpaper("../escape")
            self.assertEqual(ctx.exception.code, "invalid_wallpaper_id")
            with self.assertRaises(CatalogError) as ctx:
                service.get_wallpaper("wp_0000000000000000")
            self.assertEqual(ctx.exception.code, "wallpaper_not_found")

            removed = service.cleanup_wallpapers(keep_latest=1)
            self.assertEqual(removed, [old.wallpaper_id])
            self.assertTrue(os.path.isfile(applied.path))
            self.assertTrue(os.path.isfile(latest.path))
            self.assertFalse(os.path.exists(old.path))

    def test_preferences_get_set_validate_and_never_expose_secrets(self):
        with isolated_xdg() as (_, values):
            write_config(
                values,
                {
                    **BASE_CONFIG,
                    "ai": {"backend": "openrouter", "api_key": "sk-secret"},
                },
            )
            service = WallpaperService(backend=FakeBackend())
            initial = service.get_wallpaper_preferences()
            self.assertNotIn("sk-secret", json.dumps(initial))
            self.assertIn("minimal", initial["presets"])
            updated = service.set_wallpaper_preferences(
                {
                    "preset": "editorial",
                    "typography": {"scale": 1.1},
                    "contrast": {"min_ratio": 5.0},
                    "resolution": {"width": 300, "height": 200},
                    "background": {"kind": "image_provider", "image_provider": "mesh"},
                }
            )
            self.assertEqual(updated["composition"]["preset"], "editorial")
            self.assertEqual(updated["resolution"], {"width": 300, "height": 200})
            self.assertEqual(updated["background"]["image_provider"], "mesh")
            saved = read_json(values["CONFIG_PATH"])
            self.assertEqual(saved["ai"]["api_key"], "sk-secret")
            with self.assertRaises(ContentError):
                service.set_wallpaper_preferences({"api_key": "nope"})
            with self.assertRaises(ContentError):
                service.set_wallpaper_preferences({"preset": "unknown"})
            with self.assertRaises(ContentError):
                service.set_wallpaper_preferences({"resolution": {"width": 0, "height": 10}})


class TestComposeCurrentWallpaperPhase4(unittest.TestCase):
    def test_compose_over_current_repeated_composition_and_restore(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            original_path = write_image(os.path.join(tmp, "original.png"))
            original_bytes = Path(original_path).read_bytes()
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(original_path)})
            service = WallpaperService(backend=backend)

            current = service.get_current_background()
            self.assertTrue(current["supported"])
            self.assertFalse(current["genwal_owned"])
            self.assertEqual(current["source"]["path"], original_path)
            self.assertEqual(current["source"]["kind"], "current_desktop")

            composed = service.compose_current_wallpaper(
                transient_content={"title": "Overlay", "items": ["First compose"]},
                preset="photography",
            )
            self.assertTrue(composed.composed)
            self.assertFalse(composed.applied)
            self.assertTrue(os.path.isfile(composed.path))
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(Path(original_path).read_bytes(), original_bytes)
            self.assertEqual(composed.original_background["snapshot"]["image"], original_path)
            self.assertEqual(service.get_wallpaper(composed.wallpaper_id)["background"]["path"], original_path)
            self.assertEqual(
                PIL_size(composed.path),
                (320, 180),
            )

            applied = service.apply_wallpaper(composed.wallpaper_id)
            self.assertTrue(applied.applied, applied.message)
            status = service.get_status()
            self.assertTrue(status.applied_by_genwal)
            self.assertEqual(status.previous_path, original_path)

            # Composing again while Gen-Wal output is active must use the
            # original background, never the already-composed output.
            second = service.compose_current_wallpaper(
                transient_content={"items": ["Second compose"]}
            )
            self.assertEqual(second.background["path"], original_path)
            self.assertNotEqual(second.background["path"], composed.path)
            self.assertNotEqual(second.path, composed.path)
            self.assertEqual(Path(original_path).read_bytes(), original_bytes)
            applied_second = service.apply_wallpaper(second.wallpaper_id)
            self.assertTrue(applied_second.applied)
            self.assertTrue(applied_second.preserved_previous)
            self.assertEqual(applied_second.original_background["source_path"], original_path)

            restored = service.restore_original_background()
            self.assertTrue(restored.restored, restored.message)
            self.assertEqual(restored.restored_path, original_path)
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), original_path)
            self.assertEqual(len(backend.restore_calls), 1)
            self.assertEqual(Path(original_path).read_bytes(), original_bytes)

    def test_unsupported_dynamic_plugin_is_reported_without_modification(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            snapshot = {
                "plugin": "org.kde.potd",
                "parameters": {"Provider": "bing"},
            }
            backend = FakeBackend(initial={"DISPLAY-1": snapshot})
            # Simulate KDE's structured resolver without touching the plugin.
            from src.backgrounds.models import BackgroundSource

            backend.resolve_background = lambda snap, display=None: BackgroundSource(
                kind="current_desktop",
                provider="kde",
                display_id=getattr(display, "id", ""),
                plugin="org.kde.potd",
                parameters=dict(snap.get("parameters") or {}),
                snapshot=snap,
                fingerprint="dynamic-fp",
                supported=False,
                error="unsupported_wallpaper_plugin",
                message="KDE Plasma wallpaper plugin 'org.kde.potd' is dynamic.",
            )
            service = WallpaperService(backend=backend)
            current = service.get_current_background()
            self.assertFalse(current["supported"])
            self.assertEqual(current["error"], "unsupported_wallpaper_plugin")
            with self.assertRaises(BackgroundError) as ctx:
                service.compose_current_wallpaper(
                    transient_content={"items": ["No overlay"]}
                )
            self.assertEqual(ctx.exception.code, "unsupported_wallpaper_plugin")
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(backend.snapshots["DISPLAY-1"], snapshot)

    def test_user_file_background_creation_is_read_only_and_honors_resolution(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            source_path = write_image(os.path.join(tmp, "user.png"), size=(400, 225))
            before = Path(source_path).read_bytes()
            service = WallpaperService(backend=FakeBackend())
            result = service.create_wallpaper(
                transient_content={"items": ["On a photo"]},
                background={"kind": "user_file", "path": source_path},
            )
            self.assertEqual(result.background["kind"], "user_file")
            self.assertEqual(result.background["path"], source_path)
            self.assertEqual((result.width, result.height), (400, 225))
            self.assertEqual(Path(source_path).read_bytes(), before)
            with self.assertRaises(BackgroundError) as ctx:
                service.create_wallpaper(
                    transient_content={"items": ["Missing"]},
                    background={"kind": "user_file", "path": os.path.join(tmp, "missing.png")},
                )
            self.assertEqual(ctx.exception.code, "missing_file")


def PIL_size(path):
    with Image.open(path) as image:
        return image.size


if __name__ == "__main__":
    unittest.main()
