import itertools
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from src.composition import (
    CompositionEngine,
    CompositionPreferences,
    ContrastPreferences,
    TypographyPreferences,
    get_preset,
    render_document,
    resolve_safe_area,
)
from src.composition import fonts as fontlib
from src.composition.color import contrast_against_gray, worst_case_gray
from src.composition.safe_areas import SafeArea
from src.content.models import ContentDocument, ContentError, ContentItem
from src.services.wallpaper_service import WallpaperService
from tests.helpers import isolated_xdg, write_config

REPO_ROOT = Path(__file__).resolve().parents[1]

PALETTE = {
    "text_color": (242, 236, 224),
    "shadow_color": (8, 9, 11),
    "accent": "#d9a85f",
}

GOALS_3 = [
    ContentItem("g1", "goal", "Finish the composition engine and share a preview"),
    ContentItem("g2", "reminder", "Call Alex about the weekend plans"),
    ContentItem("g3", "intention", "Slow down and protect two hours of deep work"),
]

SHORT_GOALS_15 = [
    "Ship the composition engine",
    "Read 20 pages",
    "Call Alex",
    "Walk for 30 minutes",
    "Write the weekly note",
    "Meal prep for tomorrow",
    "Review budget",
    "Stretch and reset",
    "Sort inbox",
    "Practice guitar",
    "Plan the weekend",
    "Back up photos",
    "Water the plants",
    "Send the invoice",
    "Wind down by 22:30",
]


def make_document(count=3, title="Today", text=None):
    if text is None:
        items = [
            ContentItem(
                f"item-{index}",
                ("goal", "reminder", "intention")[index % 3],
                SHORT_GOALS_15[index % len(SHORT_GOALS_15)],
            )
            for index in range(count)
        ]
    else:
        items = [
            ContentItem(f"item-{index}", "goal", text)
            for index in range(count)
        ]
    return ContentDocument(title=title, items=items)


def solid_background(width=1920, height=1080, color=(24, 34, 52)):
    return Image.new("RGB", (width, height), color)


def assert_boxes_inside_safe(testcase, metadata):
    safe = metadata["safe_area"]
    boxes = []
    if metadata.get("title_box"):
        boxes.append(metadata["title_box"])
    boxes.extend(item["box"] for item in metadata["items"])
    for box in boxes:
        testcase.assertGreaterEqual(box["left"], safe["left"] - 1, metadata)
        testcase.assertGreaterEqual(box["top"], safe["top"] - 1, metadata)
        testcase.assertLessEqual(box["right"], safe["right"] + 1, metadata)
        testcase.assertLessEqual(box["bottom"], safe["bottom"] + 1, metadata)


