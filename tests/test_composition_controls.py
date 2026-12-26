"""Composition controls: validation, persistence, CLI, MCP, refresh and no-key defaults."""
import asyncio
import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import src.config as config
from src.composition import CompositionPreferences, render_document
from src.composition.preferences import (
    composition_reference,
    merge_composition_updates,
    reset_composition_paths,
)
from src.content.models import ContentDocument, ContentError, ContentItem
from src.services.wallpaper_catalog import WallpaperCatalog
from src.services.wallpaper_service import WallpaperService
from tests.fakes import FakeBackend, plain_snapshot
from tests.helpers import isolated_xdg, write_config

try:  # optional dependency
    import mcp.server.mcpserver  # noqa: F401

    from src.mcp_server.server import create_server

    MCP_AVAILABLE = True
except ImportError:  # pragma: no cover - base installs
    MCP_AVAILABLE = False

BASE_CONFIG = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 42,
    "resolution": {"width": 480, "height": 270},
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "color_mode": "balanced",
}


def write_image(path, color=(30, 70, 110), size=(480, 270)):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")
    return str(path)


def read_config(values):
    return json.loads(Path(values["CONFIG_PATH"]).read_text())


def document(count=5):
    return ContentDocument(
        title="This week",
        items=[ContentItem(f"i{n}", "goal", f"Goal number {n} for the week") for n in range(count)],
    )


def render(prefs, size=(1920, 1080), count=5):
    return render_document(
        Image.new("RGB", (64, 36), (30, 40, 60)),
        document(count),
        {"text_color": "#f5f5f0", "accent": "#88aaff"},
        prefs,
        resolution=size,
    )


class TestPreferenceValidation(unittest.TestCase):
    def test_valid_values_are_normalized(self):
        prefs = CompositionPreferences.from_dict(
            {
                "design_version": 2,
                "position": {"horizontal": "RIGHT", "vertical": "35%", "offset_x": "-2%", "offset_y": "12px"},
                "spacing": {"margin_x": "5%", "margin_y": 40, "item": 1.2, "section": 2},
                "typography": {"heading_size": 48, "item_size": "28px", "label_size": 14},
                "max_width": "900px",
                "columns": "2",
            }
        )
        self.assertEqual(prefs.position.horizontal, "right")
        self.assertEqual(prefs.position.vertical, "35%")
        self.assertEqual(prefs.position.offset_x, "-2%")
        self.assertEqual(prefs.position.offset_y, "12px")
        self.assertEqual(prefs.spacing.margin_x, "5%")
        self.assertEqual(prefs.spacing.margin_y, 40.0)
        self.assertEqual(prefs.typography.item_size, "28px")
        self.assertEqual(prefs.typography.secondary_size, 14.0)
        self.assertEqual(prefs.max_width, "900px")
        self.assertEqual(prefs.columns, 2)
        round_trip = CompositionPreferences.from_dict(prefs.to_dict())
        self.assertEqual(round_trip.to_dict(), prefs.to_dict())

    def test_invalid_values_are_rejected(self):
        invalid = [
            {"position": {"horizontal": "diagonal"}},
            {"position": {"vertical": "120%"}},
            {"position": {"depth": 3}},
            {"spacing": {"item": 9}},
            {"spacing": {"margin_x": -4}},
            {"spacing": {"gutter": 1}},
            {"typography": {"item_size": "30%"}},
            {"typography": {"heading_size": 2}},
            {"typography": {"font_colour": "red"}},
            {"max_width": 0},
            {"columns": 5},
            {"design_version": 3},
        ]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ContentError):
                CompositionPreferences.from_dict(data)

    def test_design_version_defaults(self):
        self.assertEqual(CompositionPreferences().design_version, 2)
        self.assertEqual(CompositionPreferences.from_config({}).design_version, 2)
        # Plans saved before design_version existed keep the original layout.
        self.assertEqual(CompositionPreferences.from_dict({"preset": "minimal"}).design_version, 1)

    def test_merge_and_reset_nested_objects(self):
        base = {"preset": "editorial", "position": {"horizontal": "right", "offset_x": 10}}
        merged = merge_composition_updates(base, {"position": {"vertical": "top"}})
        self.assertEqual(merged["position"], {"horizontal": "right", "offset_x": 10, "vertical": "top"})
        self.assertEqual(merge_composition_updates(base, {"position": None})["position"], {})
        with self.assertRaises(ContentError):
            merge_composition_updates(base, {"colour": "red"})
        reset = reset_composition_paths(merged, ["position.offset_x"])
        self.assertEqual(reset["position"], {"horizontal": "right", "vertical": "top"})
        self.assertNotIn("preset", reset_composition_paths({"preset": "x", "sources": []}, None))
        with self.assertRaises(ContentError):
            reset_composition_paths(merged, ["position.offset_x.deep"])

    def test_reference_documents_every_preset(self):
        reference = composition_reference()
        self.assertIn("position.horizontal", reference["fields"])
        self.assertIn("typography.item_size", reference["fields"])
        self.assertEqual(
            set(reference["preset_defaults"]),
            {"minimal", "editorial", "artistic", "futuristic", "photography"},
        )


