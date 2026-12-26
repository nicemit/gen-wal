import asyncio
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from src.backgrounds import BackgroundError
from src.content.models import ContentError
from src.content.service import ContentService
from src.services.wallpaper_service import WallpaperService
from tests.fakes import FakeBackend, plain_snapshot
from tests.helpers import isolated_xdg, write_config

try:  # optional dependency
    import mcp.server.mcpserver  # noqa: F401

    MCP_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised on base installs
    MCP_AVAILABLE = False

BASE_CONFIG = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 42,
    "resolution": {"width": 320, "height": 180},
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "color_mode": "balanced",
    "content": {"sources": [{"provider": "local_json", "enabled": True}]},
}

TEMPLATE_PREFERENCES = {
    "preset": "editorial",
    "show_title": True,
    "typography": {"scale": 1.1, "alignment": "right"},
    "position": {"horizontal": "right", "vertical": "top"},
    "spacing": {"margin_x": "6%"},
    "safe_area": {"dock": 24},
}


def write_image(path, color=(30, 70, 110), size=(320, 180)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")
    return str(path)


def pixels(path):
    with Image.open(path) as image:
        return image.convert("RGB").tobytes()


def seed_saved_content(values):
    content = ContentService(config=json.loads(Path(values["CONFIG_PATH"]).read_text()))
    for item in list(content.local_document().items):
        content.remove_item(item.id)
    content.add_item("Call home", type="reminder", id="call")
    content.add_item("Ship the release", type="goal", id="ship")
    return content


def no_regeneration(category, name, cfg):
    raise AssertionError(f"template composition must not use the {category} provider")


def item_texts(entry):
    return [item["text"] for item in entry["content_plan"]["document"]["items"]]


class TestComposeFromTemplate(unittest.TestCase):
    def test_full_workflow_preserves_procedural_background_and_supports_rollback(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            content = seed_saved_content(values)
            backend = FakeBackend()
            service = WallpaperService(backend=backend)

            template = service.create_wallpaper(
                preferences=TEMPLATE_PREFERENCES, background={"kind": "generated"}
            )
            self.assertTrue(service.apply_wallpaper(template.wallpaper_id).applied)
            source = service.get_wallpaper(template.wallpaper_id)
            self.assertEqual(source["background_snapshot"]["kind"], "image")
            source_background = os.path.join(
                os.path.dirname(source["image_path"]), "background.png"
            )
            source_metadata = Path(source["metadata_path"]).read_bytes()
            source_image = Path(source["image_path"]).read_bytes()

            content.update_item("call", text="Call mum on Sunday")
            with mock.patch("src.providers.get_provider", side_effect=no_regeneration):
                composed = service.compose_current_wallpaper(
                    source_wallpaper_id=template.wallpaper_id
                )

            self.assertTrue(composed.composed)
            self.assertFalse(composed.applied)
            self.assertNotEqual(composed.wallpaper_id, template.wallpaper_id)
            self.assertEqual(composed.source_wallpaper_id, template.wallpaper_id)
            self.assertEqual(len(backend.set_calls), 1)

            revision = service.get_wallpaper(composed.wallpaper_id)
            self.assertEqual(revision["revision_of"], template.wallpaper_id)
            self.assertTrue(revision["revision"]["content_changed"])
            self.assertTrue(revision["revision"]["background_preserved"])
            self.assertEqual(revision["revision"]["content_source"], "saved")
            self.assertNotIn("refresh_of", revision)

            plan, source_plan = revision["content_plan"], source["content_plan"]
            self.assertIn("Call mum on Sunday", item_texts(revision))
            self.assertNotIn("Call home", item_texts(revision))
            self.assertEqual(revision["seed"], source["seed"])
            for key in ("seed", "seed_config", "palette", "theme", "palette_provider",
                        "image_provider", "color_mode"):
                self.assertEqual(plan["render_context"][key], source_plan["render_context"][key], key)
            for key in ("composition", "resolution", "preset"):
                self.assertEqual(plan[key], source_plan[key], key)
            self.assertEqual(revision["composition"]["preset"], "editorial")
            self.assertEqual(
                revision["composition"]["typography"], source["composition"]["typography"]
            )
            self.assertEqual(
                revision["composition"]["safe_area"], source["composition"]["safe_area"]
            )
            self.assertEqual(
                revision["composition"]["text_color"], source["composition"]["text_color"]
            )
            self.assertEqual(revision["background"], source["background"])
            revision_background = os.path.join(
                os.path.dirname(revision["image_path"]), "background.png"
            )
            self.assertEqual(pixels(revision_background), pixels(source_background))
            self.assertEqual(
                revision["background_snapshot"]["sha256"],
                source["background_snapshot"]["sha256"],
            )
            self.assertNotEqual(pixels(revision["image_path"]), pixels(source["image_path"]))

            self.assertEqual(Path(source["metadata_path"]).read_bytes(), source_metadata)
            self.assertEqual(Path(source["image_path"]).read_bytes(), source_image)

            applied = service.apply_wallpaper(composed.wallpaper_id)
            self.assertTrue(applied.applied, applied.message)
            self.assertEqual(
                service.get_current_background()["tracked_wallpaper_id"],
                composed.wallpaper_id,
            )
            rollback = service.apply_wallpaper(template.wallpaper_id)
            self.assertTrue(rollback.applied, rollback.message)
            self.assertEqual(backend.set_calls[-1][0], source["image_path"])
            self.assertEqual(
                service.get_current_background()["tracked_wallpaper_id"],
                template.wallpaper_id,
            )

    def test_file_background_template_ignores_the_current_desktop(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            seed_saved_content(values)
            original = write_image(os.path.join(tmp, "original.png"), color=(12, 24, 40))
            replacement = write_image(os.path.join(tmp, "replacement.png"), color=(200, 40, 40))
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(original)})
            service = WallpaperService(backend=backend)
            template = service.compose_current_wallpaper(preferences=TEMPLATE_PREFERENCES)
            source = service.get_wallpaper(template.wallpaper_id)
            self.assertEqual(source["background_snapshot"]["kind"], "file")
            self.assertFalse(
                os.path.exists(os.path.join(os.path.dirname(source["image_path"]), "background.png"))
            )

            backend.force_snapshot("DISPLAY-1", plain_snapshot(replacement))
            composed = service.compose_current_wallpaper(
                source_wallpaper_id=template.wallpaper_id
            )
            revision = service.get_wallpaper(composed.wallpaper_id)
            self.assertEqual(revision["background"]["path"], original)
            self.assertEqual(revision["original_background"], source["original_background"])
            self.assertEqual(revision["display"], source["display"])
            self.assertFalse(revision["revision"]["content_changed"])
            self.assertTrue(revision["revision"]["layout_reused"])
            for key in ("items", "font_sizes", "columns", "content_rect", "title_box"):
                self.assertEqual(revision["composition"][key], source["composition"][key], key)
            self.assertEqual(backend.set_calls, [])

    def test_transient_override_never_modifies_saved_content(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            seed_saved_content(values)
            service = WallpaperService(backend=FakeBackend())
            template = service.create_wallpaper(background={"kind": "generated"})
            content_bytes = Path(values["CONTENT_PATH"]).read_bytes()

            composed = service.compose_current_wallpaper(
                source_wallpaper_id=template.wallpaper_id,
                transient_content={"title": "Today", "items": ["Only for this wallpaper"]},
            )
            revision = service.get_wallpaper(composed.wallpaper_id)
            self.assertEqual(item_texts(revision), ["Only for this wallpaper"])
            self.assertEqual(revision["revision"]["content_source"], "transient")
            self.assertEqual(revision["content_mode"], "transient")
            self.assertEqual(Path(values["CONTENT_PATH"]).read_bytes(), content_bytes)
            self.assertEqual(
                item_texts(service.get_wallpaper(template.wallpaper_id)),
                ["Call home", "Ship the release"],
            )

    def test_unreproducible_or_changed_backgrounds_are_rejected(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            seed_saved_content(values)
            service = WallpaperService(backend=FakeBackend())
            catalog = service._catalog()

            generated = service.create_wallpaper(background={"kind": "generated"})
            os.unlink(catalog.background_path_for(generated.wallpaper_id))
            with self.assertRaises(BackgroundError) as ctx:
                service.compose_current_wallpaper(source_wallpaper_id=generated.wallpaper_id)
            self.assertEqual(ctx.exception.code, "source_background_changed")

            legacy = service.create_wallpaper(background={"kind": "generated"})
            os.unlink(catalog.background_path_for(legacy.wallpaper_id))
            metadata_path = catalog.metadata_path_for(legacy.wallpaper_id)
            metadata = json.loads(Path(metadata_path).read_text())
            metadata.pop("background_snapshot")
            Path(metadata_path).write_text(json.dumps(metadata))
            with self.assertRaises(BackgroundError) as ctx:
                service.compose_current_wallpaper(source_wallpaper_id=legacy.wallpaper_id)
            self.assertEqual(ctx.exception.code, "source_background_unavailable")

            user_file = write_image(os.path.join(tmp, "user.png"))
            from_file = service.create_wallpaper(
                background={"kind": "user_file", "path": user_file}
            )
            write_image(user_file, color=(1, 2, 3))
            with self.assertRaises(BackgroundError) as ctx:
                service.compose_current_wallpaper(source_wallpaper_id=from_file.wallpaper_id)
            self.assertEqual(ctx.exception.code, "source_background_changed")

            count = len(catalog.list_entries())
            with self.assertRaises(ContentError):
                service.compose_current_wallpaper(
                    source_wallpaper_id=generated.wallpaper_id, preset="minimal"
                )
            self.assertEqual(len(catalog.list_entries()), count)

    def test_cleanup_keeps_the_source_of_an_applied_revision(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            seed_saved_content(values)
            service = WallpaperService(backend=FakeBackend())
            template = service.create_wallpaper(background={"kind": "generated"})
            revision = service.compose_current_wallpaper(
                source_wallpaper_id=template.wallpaper_id,
                transient_content={"items": ["Revised"]},
            )
            self.assertTrue(service.apply_wallpaper(revision.wallpaper_id).applied)
            service.cleanup_wallpapers(keep_latest=0)
            self.assertTrue(os.path.isfile(template.path))
            self.assertTrue(os.path.isfile(revision.path))


def run_cli(*argv):
    from src import cli

    stdout, stderr = io.StringIO(), io.StringIO()
    code = 0
    with mock.patch("sys.argv", ["genwal", *argv]), contextlib.redirect_stdout(
        stdout
    ), contextlib.redirect_stderr(stderr):
        try:
            cli.main()
        except SystemExit as exc:
            code = exc.code or 0
    return code, stdout.getvalue(), stderr.getvalue()


class TestComposeFromTemplateCli(unittest.TestCase):
    def test_compose_from_reuses_the_service(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            content = seed_saved_content(values)
            service = WallpaperService(backend=FakeBackend())
            template = service.create_wallpaper(background={"kind": "generated"})
            content.update_item("ship", text="Ship it today")

            code, out, err = run_cli("compose", "--from", template.wallpaper_id, "--json")
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["source_wallpaper_id"], template.wallpaper_id)
            self.assertFalse(payload["applied"])
            self.assertIn(
                "Ship it today", item_texts(service.get_wallpaper(payload["wallpaper_id"]))
            )

            code, out, _ = run_cli("compose", "--from", "wp_0000000000000000", "--json")
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out)["error"], "wallpaper_not_found")


@unittest.skipUnless(MCP_AVAILABLE, "optional mcp>=2,<3 dependency is not installed")
class TestComposeFromTemplateMcp(unittest.TestCase):
    def call(self, server, name, arguments=None):
        result = asyncio.run(server.call_tool(name, arguments or {}))
        if result.structured_content is not None:
            return result.structured_content
        return json.loads(next(c.text for c in result.content if c.type == "text"))

    def test_agent_workflow_uses_existing_tools_only(self):
        from src.mcp_server.server import create_server

        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            seed_saved_content(values)
            server = create_server(wallpaper_service=WallpaperService(backend=FakeBackend()))
            tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
            self.assertEqual(len(tools), 20)
            self.assertIn(
                "source_wallpaper_id",
                tools["compose_current_wallpaper"].input_schema["properties"],
            )

            created = self.call(server, "create_wallpaper", {"background": {"kind": "generated"}})
            template_id = created["wallpaper_id"]
            self.assertTrue(self.call(server, "set_wallpaper", {"wallpaper_id": template_id})["ok"])
            current = self.call(server, "get_wallpaper")
            self.assertEqual(current["wallpaper_id"], template_id)

            updated = self.call(
                server, "update_content", {"item_id": "call", "text": "Call mum"}
            )
            self.assertTrue(updated["ok"], updated)
            composed = self.call(
                server,
                "compose_current_wallpaper",
                {"source_wallpaper_id": current["wallpaper_id"]},
            )
            self.assertTrue(composed["ok"], composed)
            self.assertFalse(composed["applied"])
            self.assertEqual(composed["revision_of"], template_id)
            self.assertTrue(composed["revision"]["background_preserved"])
            new_id = composed["wallpaper_id"]
            self.assertIn("Call mum", item_texts(composed["metadata"]))

            preview = self.call(server, "preview_wallpaper", {"wallpaper_id": new_id})
            self.assertEqual(preview["wallpaper_id"], new_id)
            self.assertTrue(self.call(server, "set_wallpaper", {"wallpaper_id": new_id})["ok"])
            self.assertEqual(self.call(server, "get_wallpaper")["wallpaper_id"], new_id)
            self.assertTrue(self.call(server, "set_wallpaper", {"wallpaper_id": template_id})["ok"])
            self.assertEqual(self.call(server, "get_wallpaper")["wallpaper_id"], template_id)

            content_bytes = Path(values["CONTENT_PATH"]).read_bytes()
            override = self.call(
                server,
                "compose_current_wallpaper",
                {"source_wallpaper_id": template_id, "items": ["Just this once"]},
            )
            self.assertTrue(override["ok"], override)
            self.assertEqual(item_texts(override["metadata"]), ["Just this once"])
            self.assertEqual(Path(values["CONTENT_PATH"]).read_bytes(), content_bytes)

            conflict = self.call(
                server,
                "compose_current_wallpaper",
                {"source_wallpaper_id": template_id, "preset": "minimal"},
            )
            self.assertFalse(conflict["ok"])
            bad = self.call(
                server, "compose_current_wallpaper", {"source_wallpaper_id": "../x"}
            )
            self.assertEqual(bad["error"], "invalid_wallpaper_id")


if __name__ == "__main__":
    unittest.main()