class TestCompositionPreferencesPhase3(unittest.TestCase):
    def test_presets_and_aliases_validate(self):
        for name, expected in [
            ("minimal", "minimal"),
            ("editorial", "editorial"),
            ("artistic", "artistic"),
            ("futuristic", "futuristic"),
            ("futuristic/cyberpunk", "futuristic"),
            ("Futuristic-Cyberpunk", "futuristic"),
            ("cyberpunk", "futuristic"),
            ("photography", "photography"),
            ("photo", "photography"),
        ]:
            prefs = CompositionPreferences.from_config(
                {"composition": {"preset": name}}
            )
            self.assertEqual(prefs.preset, expected)
            self.assertEqual(get_preset(name).name, expected)
        with self.assertRaises(ContentError):
            CompositionPreferences.from_config({"composition": {"preset": "nope"}})

    def test_legacy_layout_mapping_is_preserved(self):
        self.assertEqual(
            CompositionPreferences.from_config({"layout": "minimal"}).preset,
            "minimal",
        )
        self.assertEqual(
            CompositionPreferences.from_config({"layout": "centered"}).preset,
            "editorial",
        )
        explicit = CompositionPreferences.from_config(
            {"layout": "centered", "composition": {"preset": "photography"}}
        )
        self.assertEqual(explicit.preset, "photography")

    def test_typography_contrast_safe_area_roundtrip(self):
        prefs = CompositionPreferences.from_dict(
            {
                "preset": "editorial",
                "layout": "centered",
                "show_title": False,
                "include_done": True,
                "max_items": 9,
                "typography": {
                    "family": "serif",
                    "display_family": "serif",
                    "body_weight": "medium",
                    "scale": 1.1,
                    "base_size": 44,
                    "title_scale": 1.2,
                    "body_scale": 0.95,
                    "label_scale": 1.1,
                    "line_height": 1.4,
                    "letter_spacing": 0.02,
                    "title_letter_spacing": 0.01,
                    "label_letter_spacing": 0.18,
                    "alignment": "center",
                    "wrap": "balanced",
                },
                "safe_area": {"left": "8%", "icons": {"side": "left", "size": 80}},
                "contrast": {
                    "enabled": True,
                    "min_ratio": 5.0,
                    "tone": "dark",
                    "scrim": 0.25,
                    "shadow": False,
                },
            }
        )
        roundtrip = CompositionPreferences.from_dict(prefs.to_dict())
        self.assertEqual(roundtrip.to_dict(), prefs.to_dict())
        self.assertFalse(prefs.show_title)
        self.assertEqual(prefs.typography.alignment, "center")
        self.assertEqual(prefs.typography.wrap, "balanced")
        self.assertEqual(prefs.contrast.min_ratio, 5.0)

    def test_invalid_phase3_preferences_raise_content_error(self):
        with self.assertRaises(ContentError):
            TypographyPreferences(scale=0)
        with self.assertRaises(ContentError):
            TypographyPreferences(line_height=0.2)
        with self.assertRaises(ContentError):
            TypographyPreferences(letter_spacing=2.0)
        with self.assertRaises(ContentError):
            TypographyPreferences(alignment="diagonal")
        with self.assertRaises(ContentError):
            TypographyPreferences(wrap="random")
        with self.assertRaises(ContentError):
            ContrastPreferences(min_ratio=0.5)
        with self.assertRaises(ContentError):
            ContrastPreferences(tone="sepia")
        with self.assertRaises(ContentError):
            ContrastPreferences(scrim=1.5)
        with self.assertRaises(ContentError):
            CompositionPreferences(safe_area="not-an-object")
        with self.assertRaises(ContentError):
            CompositionPreferences.from_dict({"preset": "minimal", "typography": []})

    def test_config_example_has_valid_phase3_composition(self):
        raw = json.loads((REPO_ROOT / "config.example.json").read_text())
        prefs = CompositionPreferences.from_config(raw)
        self.assertIn(prefs.preset, ("minimal", "editorial", "artistic", "futuristic", "photography"))
        self.assertTrue(prefs.contrast.enabled)
        self.assertGreaterEqual(prefs.contrast.min_ratio, 4.5)


class TestSafeAreas(unittest.TestCase):
    def test_defaults_percentages_pixels_and_zones(self):
        default = resolve_safe_area({}, 1920, 1080)
        self.assertEqual(default.left, 59)
        self.assertEqual(default.right, 1861)
        self.assertEqual(default.top, 59)
        self.assertEqual(default.bottom, 1021)

        configured = resolve_safe_area(
            {
                "left": 100,
                "top": "10%",
                "right": 0.05,
                "icons": {"side": "left", "size": 80},
                "dock": 60,
                "panel": 40,
            },
            2000,
            1000,
        )
        base = round(1000 * 0.055)
        self.assertEqual(configured.left, 100 + 80)
        self.assertEqual(configured.top, 100)  # explicit 10% overrides base
        self.assertEqual(configured.right, 2000 - 100)  # 0.05 of width
        self.assertEqual(configured.bottom, 1000 - (base + 60 + 40))
        self.assertIsInstance(configured, SafeArea)

    def test_taskbar_and_panel_alias_and_disable(self):
        alias = resolve_safe_area(
            {"panel": {"side": "top", "size": 30}, "taskbar": {"side": "top", "size": 50}},
            1000,
            800,
        )
        base = round(800 * 0.055)
        self.assertEqual(alias.top, base + 50)

        disabled = resolve_safe_area({"dock": {"enabled": False, "size": 80}}, 1000, 800)
        self.assertEqual(disabled.bottom, 800 - base)

    def test_clamps_to_leave_twenty_percent_usable(self):
        safe = resolve_safe_area(
            {"left": 5000, "right": 5000, "top": 5000, "bottom": 5000}, 1920, 1080
        )
        self.assertGreaterEqual(safe.width, int(1920 * 0.2) - 1)
        self.assertGreaterEqual(safe.height, int(1080 * 0.2) - 1)
        self.assertGreater(safe.width, 0)
        self.assertGreater(safe.height, 0)

    def test_invalid_safe_area_values_raise(self):
        for cfg in [
            {"left": -5},
            {"left": "abc"},
            {"icons": {"side": "diagonal", "size": 10}},
            {"dock": -1},
        ]:
            with self.subTest(cfg=cfg), self.assertRaises(ContentError):
                resolve_safe_area(cfg, 1920, 1080)


