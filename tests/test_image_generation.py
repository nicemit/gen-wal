import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from src.ai_prompt import ImagePromptSpec, build_image_prompt, normalize_style
from src.ai_setup import missing_key_reason
from src.backgrounds import BackgroundError
from src.composition.engine import CompositionEngine, render_document
from src.composition.preferences import CompositionPreferences
from src.content.models import ContentDocument, ContentError, ContentItem
from src.providers.images.ai import openrouter, pollinations
from src.services.creation import (
    assert_prompt_excludes_content,
    validate_background_preferences,
)
from src.services.wallpaper_service import WallpaperService
from tests.fakes import FakeBackend
from tests.helpers import isolated_xdg, write_config

try:  # optional dependency
    import mcp.server.mcpserver  # noqa: F401

    MCP_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised on base installs
    MCP_AVAILABLE = False

AI_CONFIG = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 42,
    "resolution": {"width": 480, "height": 270},
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "color_mode": "balanced",
    "ai": {"backend": "openrouter", "api_key": "sk-or-test-key"},
}

SECRET_ITEMS = ["Finish the quarterly tax filing", "Apologise to Priya about the launch"]


class RecordingGenerator:
    """Stands in for a backend's generate_image and records every prompt."""

    def __init__(self, color=(40, 90, 70)):
        self.calls = []
        self.color = color

    def __call__(self, prompt, seed, config, width, height):
        self.calls.append({"prompt": prompt, "seed": seed, "config": dict(config), "size": (width, height)})
        image = Image.new("RGB", (1024, 576), self.color)
        ImageDraw.Draw(image).rectangle((0, 0, 300, 576), fill=(200, 200, 180))
        return image