class TestAdaptiveComposition(unittest.TestCase):
    def test_position_controls_move_the_block(self):
        left = render(CompositionPreferences(preset="minimal")).metadata["content_rect"]
        right = render(
            CompositionPreferences(preset="minimal", position={"horizontal": "right", "vertical": "bottom"})
        ).metadata
        rect = right["content_rect"]
        self.assertGreater(rect["left"], left["left"])
        self.assertGreater(rect["top"], left["top"])
        self.assertAlmostEqual(rect["right"], right["safe_area"]["right"], delta=2)
        self.assertEqual(right["placement"]["horizontal"], "right")
        self.assertEqual(right["typography"]["alignment"], "right")

    def test_offsets_and_max_width(self):
        base = render(CompositionPreferences(preset="minimal")).metadata["content_rect"]
        moved = render(
            CompositionPreferences(preset="minimal", position={"offset_x": 100, "offset_y": "-40px"})
        ).metadata["content_rect"]
        self.assertAlmostEqual(moved["left"] - base["left"], 100, delta=2)
        self.assertAlmostEqual(moved["top"] - base["top"], -40, delta=2)
        narrow = render(CompositionPreferences(preset="minimal", max_width="20%")).metadata
        self.assertLessEqual(narrow["content_rect"]["width"], 1920 * 0.2 + 1)

    def test_explicit_sizes_are_preferred_sizes(self):
        meta = render(
            CompositionPreferences(
                preset="editorial",
                typography={"item_size": 24, "heading_size": 40, "secondary_size": 12},
            )
        ).metadata
        self.assertEqual(meta["font_sizes"]["body"], 24)
        self.assertEqual(meta["font_sizes"]["title"], 40)
        exact = render(
            CompositionPreferences(preset="minimal", typography={"item_size": "30px"}),
            size=(3840, 2160),
        ).metadata
        self.assertEqual(exact["font_sizes"]["body"], 30)

    def test_spacing_controls_change_rhythm(self):
        tight = render(CompositionPreferences(preset="minimal", spacing={"item": 0.2})).metadata
        loose = render(CompositionPreferences(preset="minimal", spacing={"item": 2.0})).metadata
        self.assertGreater(loose["content_rect"]["height"], tight["content_rect"]["height"])
        margin = render(CompositionPreferences(preset="minimal", spacing={"margin_x": "15%"})).metadata
        self.assertGreaterEqual(margin["safe_area"]["left"], 1920 * 0.15 - 1)

    def test_columns_setting(self):
        meta = render(CompositionPreferences(preset="minimal", columns=2), count=6).metadata
        self.assertEqual(meta["columns"], 2)

    def test_ultrawide_text_is_not_stretched_or_oversized(self):
        standard = render(CompositionPreferences(preset="editorial"), size=(2560, 1440)).metadata
        ultrawide = render(CompositionPreferences(preset="editorial"), size=(3440, 1440)).metadata
        self.assertEqual(ultrawide["font_sizes"]["body"], standard["font_sizes"]["body"])
        self.assertLess(ultrawide["content_rect"]["width"], 3440 * 0.35)
        self.assertGreaterEqual(ultrawide["safe_area"]["left"], (3440 - 2880) / 2)

    def test_short_wide_display_keeps_readable_moderate_text(self):
        meta = render(CompositionPreferences(preset="editorial"), size=(2048, 829), count=8).metadata
        self.assertGreaterEqual(meta["font_sizes"]["body"], 14)
        self.assertLessEqual(meta["font_sizes"]["body"], 26)
        self.assertLessEqual(meta["content_rect"]["height"], 829 * 0.7)
        self.assertFalse(meta["truncated"])