class TestFontsAndTypographyHelpers(unittest.TestCase):
    def test_resolves_distinct_families_and_weights(self):
        sans = fontlib.resolve_font_path("sans", "regular")
        serif = fontlib.resolve_font_path("serif", "regular")
        mono = fontlib.resolve_font_path("mono", "regular")
        bold = fontlib.resolve_font_path("sans", "bold")
        italic = fontlib.resolve_font_path("serif", "regular", True)
        for path in (sans, serif, mono, bold, italic):
            self.assertIsNotNone(path)
            self.assertTrue(os.path.isfile(path), path)
        self.assertNotEqual(sans, serif)
        self.assertNotEqual(serif, mono)
        self.assertEqual(italic, fontlib.resolve_font_path("serif", "regular", True))

    def test_wrap_split_truncate_use_real_advances(self):
        stack = fontlib.get_font_stack("sans", "regular", False, 32)
        text = "A meaningful goal that needs careful wrapping across several lines"
        width = 260.0
        lines = fontlib.wrap_text(text, stack, width)
        self.assertGreater(len(lines), 1)
        for line in lines:
            self.assertLessEqual(stack.measure(line), width + 0.5)
        self.assertEqual(" ".join(lines), text)

        unbroken = "Supercalifragilisticexpialidocious" * 3
        pieces = fontlib.wrap_text(unbroken, stack, 180)
        self.assertGreater(len(pieces), 1)
        for piece in pieces:
            self.assertLessEqual(stack.measure(piece), 180 + 0.5)

        explicit = fontlib.wrap_text("First line\nSecond line", stack, 500)
        self.assertEqual(explicit, ["First line", "Second line"])

        truncated = fontlib.truncate_to_width(stack, text, 160.0)
        self.assertTrue(truncated.endswith("…"))
        self.assertLessEqual(stack.measure(truncated), 160.0 + 0.5)

    def test_unicode_fallback_and_complex_script_tracking(self):
        stack = fontlib.get_font_stack("sans", "regular", False, 36)
        sample = "Hello 世界 مرحبا नियोजन Привет 🎯"
        runs = stack.runs(sample)
        paths = [path for path, _font, _run in runs]
        self.assertTrue(any("DroidSansFallbackFull" in (path or "") or "CJK" in (path or "") for path in paths))
        self.assertGreater(len({path for path in paths if path}), 1)
        self.assertEqual("".join(run for _p, _f, run in runs), "Hello 世界 مرحبا नियोजन Привет ◆")
        self.assertGreater(stack.measure(sample), stack.measure("Hello"))

        # Tracking must not break shaping for Arabic/complex scripts.
        arabic = "مرحبا"
        self.assertEqual(stack.measure(arabic, tracking=4.0), stack.measure(arabic))
        latin_untracked = stack.measure("Hello")
        latin_tracked = stack.measure("Hello", tracking=4.0)
        self.assertGreater(latin_tracked, latin_untracked)

    def test_font_cache_can_be_cleared_deterministically(self):
        path1 = fontlib.resolve_font_path("sans", "regular")
        fontlib.clear_font_cache()
        path2 = fontlib.resolve_font_path("sans", "regular")
        self.assertEqual(path1, path2)