def write_image(path, size=(640, 360), busy_left=False, color=(40, 60, 80)):
    image = Image.new("RGB", size, color)
    if busy_left:
        draw = ImageDraw.Draw(image)
        for x in range(0, size[0] // 2, 6):
            draw.line((x, 0, x, size[1]), fill=(250, 250, 250), width=2)
        for y in range(0, size[1], 9):
            draw.line((0, y, size[0] // 2, y), fill=(0, 0, 0), width=2)
    image.save(path, format="PNG")
    return path


class TestPromptConstruction(unittest.TestCase):
    def test_prompt_expands_a_short_description_with_visual_requirements(self):
        prompt = build_image_prompt(
            ImagePromptSpec(
                width=3440,
                height=1440,
                description="Japanese forest at dawn",
                text_side="right",
            )
        )
        self.assertTrue(prompt.startswith("Japanese forest at dawn."))
        self.assertIn("ultrawide panoramic", prompt)
        self.assertIn("3440x1440", prompt)
        self.assertIn("focal point in the left part", prompt)
        self.assertIn("uncluttered right outer third", prompt)
        self.assertIn("Lighting:", prompt)
        self.assertIn("Depth:", prompt)
        for phrase in ("no text", "letters", "numbers", "logos", "watermarks", "user-interface"):
            self.assertIn(phrase, prompt)
        self.assertIn("Background artwork only", prompt)

    def test_styles_aspect_and_default_subjects(self):
        self.assertEqual(normalize_style("cyberpunk"), "scifi")
        with self.assertRaises(ValueError):
            normalize_style("clipart")
        wide = build_image_prompt(ImagePromptSpec(width=1920, height=1080, style="minimal", seed=3))
        self.assertIn("A wide desktop wallpaper", wide)
        self.assertIn("Minimalist fine-art photograph", wide)
        centered = build_image_prompt(ImagePromptSpec(width=1920, height=1080, text_side="center"))
        self.assertIn("calm, uncluttered central area", centered)
        low = build_image_prompt(
            ImagePromptSpec(width=1920, height=1080, text_side="center", text_vertical="bottom")
        )
        self.assertIn("focal point in the upper half", low)
        self.assertIn("central area toward the bottom", low)
        self.assertEqual(
            build_image_prompt(ImagePromptSpec(width=1920, height=1080, seed=9)),
            build_image_prompt(ImagePromptSpec(width=1920, height=1080, seed=9)),
        )

    def test_prompt_guard_rejects_repeated_content(self):
        document = ContentDocument(
            title="My week", items=[ContentItem(id="a", type="goal", text=SECRET_ITEMS[0])]
        )
        assert_prompt_excludes_content("misty forest at dawn", document)
        with self.assertRaises(ContentError):
            assert_prompt_excludes_content(
                f"a forest with the words {SECRET_ITEMS[0].upper()}", document
            )


class TestBackgroundRequests(unittest.TestCase):
    def test_prompt_requests_select_the_ai_provider_and_validate_fields(self):
        spec = validate_background_preferences(
            {"kind": "generated", "prompt": "  cedar   forest ", "backend": "Pollinations", "style": "photo"}
        )
        self.assertEqual(
            spec,
            {
                "kind": "generated",
                "image_provider": "ai",
                "prompt": "cedar forest",
                "style": "landscape",
                "backend": "pollinations",
            },
        )
        self.assertEqual(validate_background_preferences({"kind": "generated"}), {"kind": "generated"})
        with self.assertRaises(ContentError):
            validate_background_preferences({"kind": "image_provider", "image_provider": "mesh", "prompt": "x"})
        with self.assertRaises(ContentError):
            validate_background_preferences({"kind": "generated", "prompt": "x", "backend": "dalle-local"})
        with self.assertRaises(ContentError):
            validate_background_preferences({"kind": "user_file", "path": "/x.png", "prompt": "x"})
        with self.assertRaises(ContentError):
            validate_background_preferences({"kind": "generated", "prompt": "   "})

    def test_unknown_background_fields_are_rejected_not_ignored(self):
        with self.assertRaises(ContentError) as raised:
            validate_background_preferences({"kind": "generated", "promt": "cedar forest"})
        self.assertIn("promt", str(raised.exception))
        self.assertIn("prompt (text-to-image description)", str(raised.exception))
        with self.assertRaises(ContentError):
            validate_background_preferences({"kind": "generated", "seed": 4})
        self.assertEqual(
            validate_background_preferences(
                {"kind": "generated", "description": "cedar forest", "type": "generated"}
            )["prompt"],
            "cedar forest",
        )

    def test_openrouter_snaps_to_supported_aspect_ratios(self):
        cases = {
            (1920, 1080): "16:9",
            (2560, 1440): "16:9",
            (3440, 1440): "21:9",
            (2048, 829): "21:9",
            (1080, 1920): "9:16",
            (1280, 1024): "4:3",
        }
        for (width, height), expected in cases.items():
            details = openrouter.request_details({}, width, height)
            self.assertEqual(details["aspect_ratio"], expected, (width, height))
        self.assertEqual(openrouter.request_details({}, 3440, 1440)["resolution"], "2K")
        self.assertEqual(openrouter.request_details({}, 1280, 720)["resolution"], "1K")

    def test_pollinations_works_without_a_key_and_reports_limits(self):
        self.assertIsNone(missing_key_reason({"backend": "pollinations"}))
        self.assertIsNotNone(missing_key_reason({"backend": "openrouter"}))
        with mock.patch.dict(os.environ, {"POLLINATIONS_API_KEY": "pk_from_env"}):
            free = pollinations.request_details({}, 3440, 1440)
        self.assertEqual(free["tier"], "free")
        self.assertIn("watermark", free["limitations"])
        self.assertLessEqual(max(free["request_size"]), 1024)
        keyed = pollinations.request_details({"api_key": "pk_test"}, 3440, 1440)
        self.assertEqual(keyed["tier"], "api_key")
        self.assertNotIn("limitations", keyed)
        self.assertEqual(keyed["request_size"], [2048, 864])


class TestGeneratedBackgrounds(unittest.TestCase):
    def service(self, values, cfg=None):
        write_config(values, cfg or AI_CONFIG)
        return WallpaperService(backend=FakeBackend())

    def test_described_background_is_generated_cataloged_and_never_sees_content(self):
        with isolated_xdg() as (_, values):
            service = self.service(values)
            generator = RecordingGenerator()
            with mock.patch.object(openrouter, "generate_image", generator):
                result = service.create_wallpaper(
                    transient_content={"title": "Private plans", "items": SECRET_ITEMS},
                    content_mode="transient",
                    preferences={"position": {"horizontal": "right"}},
                    background={"kind": "generated", "prompt": "Japanese forest at dawn"},
                    resolution=(640, 360),
                )
            self.assertEqual(len(generator.calls), 1)
            prompt = generator.calls[0]["prompt"]
            self.assertTrue(prompt.startswith("Japanese forest at dawn."))
            for secret in [*SECRET_ITEMS, "Private plans"]:
                self.assertNotIn(secret.casefold(), prompt.casefold())
                self.assertNotIn(secret, json.dumps(generator.calls[0]["config"]))
            self.assertIn("uncluttered right third", prompt)

            entry = service.get_wallpaper(result.wallpaper_id)
            background = entry["background"]
            self.assertEqual(background["provider"], "ai")
            generation = background["generation"]
            self.assertEqual(generation["backend"], "openrouter")
            self.assertEqual(generation["prompt"], prompt)
            self.assertEqual(generation["aspect_ratio"], "16:9")
            self.assertFalse(generation["cached"])
            self.assertEqual(generation["source_size"], [1024, 576])
            self.assertEqual(entry["background_snapshot"]["kind"], "image")
            self.assertEqual(
                (entry["background_snapshot"]["width"], entry["background_snapshot"]["height"]),
                (1024, 576),
            )
            render_context = entry["content_plan"]["render_context"]
            self.assertEqual(render_context["image_provider"], "ai")
            with Image.open(entry["image_path"]) as image:
                self.assertEqual(image.size, (640, 360))
            self.assertEqual(
                [item["text"] for item in entry["content_plan"]["document"]["items"]],
                SECRET_ITEMS,
            )

    def test_unattended_ai_backgrounds_never_include_saved_content(self):
        with isolated_xdg() as (_, values):
            service = self.service(values, dict(AI_CONFIG, image_provider="ai"))
            generator = RecordingGenerator()
            with mock.patch.object(openrouter, "generate_image", generator):
                service.create_wallpaper(
                    transient_content={"items": SECRET_ITEMS}, content_mode="transient"
                )
            self.assertEqual(len(generator.calls), 1)
            for secret in SECRET_ITEMS:
                self.assertNotIn(secret.casefold(), generator.calls[0]["prompt"].casefold())

    def test_backend_override_cache_and_prompt_changes(self):
        with isolated_xdg() as (_, values):
            service = self.service(values)
            generator = RecordingGenerator()
            with mock.patch.object(pollinations, "generate_image", generator):
                first = service.create_wallpaper(
                    transient_content={"items": ["One"]},
                    background={"kind": "generated", "prompt": "desert dunes", "backend": "pollinations"},
                )
                again = service.create_wallpaper(
                    transient_content={"items": ["Two"]},
                    background={"kind": "generated", "prompt": "desert dunes", "backend": "pollinations"},
                )
                other = service.create_wallpaper(
                    transient_content={"items": ["Three"]},
                    background={"kind": "generated", "prompt": "ocean cliffs", "backend": "pollinations"},
                )
            self.assertEqual(len(generator.calls), 2)
            self.assertIn("ocean cliffs", generator.calls[1]["prompt"])
            self.assertEqual(service.get_wallpaper(first.wallpaper_id)["background"]["generation"]["backend"], "pollinations")
            self.assertTrue(service.get_wallpaper(again.wallpaper_id)["background"]["generation"]["cached"])
            self.assertFalse(service.get_wallpaper(other.wallpaper_id)["background"]["generation"]["cached"])

    def test_explicit_prompt_fails_loudly_and_unattended_fallback_is_recorded(self):
        with isolated_xdg() as (_, values):
            cfg = dict(AI_CONFIG, ai={"backend": "openrouter"})
            service = self.service(values, cfg)
            with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-from-env"}):
                with self.assertRaises(BackgroundError) as ctx:
                    service.create_wallpaper(
                        transient_content={"items": ["x"]},
                        background={"kind": "generated", "prompt": "forest"},
                    )
                self.assertEqual(ctx.exception.code, "image_provider_unavailable")
                self.assertIn("genwal ai key set --provider openrouter", ctx.exception.message)
                self.assertEqual(ctx.exception.details["provider"], "openrouter")

                service = self.service(values, dict(cfg, image_provider="ai"))
                result = service.create_wallpaper(transient_content={"items": ["x"]})
            background = service.get_wallpaper(result.wallpaper_id)["background"]
            self.assertEqual(background["provider"], "mesh")
            self.assertEqual(background["requested_provider"], "ai")
            self.assertIn("API key", background["generation"]["fallback"]["reason"])

        with isolated_xdg() as (_, values):
            service = self.service(values)
            with mock.patch.object(openrouter, "generate_image", side_effect=RuntimeError("HTTP 400")):
                with self.assertRaises(BackgroundError) as ctx:
                    service.create_wallpaper(
                        transient_content={"items": ["x"]},
                        background={"kind": "generated", "prompt": "forest"},
                    )
            self.assertEqual(ctx.exception.code, "image_generation_failed")
            self.assertIn("HTTP 400", ctx.exception.message)

    def test_revision_and_refresh_reuse_the_generated_background(self):
        with isolated_xdg() as (_, values):
            service = self.service(values)
            generator = RecordingGenerator()
            with mock.patch.object(openrouter, "generate_image", generator):
                source = service.create_wallpaper(
                    transient_content={"items": ["Original goal"]},
                    background={"kind": "generated", "prompt": "alpine lake"},
                )
            source_entry = service.get_wallpaper(source.wallpaper_id)
            with mock.patch.object(
                openrouter, "generate_image", side_effect=AssertionError("regenerated")
            ):
                revision = service.compose_current_wallpaper(
                    source_wallpaper_id=source.wallpaper_id,
                    transient_content={"items": ["Updated goal"]},
                )
            entry = service.get_wallpaper(revision.wallpaper_id)
            self.assertTrue(entry["revision"]["background_preserved"])
            self.assertEqual(
                entry["background_snapshot"]["sha256"], source_entry["background_snapshot"]["sha256"]
            )
            self.assertEqual(entry["background"]["generation"], source_entry["background"]["generation"])
            self.assertEqual(service.get_wallpaper(source.wallpaper_id), source_entry)

            with mock.patch.object(openrouter, "generate_image", RecordingGenerator((90, 40, 40))) as fresh:
                refreshed = service.refresh_wallpaper(
                    source.wallpaper_id,
                    background={"kind": "generated", "prompt": "night city in rain"},
                )
            self.assertEqual(len(fresh.calls), 1)
            refreshed_entry = service.get_wallpaper(refreshed.wallpaper_id)
            self.assertEqual(refreshed_entry["refresh_of"], source.wallpaper_id)
            self.assertIn("night city in rain", refreshed_entry["background"]["generation"]["prompt"])
            self.assertEqual(
                [item["text"] for item in refreshed_entry["content_plan"]["document"]["items"]],
                ["Original goal"],
            )


class TestLocalImagesAndComposition(unittest.TestCase):
    def test_agent_generated_file_is_composed_previewed_and_applied_without_network(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, dict(AI_CONFIG, ai={"backend": "openrouter"}))
            path = write_image(os.path.join(tmp, "agent-art.png"), size=(1600, 900))
            backend = FakeBackend()
            service = WallpaperService(backend=backend)
            with mock.patch("requests.get", side_effect=AssertionError("network")), mock.patch(
                "requests.post", side_effect=AssertionError("network")
            ):
                created = service.create_wallpaper(
                    transient_content={"items": ["Write every morning"]},
                    background={"kind": "user_file", "path": path},
                    resolution=(800, 450),
                )
                preview = service.preview_wallpaper(wallpaper_id=created.wallpaper_id)
            entry = service.get_wallpaper(created.wallpaper_id)
            self.assertEqual(entry["background"]["kind"], "user_file")
            self.assertEqual(entry["background_snapshot"]["kind"], "file")
            self.assertEqual(preview.wallpaper_id, created.wallpaper_id)
            self.assertEqual(backend.set_calls, [])
            self.assertTrue(service.apply_wallpaper(created.wallpaper_id).applied)
            self.assertEqual(len(backend.set_calls), 1)

            with self.assertRaises(BackgroundError):
                service.create_wallpaper(
                    transient_content={"items": ["x"]},
                    background={"kind": "user_file", "path": "https://example.com/a.png"},
                )
            text_file = Path(tmp) / "notes.png"
            text_file.write_text("not an image")
            with self.assertRaises(BackgroundError):
                service.create_wallpaper(
                    transient_content={"items": ["x"]},
                    background={"kind": "user_file", "path": str(text_file)},
                )

    def test_text_moves_to_the_quieter_side_of_a_photo_unless_positioned(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, AI_CONFIG)
            path = write_image(os.path.join(tmp, "busy-left.png"), busy_left=True)
            service = WallpaperService(backend=FakeBackend())
            auto = service.create_wallpaper(
                transient_content={"items": ["Plan the trip"]},
                background={"kind": "user_file", "path": path},
            )
            entry = service.get_wallpaper(auto.wallpaper_id)
            self.assertEqual(entry["background"]["placement"]["side"], "right")
            plan = entry["content_plan"]["composition"]
            self.assertEqual(plan["position"]["horizontal"], "right")
            self.assertEqual(plan["typography"]["alignment"], "left")

            fixed = service.create_wallpaper(
                transient_content={"items": ["Plan the trip"]},
                preferences={"position": {"horizontal": "left"}},
                background={"kind": "user_file", "path": path},
            )
            fixed_entry = service.get_wallpaper(fixed.wallpaper_id)
            self.assertNotIn("placement", fixed_entry["background"])
            self.assertEqual(fixed_entry["content_plan"]["composition"]["position"]["horizontal"], "left")

    def test_backgrounds_are_cover_fitted_not_stretched(self):
        image = Image.new("RGB", (200, 100), (0, 0, 255))
        ImageDraw.Draw(image).rectangle((0, 0, 49, 99), fill=(255, 0, 0))
        result = CompositionEngine().render(
            image, ContentDocument(title="", items=[]), {}, CompositionPreferences(), (100, 100)
        )
        self.assertEqual(result.image.size, (100, 100))
        self.assertEqual(result.image.getpixel((2, 50)), (0, 0, 255))

    def test_contrast_veil_stays_local_to_the_text(self):
        background = Image.new("RGB", (960, 540), (250, 250, 250))
        document = ContentDocument(
            title="", items=[ContentItem(id="a", type="goal", text="Run a half marathon")]
        )
        prefs = CompositionPreferences.from_dict(
            {
                "design_version": 2,
                "preset": "minimal",
                "contrast": {"tone": "dark"},
                "position": {"horizontal": "left"},
            }
        )
        result = render_document(background, document, {}, prefs, (960, 540))
        self.assertGreater(result.metadata["contrast"]["veil_opacity"], 0.2)
        rect = result.metadata["content_rect"]
        inside = result.image.getpixel((int(rect["left"]) + 2, int(rect["top"]) + 2))
        far = result.image.getpixel((950, 10))
        self.assertGreater(sum(far) / 3, sum(inside) / 3 + 60)

    def test_preset_wash_follows_the_block_not_its_alignment(self):
        background = Image.new("RGB", (960, 540), (150, 150, 150))
        document = ContentDocument(
            title="", items=[ContentItem(id="a", type="goal", text="Run a half marathon")]
        )
        prefs = CompositionPreferences.from_dict(
            {
                "design_version": 2,
                "preset": "editorial",
                "position": {"horizontal": "right"},
                "typography": {"alignment": "left"},
            }
        )
        result = render_document(background, document, {}, prefs, (960, 540))
        left = result.image.getpixel((5, 270))
        right = result.image.getpixel((955, 270))
        self.assertGreater(sum(left) / 3, sum(right) / 3 + 40)

    def test_photographs_get_a_lighter_preset_wash(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, AI_CONFIG)
            path = write_image(os.path.join(tmp, "photo.png"))
            service = WallpaperService(backend=FakeBackend())
            photo = service.create_wallpaper(
                transient_content={"items": ["Plan the trip"]},
                preset="editorial",
                background={"kind": "user_file", "path": path},
            )
            contrast = service.get_wallpaper(photo.wallpaper_id)["content_plan"]["composition"]["contrast"]
            self.assertAlmostEqual(contrast["scrim"], 0.39)

            explicit = service.create_wallpaper(
                transient_content={"items": ["Plan the trip"]},
                preset="editorial",
                preferences={"contrast": {"scrim": 0.7}},
                background={"kind": "user_file", "path": path},
            )
            contrast = service.get_wallpaper(explicit.wallpaper_id)["content_plan"]["composition"]["contrast"]
            self.assertAlmostEqual(contrast["scrim"], 0.7)


@unittest.skipUnless(MCP_AVAILABLE, "optional mcp>=2,<3 dependency is not installed")
class TestGeneratedBackgroundsMcp(unittest.TestCase):
    def call(self, server, name, arguments=None):
        result = asyncio.run(server.call_tool(name, arguments or {}))
        if result.structured_content is not None:
            return result.structured_content
        return json.loads(next(c.text for c in result.content if c.type == "text"))

    def test_agent_describes_previews_and_applies_a_wallpaper(self):
        from src.mcp_server.server import create_server

        with isolated_xdg() as (_, values):
            write_config(values, AI_CONFIG)
            backend = FakeBackend()
            server = create_server(wallpaper_service=WallpaperService(backend=backend))
            tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
            self.assertEqual(len(tools), 20)
            self.assertIn("prompt", tools["create_wallpaper"].description + json.dumps(
                tools["create_wallpaper"].input_schema
            ))
            generator = RecordingGenerator()
            with mock.patch.object(openrouter, "generate_image", generator):
                display = self.call(server, "get_display_info")
                created = self.call(
                    server,
                    "create_wallpaper",
                    {
                        "title": "This week",
                        "items": SECRET_ITEMS,
                        "preset": "minimal",
                        "preferences": {
                            "position": {"horizontal": "right"},
                            "typography": {"alignment": "left"},
                        },
                        "background": {
                            "kind": "generated",
                            "prompt": "ultrawide Japanese forest at dawn",
                        },
                        "width": 3440,
                        "height": 1440,
                    },
                )
            self.assertIn("ok", display)
            self.assertTrue(created["ok"], created)
            self.assertEqual(created["application_status"], "not_applied")
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(created["metadata"]["background"]["generation"]["aspect_ratio"], "21:9")
            for secret in SECRET_ITEMS:
                self.assertNotIn(secret.casefold(), generator.calls[0]["prompt"].casefold())

            preview = self.call(server, "preview_wallpaper", {"wallpaper_id": created["wallpaper_id"]})
            self.assertEqual(preview["wallpaper_id"], created["wallpaper_id"])
            self.assertEqual(backend.set_calls, [])
            applied = self.call(server, "set_wallpaper", {"wallpaper_id": created["wallpaper_id"]})
            self.assertTrue(applied["ok"], applied)
            self.assertEqual(len(backend.set_calls), 1)

            leaked = self.call(
                server,
                "create_wallpaper",
                {"items": SECRET_ITEMS, "background": {"kind": "generated", "prompt": SECRET_ITEMS[0]}},
            )
            self.assertFalse(leaked["ok"])
            bad = self.call(
                server,
                "create_wallpaper",
                {"items": ["x"], "background": {"kind": "generated", "prompt": "x", "backend": "nope"}},
            )
            self.assertFalse(bad["ok"])


if __name__ == "__main__":
    unittest.main()