class TestServicePersistence(unittest.TestCase):
    def test_set_merges_nested_values_and_validates_before_writing(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            service = WallpaperService(backend=FakeBackend())
            service.set_wallpaper_preferences({"position": {"horizontal": "right"}})
            result = service.set_wallpaper_preferences(
                {"composition": {"position": {"vertical": "bottom"}}, "typography": {"item_size": 26}}
            )
            self.assertEqual(result["composition"]["position"]["horizontal"], "right")
            self.assertEqual(result["composition"]["position"]["vertical"], "bottom")
            saved = read_config(values)["composition"]
            self.assertEqual(saved["position"], {"horizontal": "right", "vertical": "bottom"})
            self.assertEqual(saved["typography"], {"item_size": 26})

            before = read_config(values)
            for bad in ({"position": {"horizontal": "up"}}, {"columns": 9}, {"spacing": {"x": 1}}):
                with self.subTest(bad=bad), self.assertRaises(ContentError):
                    service.set_wallpaper_preferences(bad)
            self.assertEqual(read_config(values), before)

    def test_reset_and_options(self):
        with isolated_xdg() as (_, values):
            write_config(values, dict(BASE_CONFIG, composition={"preset": "artistic", "position": {"horizontal": "center"}, "typography": {"item_size": 20}}))
            service = WallpaperService(backend=FakeBackend())
            result = service.reset_wallpaper_preferences(["typography.item_size"])
            self.assertIsNone(result["composition"]["typography"]["item_size"])
            self.assertEqual(result["composition"]["position"]["horizontal"], "center")
            result = service.reset_wallpaper_preferences()
            self.assertEqual(result["composition"]["preset"], "minimal")
            self.assertIsNone(result["composition"]["position"]["horizontal"])
            with self.assertRaises(ContentError):
                service.reset_wallpaper_preferences(["bogus"])
            self.assertNotIn("composition_options", service.get_wallpaper_preferences())
            options = service.get_wallpaper_preferences(include_options=True)["composition_options"]
            self.assertIn("preset_defaults", options)

    def test_config_set_and_load_validate_composition(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            config.update_config_path("composition.position.horizontal", "center")
            self.assertEqual(read_config(values)["composition"]["position"]["horizontal"], "center")
            with self.assertRaises(ContentError):
                config.update_config_path("composition.position.horizontal", "sideways")
            with self.assertRaises(ContentError):
                config.merge_config({"composition": {"columns": 12}})
            self.assertEqual(read_config(values)["composition"]["position"]["horizontal"], "center")


def run_cli(*argv):
    from src import cli

    stdout, stderr = io.StringIO(), io.StringIO()
    code = 0
    with mock.patch("sys.argv", ["genwal", *argv]), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            cli.main()
        except SystemExit as exc:
            code = exc.code or 0
    return code, stdout.getvalue(), stderr.getvalue()


class TestCompositionCli(unittest.TestCase):
    def test_set_show_reset_and_errors(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            self.assertEqual(run_cli("composition", "set", "position.horizontal", "right")[0], 0)
            self.assertEqual(run_cli("composition", "set", "typography.item_size", "26")[0], 0)
            self.assertEqual(run_cli("composition", "set", "spacing.margin_x", "5%")[0], 0)
            self.assertEqual(run_cli("composition", "set", "position", '{"offset_y": -40}')[0], 0)
            code, out, _ = run_cli("composition", "show", "--json")
            shown = json.loads(out)
            self.assertEqual(shown["position"]["horizontal"], "right")
            self.assertEqual(shown["position"]["offset_y"], -40.0)
            self.assertEqual(shown["typography"]["item_size"], 26.0)
            self.assertEqual(shown["spacing"]["margin_x"], "5%")

            code, _, err = run_cli("composition", "set", "position.horizontal", "diagonal")
            self.assertEqual(code, 1)
            self.assertIn("genwal composition options", err)
            self.assertEqual(read_config(values)["composition"]["position"]["horizontal"], "right")

            self.assertEqual(run_cli("composition", "reset", "typography.item_size")[0], 0)
            self.assertNotIn("item_size", read_config(values)["composition"]["typography"])

    def test_config_set_uses_the_same_validation(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            self.assertEqual(run_cli("config", "set", "composition.position.vertical", "top")[0], 0)
            self.assertEqual(read_config(values)["composition"]["position"]["vertical"], "top")
            code, _, err = run_cli("config", "set", "composition.columns", "7")
            self.assertEqual(code, 1)
            self.assertIn("columns", err)

    def test_options_and_version(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            code, out, _ = run_cli("composition", "options", "--json")
            self.assertEqual(code, 0)
            self.assertIn("position.vertical", json.loads(out)["fields"])
            code, out, _ = run_cli("--version")
            self.assertEqual(code, 0)
            from src.version import __version__

            self.assertEqual(out.strip(), f"genwal {__version__}")


def call_tool(server, name, arguments=None):
    result = asyncio.run(server.call_tool(name, arguments or {}))
    if result.structured_content is not None:
        return result.structured_content
    for content in result.content:
        if content.type == "text":
            return json.loads(content.text)
    raise AssertionError(f"no content from {name}")


@unittest.skipUnless(MCP_AVAILABLE, "optional mcp>=2,<3 dependency is not installed")
class TestMcpCompositionTools(unittest.TestCase):
    def test_inspect_modify_and_reset_preferences(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            server = create_server(wallpaper_service=WallpaperService(backend=FakeBackend()))
            prefs = call_tool(server, "get_wallpaper_preferences", {"include_options": True})
            self.assertTrue(prefs["ok"])
            self.assertIn("composition_options", prefs)
            self.assertIn("position", prefs["composition"])

            updated = call_tool(
                server,
                "set_wallpaper_preferences",
                {
                    "position": {"horizontal": "center", "vertical": "top", "offset_y": 30},
                    "spacing": {"margin_x": "6%", "item": 1.1},
                    "typography": {"item_size": 28, "alignment": "center"},
                    "max_width": "40%",
                    "columns": 1,
                },
            )
            self.assertTrue(updated["ok"], updated)
            saved = read_config(values)["composition"]
            self.assertEqual(saved["position"]["vertical"], "top")
            self.assertEqual(saved["spacing"]["margin_x"], "6%")
            self.assertEqual(saved["max_width"], "40%")
            self.assertEqual(saved["columns"], 1)

            rejected = call_tool(server, "set_wallpaper_preferences", {"position": {"horizontal": "nowhere"}})
            self.assertFalse(rejected["ok"])
            self.assertEqual(read_config(values)["composition"]["position"]["horizontal"], "center")

            reset = call_tool(server, "reset_wallpaper_preferences", {"fields": ["position"]})
            self.assertTrue(reset["ok"], reset)
            self.assertIsNone(reset["composition"]["position"]["horizontal"])
            self.assertEqual(read_config(values)["composition"]["max_width"], "40%")

    def test_create_and_preview_with_explicit_overrides(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            original = write_image(os.path.join(tmp, "original.png"))
            service = WallpaperService(backend=FakeBackend(initial={"DISPLAY-1": plain_snapshot(original)}))
            server = create_server(wallpaper_service=service)
            created = call_tool(
                server,
                "create_wallpaper",
                {
                    "title": "Focus",
                    "items": ["One", "Two", "Three"],
                    "preferences": {
                        "position": {"horizontal": "right", "vertical": "bottom"},
                        "typography": {"item_size": 20},
                    },
                },
            )
            self.assertTrue(created["ok"], created)
            entry = service.get_wallpaper(created["wallpaper_id"])
            self.assertEqual(entry["composition"]["placement"]["horizontal"], "right")
            self.assertEqual(entry["composition"]["placement"]["vertical"], "bottom")
            plan_prefs = entry["content_plan"]["composition"]
            self.assertEqual(plan_prefs["position"]["horizontal"], "right")
            # Request overrides never change saved preferences.
            self.assertNotIn("position", read_config(values).get("composition", {}))

            invalid = call_tool(
                server,
                "create_wallpaper",
                {"items": ["One"], "preferences": {"position": {"horizontal": "up"}}},
            )
            self.assertFalse(invalid["ok"])


class TestRefreshPreservesComposition(unittest.TestCase):
    def _setup(self, tmp, values):
        write_config(values, BASE_CONFIG)
        original = write_image(os.path.join(tmp, "a.png"), color=(12, 24, 40))
        replacement = write_image(os.path.join(tmp, "b.png"), color=(40, 30, 60))
        backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(original)})
        return WallpaperService(backend=backend), backend, replacement

    def test_refresh_ignores_later_global_preference_changes(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            service, backend, replacement = self._setup(tmp, values)
            created = service.create_wallpaper(
                transient_content={"title": "Plan", "items": ["Alpha", "Beta", "Gamma"]},
                preferences={
                    "preset": "editorial",
                    "position": {"horizontal": "right", "vertical": "top", "offset_x": -12},
                    "spacing": {"item": 1.4, "margin_y": "10%"},
                    "typography": {"item_size": 22, "heading_size": 36},
                    "max_width": "45%",
                },
                background={"kind": "current_desktop"},
            )
            entry1 = service.get_wallpaper(created.wallpaper_id)
            self.assertEqual(entry1["content_plan"]["composition"]["design_version"], 2)

            service.set_wallpaper_preferences(
                {
                    "preset": "futuristic",
                    "position": {"horizontal": "left", "vertical": "bottom"},
                    "typography": {"item_size": 40},
                    "spacing": {"item": 0.2},
                    "columns": 3,
                }
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(replacement))
            refreshed = service.refresh_wallpaper(created.wallpaper_id)
            entry2 = service.get_wallpaper(refreshed.wallpaper_id)

            self.assertEqual(entry2["content_plan"]["composition"], entry1["content_plan"]["composition"])
            for key in ("preset", "content_rect", "safe_area", "font_sizes", "columns", "items", "placement"):
                self.assertEqual(entry2["composition"][key], entry1["composition"][key], key)
            self.assertEqual(entry2["refresh"]["layout_deviations"], [])

    def test_legacy_plan_refreshes_with_original_layout(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            service, backend, replacement = self._setup(tmp, values)
            created = service.create_wallpaper(
                transient_content={"title": "Old", "items": ["Alpha", "Beta"]},
                preferences={"design_version": 1},
                background={"kind": "current_desktop"},
            )
            catalog = WallpaperCatalog()
            entry = service.get_wallpaper(created.wallpaper_id)
            plan = copy.deepcopy(entry["content_plan"])
            # Simulate a plan written before design_version existed.
            plan["composition"].pop("design_version")
            for key in ("position", "spacing", "max_width", "columns"):
                plan["composition"].pop(key, None)
            catalog.update(created.wallpaper_id, content_plan=plan)
            self.assertNotIn("placement", entry["composition"])

            backend.force_snapshot("DISPLAY-1", plain_snapshot(replacement))
            refreshed = service.refresh_wallpaper(created.wallpaper_id)
            entry2 = service.get_wallpaper(refreshed.wallpaper_id)
            self.assertNotIn("placement", entry2["composition"])
            for key in ("content_rect", "font_sizes", "safe_area"):
                self.assertEqual(entry2["composition"][key], entry["composition"][key], key)


class TestNoKeyDefaults(unittest.TestCase):
    def test_fresh_config_selects_openrouter_without_a_key(self):
        self.assertEqual(config.FALLBACK_DEFAULTS["quote_provider"], "csv")
        example = json.loads((Path(__file__).parent.parent / "config.example.json").read_text())
        self.assertEqual(example["image_provider"], "ai")
        self.assertEqual(example["ai"]["backend"], "openrouter")
        self.assertEqual(example["quote_provider"], "csv")
        self.assertEqual(example["ai"]["providers"]["pollinations"]["image_model"], "flux")
        from src.ai_setup import secret_values

        self.assertEqual(secret_values(example["ai"]), [])

    def test_key_detection(self):
        from src.ai_setup import missing_key_reason, resolve_api_key

        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-env"}, clear=True):
            self.assertTrue(missing_key_reason({"backend": "openrouter"}))
            self.assertTrue(missing_key_reason({"api_key": "YOUR_OPENROUTER_API_KEY"}))
            self.assertIsNone(missing_key_reason({"api_key": "sk-or-1"}))
            self.assertIsNone(missing_key_reason({"backend": "ollama"}))
            self.assertEqual(resolve_api_key({}), "")

    def test_ai_providers_without_key_never_call_the_network(self):
        from src.providers import auto_register
        from src.providers.base import get_provider

        auto_register()
        cfg = {"ai": {"backend": "openrouter"}, "csv": {}}
        with isolated_xdg(), mock.patch.dict(os.environ, {}, clear=True), mock.patch(
            "requests.post", side_effect=AssertionError("network used")
        ), contextlib.redirect_stdout(io.StringIO()) as out:
            quote = get_provider("quote", "ai", cfg).generate(1, {}, {})
            image = get_provider("image", "ai", cfg).generate(1, {}, {}, 64, 36)
        self.assertTrue(quote)
        self.assertEqual(image.size, (64, 36))
        self.assertIn("AI quotes skipped", out.getvalue())
        self.assertNotIn("Failed", out.getvalue())

    def test_ai_enable_requires_key_and_disable_restores_local(self):
        from src.ai_setup import ai_status, disable_ai, enable_ai

        with isolated_xdg() as (_, values), mock.patch.dict(os.environ, {}, clear=True):
            write_config(values, BASE_CONFIG)
            with self.assertRaises(ValueError):
                enable_ai(model_lookup=False)
            self.assertEqual(read_config(values)["image_provider"], "mesh")
            status = enable_ai(key="sk-or-x", model_lookup=False)
            self.assertTrue(status["enabled"])
            self.assertEqual(read_config(values)["ai"]["providers"]["openrouter"]["api_key"], "sk-or-x")
            status = disable_ai(forget_key=True)
            self.assertFalse(status["enabled"])
            saved = read_config(values)
            self.assertEqual((saved["image_provider"], saved["quote_provider"]), ("mesh", "csv"))
            self.assertNotIn("api_key", saved["ai"]["providers"]["openrouter"])
            self.assertFalse(ai_status(saved)["enabled"])


if __name__ == "__main__":
    unittest.main()


class TestBackgroundPatternList(unittest.TestCase):
    def test_mcp_pattern_list_matches_registered_image_providers(self):
        from src.providers.base import list_registered_providers
        from src.providers import auto_register

        auto_register()

        try:
            from src.mcp_server import server
        except ImportError:
            self.skipTest("mcp package not installed")
        listed = {name.strip() for name in server.BACKGROUND_PATTERNS.split(",")}
        registered = set(list_registered_providers()["image"]) - {"ai"}
        self.assertEqual(listed, registered)


class TestAutoResolution(unittest.TestCase):
    def _backend(self):
        from src.desktop.models import DisplayInfo

        return FakeBackend(displays=[
            DisplayInfo(id="WIDE", index=0, name="WIDE", width=640, height=268, primary=True)
        ])

    def test_auto_renders_generated_backgrounds_at_the_display_size(self):
        with isolated_xdg() as (_, values):
            write_config(values, dict(BASE_CONFIG, resolution="auto"))
            service = WallpaperService(backend=self._backend())
            created = service.create_wallpaper(transient_content={"items": ["Sharp"]})
            self.assertEqual((created.width, created.height), (640, 268))
            generated = service.generate(preview=True, log=False)
            self.assertEqual(Image.open(generated.path).size, (640, 268))
            self.assertEqual(service.get_wallpaper_preferences()["resolution"], "auto")

    def test_fixed_resolution_and_per_call_resolution_win_over_detection(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            service = WallpaperService(backend=self._backend())
            created = service.create_wallpaper(transient_content={"items": ["Fixed"]})
            self.assertEqual((created.width, created.height), (480, 270))
            explicit = service.create_wallpaper(
                transient_content={"items": ["Call"]}, resolution={"width": 320, "height": 180}
            )
            self.assertEqual((explicit.width, explicit.height), (320, 180))

    def test_auto_falls_back_to_1080p_without_a_backend(self):
        with isolated_xdg() as (_, values):
            write_config(values, dict(BASE_CONFIG, resolution="auto"))
            service = WallpaperService(backend=FakeBackend(capabilities={"display_info": False}))
            created = service.create_wallpaper(transient_content={"items": ["Headless"]})
            self.assertEqual((created.width, created.height), (1920, 1080))

    def test_resolution_preference_accepts_auto_and_fixed_sizes(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            service = WallpaperService(backend=FakeBackend())
            self.assertEqual(service.set_wallpaper_preferences({"resolution": "auto"})["resolution"], "auto")
            self.assertEqual(read_config(values)["resolution"], "auto")
            fixed = service.set_wallpaper_preferences({"resolution": "2560x1440"})["resolution"]
            self.assertEqual(fixed, {"width": 2560, "height": 1440})


class TestBackgroundQuality(unittest.TestCase):
    def test_grain_keeps_brightness_and_vignette_keeps_the_centre(self):
        import numpy as np
        from src.renderer import apply_grain, apply_vignette

        base = Image.new("RGB", (400, 200), (60, 40, 160))
        grained = np.asarray(apply_grain(base, seed=2**80 + 7), dtype=np.float32)
        self.assertLess(abs(grained.mean(axis=(0, 1)) - np.array([60, 40, 160])).max(), 0.5)
        self.assertGreater(grained.std(), 1.0)
        vignetted = apply_vignette(base)
        self.assertEqual(vignetted.getpixel((200, 100)), (60, 40, 160))
        self.assertLess(sum(vignetted.getpixel((0, 0))), sum((60, 40, 160)))

    def test_voronoi_renders_crisp_cells_at_full_resolution(self):
        import numpy as np
        from src.providers.images.voronoi import VoronoiImageProvider

        env = {"palette": {"background": "#101020", "accent": "#3040e0",
                           "secondary": "#8020a0", "highlight": "#ffffff"}}
        provider = VoronoiImageProvider({})
        image = provider.generate(5, env, {}, 800, 450)
        self.assertEqual(image.size, (800, 450))
        self.assertEqual(image.tobytes(), provider.generate(5, env, {}, 800, 450).tobytes())
        # Cell interiors are flat-shaded at full resolution: most neighbouring
        # pixels differ by only a level or two, while borders stay sharp.
        pixels = np.asarray(image, dtype=np.int16)
        step = np.abs(np.diff(pixels, axis=1)).max(axis=2)
        self.assertGreater((step <= 2).mean(), 0.9)
        self.assertGreater(step.max(), 40)