class TestContrastAndPresets(unittest.TestCase):
    def test_presets_render_distinct_outputs_and_valid_metadata(self):
        background = solid_background(1280, 720, (46, 62, 92))
        doc = make_document(4)
        outputs = {}
        for preset in ("minimal", "editorial", "artistic", "futuristic", "photography"):
            result = render_document(
                background, doc, PALETTE, CompositionPreferences(preset=preset)
            )
            self.assertEqual(result.image.size, (1280, 720))
            self.assertEqual(result.image.mode, "RGB")
            self.assertEqual(result.metadata["preset"], preset)
            self.assertTrue(result.metadata["contrast"]["enabled"])
            self.assertGreaterEqual(
                result.metadata["contrast"]["ratio"],
                result.metadata["contrast"]["min_ratio"] - 0.001,
            )
            json.dumps(result.metadata)  # serializable
            outputs[preset] = result.image.tobytes()
        self.assertEqual(len(set(outputs.values())), 5)

    def test_contrast_is_enforced_on_dark_and_light_backgrounds(self):
        palette = {"text_color": "#8a8a8a", "accent": "#777777"}
        doc = make_document(3)
        for color, label in [((18, 22, 30), "dark"), ((246, 243, 238), "light")]:
            for preset in ("minimal", "editorial", "artistic", "futuristic", "photography"):
                with self.subTest(color=label, preset=preset):
                    result = render_document(
                        solid_background(1280, 720, color),
                        doc,
                        palette,
                        CompositionPreferences(preset=preset),
                    )
                    contrast = result.metadata["contrast"]
                    self.assertGreaterEqual(contrast["ratio"], 4.5 - 0.001, contrast)
                    self.assertIn(contrast["tone"], ("dark", "light"))

    def test_tone_and_disabled_contrast_preferences(self):
        doc = make_document(2)
        gray = solid_background(1280, 720, (128, 128, 128))
        default = render_document(
            gray, doc, {"text_color": "#8a8a8a"},
            CompositionPreferences(preset="minimal", design_version=1),
        )
        self.assertGreaterEqual(default.metadata["contrast"]["ratio"], 4.5 - 0.001)
        self.assertGreater(default.metadata["contrast"]["veil_opacity"], 0)
        adaptive = render_document(
            gray, doc, {"text_color": "#8a8a8a"}, CompositionPreferences(preset="minimal")
        )
        self.assertGreaterEqual(adaptive.metadata["contrast"]["ratio"], 4.5 - 0.001)

        disabled_prefs = CompositionPreferences(
            preset="minimal",
            contrast=ContrastPreferences(enabled=False, min_ratio=4.5),
        )
        disabled = render_document(gray, doc, {"text_color": "#8a8a8a"}, disabled_prefs)
        self.assertFalse(disabled.metadata["contrast"]["enabled"])
        self.assertEqual(disabled.metadata["contrast"]["veil_opacity"], 0)
        self.assertLess(disabled.metadata["contrast"]["ratio"], 4.5)

        forced = render_document(
            solid_background(1280, 720, (10, 10, 10)),
            doc,
            {"text_color": "#8a8a8a"},
            CompositionPreferences(
                preset="minimal",
                contrast=ContrastPreferences(tone="light", min_ratio=4.5),
            ),
        )
        self.assertEqual(forced.metadata["contrast"]["tone"], "light")
        self.assertLessEqual(forced.metadata["text_color"][0], 80)
        self.assertGreaterEqual(forced.metadata["contrast"]["ratio"], 4.5 - 0.001)

    def test_worst_case_gray_percentiles(self):
        dark_text_box = Image.new("RGB", (100, 100), (40, 40, 40))
        # 5% bright speck should not force the 99.5th percentile dark-text check,
        # but it must dominate the bright-background (light text) check.
        for x in range(100):
            for y in range(5):
                dark_text_box.putpixel((x, y), (250, 250, 250))
        self.assertTrue(worst_case_gray(dark_text_box, [(0, 0, 100, 100)], for_light_text=True) >= 240)
        self.assertLess(worst_case_gray(dark_text_box, [(0, 0, 100, 100)], for_light_text=False), 80)
        self.assertGreater(contrast_against_gray((255, 255, 255), 10), 10)


class TestAdaptiveLayouts(unittest.TestCase):
    def test_resolutions_and_aspect_ratios(self):
        doc = make_document(5)
        cases = [
            (1366, 768, 1),
            (1920, 1080, 1),
            (2560, 1440, 1),
            (3440, 1440, 1),
            (1080, 1920, 1),
            (3840, 2160, 1),
        ]
        for width, height, expected_columns in cases:
            with self.subTest(size=(width, height)):
                result = render_document(
                    solid_background(640, 360, (46, 60, 84)),
                    doc,
                    PALETTE,
                    CompositionPreferences(preset="minimal"),
                    resolution=(width, height),
                )
                meta = result.metadata
                self.assertEqual(result.image.size, (width, height))
                self.assertEqual(meta["canvas"], [width, height])
                self.assertEqual(meta["items_rendered"], 5)
                self.assertFalse(meta["truncated"])
                self.assertEqual(meta["columns"], expected_columns)
                self.assertGreaterEqual(meta["font_sizes"]["body"], max(4, int(16 * min(width, height) / 1080)))
                assert_boxes_inside_safe(self, meta)

    def _render_pair(self, version):
        doc = make_document(3)
        return [
            render_document(
                solid_background(640, 360, (40, 40, 60)),
                doc,
                PALETTE,
                CompositionPreferences(preset="minimal", design_version=version),
                resolution=size,
            )
            for size in ((1920, 1080), (3840, 2160))
        ]

    def test_font_size_scales_with_resolution(self):
        small, large = self._render_pair(1)
        self.assertAlmostEqual(
            large.metadata["font_sizes"]["body"] / small.metadata["font_sizes"]["body"],
            2.0,
            delta=0.15,
        )
        self.assertAlmostEqual(
            large.metadata["safe_area"]["left"] / small.metadata["safe_area"]["left"],
            2.0,
            delta=0.15,
        )

    def test_adaptive_font_size_scales_sublinearly(self):
        small, large = self._render_pair(2)
        ratio = large.metadata["font_sizes"]["body"] / small.metadata["font_sizes"]["body"]
        self.assertGreater(ratio, 1.6)
        self.assertLess(ratio, 1.95)
        self.assertAlmostEqual(
            large.metadata["safe_area"]["left"] / small.metadata["safe_area"]["left"],
            2.0,
            delta=0.15,
        )

    def test_three_and_fifteen_items_adapt_layout(self):
        background = solid_background(2560, 1440, (50, 70, 95))
        three = render_document(
            background,
            make_document(3),
            PALETTE,
            CompositionPreferences(preset="minimal"),
            resolution=(1920, 1080),
        )
        fifteen = render_document(
            background,
            make_document(15),
            PALETTE,
            CompositionPreferences(preset="minimal"),
            resolution=(1920, 1080),
        )
        self.assertEqual(three.metadata["columns"], 1)
        self.assertGreaterEqual(fifteen.metadata["columns"], 2)
        self.assertEqual(three.metadata["items_rendered"], 3)
        self.assertEqual(fifteen.metadata["items_rendered"], 15)
        self.assertFalse(fifteen.metadata["truncated"])
        self.assertGreater(three.metadata["font_sizes"]["body"], fifteen.metadata["font_sizes"]["body"])
        self.assertGreaterEqual(fifteen.metadata["font_sizes"]["body"], 16)
        assert_boxes_inside_safe(self, three.metadata)
        assert_boxes_inside_safe(self, fifteen.metadata)

        # Item boxes within a column must not overlap vertically.
        boxes = [item["box"] for item in fifteen.metadata["items"] if item["column"] == 0]
        boxes.sort(key=lambda box: box["top"])
        for previous, current in zip(boxes, boxes[1:]):
            self.assertLessEqual(previous["bottom"], current["top"] + 1)

    def test_ultrawide_uses_three_columns_for_many_items(self):
        result = render_document(
            solid_background(800, 400, (34, 44, 64)),
            make_document(15),
            PALETTE,
            CompositionPreferences(preset="editorial", design_version=1),
            resolution=(3440, 1440),
        )
        self.assertEqual(result.metadata["columns"], 3)
        self.assertEqual(result.metadata["items_rendered"], 15)
        self.assertFalse(result.metadata["truncated"])
        assert_boxes_inside_safe(self, result.metadata)

    def test_adaptive_ultrawide_keeps_many_items_in_focus_zone(self):
        result = render_document(
            solid_background(800, 400, (34, 44, 64)),
            make_document(15),
            PALETTE,
            CompositionPreferences(preset="editorial"),
            resolution=(3440, 1440),
        )
        meta = result.metadata
        self.assertGreaterEqual(meta["columns"], 2)
        self.assertEqual(meta["items_rendered"], 15)
        self.assertFalse(meta["truncated"])
        # The focus zone on a 3440x1440 canvas is 2880px wide.
        self.assertLessEqual(meta["content_rect"]["width"], 2880 * 0.6)
        self.assertGreaterEqual(meta["safe_area"]["left"], meta["placement"]["focus_band_px"])
        assert_boxes_inside_safe(self, meta)

    def test_long_text_wraps_without_overflow(self):
        long_text = (
            "Build a calm, reliable daily reminder system that handles long "
            "goals gracefully across desktop resolutions and keeps every word "
            "readable without colliding with panels, docks, or icons"
        )
        doc = ContentDocument(
            title="Long goal",
            items=[
                ContentItem("long", "goal", long_text),
                ContentItem("short", "reminder", "Short one"),
            ],
        )
        result = render_document(
            solid_background(800, 450, (42, 56, 80)),
            doc,
            PALETTE,
            CompositionPreferences(preset="editorial"),
            resolution=(1920, 1080),
        )
        meta = result.metadata
        self.assertEqual(meta["items_rendered"], 2)
        long_item = next(item for item in meta["items"] if item["id"] == "long")
        self.assertGreater(long_item["lines"], 1)
        assert_boxes_inside_safe(self, meta)

    def test_extreme_overflow_truncates_and_drops_gracefully(self):
        doc = ContentDocument(
            title="Too much",
            items=[
                ContentItem(
                    f"long-{index}",
                    "goal",
                    "An extremely long goal that will not possibly fit in full " * 6,
                )
                for index in range(12)
            ],
        )
        result = render_document(
            solid_background(320, 180, (30, 40, 60)),
            doc,
            PALETTE,
            CompositionPreferences(preset="minimal"),
            resolution=(320, 180),
        )
        meta = result.metadata
        self.assertTrue(meta["truncated"])
        self.assertLessEqual(meta["items_rendered"], meta["items_total"])
        self.assertGreaterEqual(meta["items_rendered"], 1)
        self.assertTrue(meta["dropped_items"] or any(item["truncated"] for item in meta["items"]))
        assert_boxes_inside_safe(self, meta)

        tiny = render_document(
            solid_background(160, 90, (30, 40, 60)),
            make_document(15),
            PALETTE,
            CompositionPreferences(preset="futuristic"),
            resolution=(160, 90),
        )
        self.assertEqual(tiny.image.size, (160, 90))

    def test_safe_areas_keep_content_clear_of_chrome(self):
        doc = make_document(6)
        for preset, version in itertools.product(
            ("minimal", "futuristic", "photography"), (1, 2)
        ):
            with self.subTest(preset=preset, design_version=version):
                prefs = CompositionPreferences(
                    preset=preset,
                    design_version=version,
                    safe_area={
                        "icons": {"side": "left", "size": 140},
                        "dock": {"side": "bottom", "size": 80},
                        "panel": {"side": "top", "size": 48},
                    },
                )
                result = render_document(
                    solid_background(640, 360, (40, 54, 78)),
                    doc,
                    PALETTE,
                    prefs,
                    resolution=(1920, 1080),
                )
                meta = result.metadata
                if version == 1:
                    safe = resolve_safe_area(prefs.safe_area, 1920, 1080)
                    self.assertEqual(meta["safe_area"], safe.to_dict())
                else:
                    # Adaptive margins sit inside the canvas edges, then zones apply.
                    self.assertGreaterEqual(meta["safe_area"]["top"], 48 + 1080 * 0.05)
                self.assertGreaterEqual(meta["safe_area"]["left"], 140)
                self.assertLessEqual(meta["safe_area"]["bottom"], 1080 - 80)
                self.assertLessEqual(meta["safe_area"]["top"], 1080)
                self.assertLessEqual(meta["safe_area"]["right"], 1920)
                # top panel reduces usable height from the top edge.
                self.assertGreater(meta["safe_area"]["top"], 48)
                assert_boxes_inside_safe(self, meta)

    def test_typography_controls_scale_alignment_spacing_and_title(self):
        doc = make_document(3)
        background = solid_background(1280, 720, (40, 55, 75))
        base = render_document(
            background, doc, PALETTE, CompositionPreferences(preset="minimal")
        )
        scaled = render_document(
            background,
            doc,
            PALETTE,
            CompositionPreferences(
                preset="minimal",
                typography=TypographyPreferences(body_scale=1.4),
            ),
        )
        self.assertGreater(
            scaled.metadata["font_sizes"]["body"], base.metadata["font_sizes"]["body"]
        )

        left = base.metadata["items"][0]["box"]["left"]
        right = render_document(
            background,
            doc,
            PALETTE,
            CompositionPreferences(
                preset="minimal",
                typography=TypographyPreferences(alignment="right"),
            ),
        )
        center = render_document(
            background,
            doc,
            PALETTE,
            CompositionPreferences(
                preset="minimal",
                typography=TypographyPreferences(alignment="center"),
            ),
        )
        self.assertGreater(right.metadata["items"][0]["box"]["left"], left)
        self.assertGreater(center.metadata["items"][0]["box"]["left"], left)
        self.assertEqual(right.metadata["typography"]["alignment"], "right")

        spaced = render_document(
            background,
            doc,
            PALETTE,
            CompositionPreferences(
                preset="minimal",
                typography=TypographyPreferences(letter_spacing=0.1),
            ),
        )
        self.assertNotEqual(spaced.image.tobytes(), base.image.tobytes())

        taller = render_document(
            background,
            doc,
            PALETTE,
            CompositionPreferences(
                preset="minimal",
                typography=TypographyPreferences(line_height=1.8),
            ),
        )
        self.assertGreater(
            taller.metadata["items"][0]["box"]["height"],
            base.metadata["items"][0]["box"]["height"],
        )

        no_title = render_document(
            background,
            doc,
            PALETTE,
            CompositionPreferences(preset="minimal", show_title=False),
        )
        self.assertIsNone(no_title.metadata["title_box"])
        self.assertIsNotNone(base.metadata["title_box"])
        self.assertNotEqual(no_title.image.tobytes(), base.image.tobytes())

        balanced = render_document(
            background,
            doc,
            PALETTE,
            CompositionPreferences(
                preset="minimal",
                typography=TypographyPreferences(wrap="balanced"),
            ),
        )
        self.assertEqual(balanced.metadata["typography"]["wrap"], "balanced")

    def test_done_items_and_max_items_preferences(self):
        doc = ContentDocument(
            title="Mixed",
            items=[
                ContentItem("a", "goal", "Active"),
                ContentItem("b", "goal", "Finished", done=True),
                ContentItem("c", "reminder", "Third"),
            ],
        )
        background = solid_background(1280, 720, (40, 55, 75))
        default = render_document(background, doc, PALETTE, CompositionPreferences())
        self.assertEqual(default.metadata["items_total"], 2)
        self.assertEqual([item["id"] for item in default.metadata["items"]], ["a", "c"])
        self.assertFalse(any(item["done"] for item in default.metadata["items"]))

        with_done = render_document(
            background,
            doc,
            PALETTE,
            CompositionPreferences(include_done=True),
        )
        self.assertEqual(with_done.metadata["items_total"], 3)
        self.assertTrue(any(item["done"] for item in with_done.metadata["items"]))
        self.assertNotEqual(with_done.image.tobytes(), default.image.tobytes())

        limited = render_document(
            background,
            doc,
            PALETTE,
            CompositionPreferences(include_done=True, max_items=1),
        )
        self.assertEqual(limited.metadata["items_total"], 1)
        self.assertEqual(limited.metadata["items"][0]["id"], "a")

    def test_unicode_text_renders_through_fallback(self):
        doc = ContentDocument(
            title="Multilingual focus",
            items=[
                ContentItem("cjk", "goal", "完成第三阶段的排版引擎并检查中文换行效果"),
                ContentItem("arabic", "reminder", "مرحبا، تذكر مراجعة الأهداف اليومية"),
                ContentItem("devanagari", "intention", "Focus on नियोजन and ship 🎯 quality"),
                ContentItem("cyrillic", "goal", "Очень длинная цель для проверки переноса строк"),
            ],
        )
        result = render_document(
            solid_background(1280, 720, (48, 62, 88)),
            doc,
            PALETTE,
            CompositionPreferences(preset="minimal"),
        )
        meta = result.metadata
        self.assertTrue(meta["fallback_used"])
        self.assertGreater(len(meta["fonts_used"]), 2)
        self.assertTrue(any("DroidSansFallbackFull" in name or "CJK" in name for name in meta["fonts_used"]))
        self.assertEqual(meta["items_rendered"], 4)
        assert_boxes_inside_safe(self, meta)

    def test_rendering_is_deterministic(self):
        doc = make_document(15, title="Weekly focus")
        background = solid_background(640, 360, (52, 70, 96))
        prefs = CompositionPreferences(
            preset="futuristic",
            typography=TypographyPreferences(alignment="center", wrap="balanced"),
            safe_area={"dock": 40},
            contrast=ContrastPreferences(min_ratio=5.0),
        )
        first = render_document(background, doc, PALETTE, prefs)
        second = render_document(background, doc, PALETTE, prefs)
        self.assertEqual(first.image.tobytes(), second.image.tobytes())
        self.assertEqual(first.metadata, second.metadata)
        changed_text = make_document(15, title="Weekly focus", text="Different text entirely")
        third = render_document(background, changed_text, PALETTE, prefs)
        self.assertNotEqual(first.image.tobytes(), third.image.tobytes())


class TestPipelineCompositionPhase3(unittest.TestCase):
    def _config(self, **extra):
        cfg = {
            "theme": "minimal",
            "layout": "minimal",
            "seed": 42,
            "resolution": {"width": 640, "height": 360},
            "palette_provider": "system_theme",
            "image_provider": "mesh",
            "quote_provider": "csv",
            "color_mode": "balanced",
        }
        cfg.update(extra)
        return cfg

    def test_pipeline_uses_engine_with_content_and_composition_config(self):
        with isolated_xdg() as (_, values):
            cfg = self._config(
                content={"sources": [{"provider": "local_json", "enabled": True}]},
                composition={
                    "preset": "editorial",
                    "include_done": False,
                    "safe_area": {"icons": {"side": "left", "size": 70}, "dock": 30},
                    "typography": {"scale": 1.05},
                    "contrast": {"min_ratio": 5.0},
                },
            )
            write_config(values, cfg)
            content_path = Path(values["CONTENT_PATH"])
            content_path.parent.mkdir(parents=True, exist_ok=True)
            content_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "title": "Goals",
                        "items": [
                            {"id": "a", "type": "goal", "text": "Ship composition"},
                            {"id": "b", "type": "reminder", "text": "Call Alex"},
                            {"id": "c", "type": "goal", "text": "Done item", "done": True},
                        ],
                    }
                )
            )
            service = WallpaperService()
            first = service.generate(preview=False, log=False)
            self.assertEqual(first.preset, "editorial")
            self.assertEqual(first.layout, "minimal")
            self.assertEqual(first.quote, "Ship composition\nCall Alex")
            self.assertEqual(first.content_providers, ["local_json"])
            self.assertEqual(first.composition["preset"], "editorial")
            self.assertEqual(first.composition["items_rendered"], 2)
            self.assertGreaterEqual(first.composition["safe_area"]["left"], 70)
            self.assertEqual(first.composition["contrast"]["min_ratio"], 5.0)
            self.assertGreaterEqual(first.composition["contrast"]["ratio"], 5.0 - 0.001)
            self.assertEqual(first.composition["items"][0]["text"], "Ship composition")
            json.dumps(first.to_dict())
            with Image.open(first.path) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertEqual(image.size, (640, 360))
            with open(first.path, "rb") as handle:
                first_bytes = handle.read()
            second = service.generate(preview=False, log=False)
            with open(second.path, "rb") as handle:
                second_bytes = handle.read()
            self.assertEqual(first_bytes, second_bytes)

    def test_legacy_quote_pipeline_still_renders_without_title(self):
        with isolated_xdg() as (_, values):
            write_config(values, self._config())
            result = WallpaperService().generate(preview=False, log=False)
            self.assertEqual(result.preset, "minimal")
            self.assertEqual(result.composition["items_total"], 1)
            self.assertEqual(result.composition["items_rendered"], 1)
            self.assertIsNone(result.composition["title_box"])
            self.assertEqual(result.content_providers, [])
            self.assertTrue(os.path.isfile(result.path))


if __name__ == "__main__":
    unittest.main()
