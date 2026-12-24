import io
import unittest
from contextlib import redirect_stdout

from PIL import Image

from src.layouts import get_layout
from src.layouts.centered import CenteredLayout
from src.layouts.minimal import MinimalLayout
from src.renderer import (
    apply_grain,
    apply_overlay,
    apply_vignette,
    clean_text,
    load_font,
    wrap_text,
)


class TestRendererHelpersCharacterization(unittest.TestCase):
    def test_clean_text_removes_markdown_and_outer_quotes(self):
        self.assertEqual(clean_text('  "**Focus** _daily_"  '), "Focus daily")
        self.assertEqual(clean_text("'A __bold__ claim'"), "A bold claim")
        self.assertEqual(clean_text("plain text"), "plain text")

    def test_load_font_returns_usable_font_with_missing_path(self):
        font = load_font("/definitely/not/a/font.ttf", 20)
        self.assertTrue(hasattr(font, "getlength"))
        self.assertGreater(font.getlength("Test"), 0)

    def test_wrap_text_breaks_by_estimated_character_width(self):
        font = load_font(None, 10)
        lines = wrap_text("one two three four five six seven eight nine ten", font, 100)
        # avg char width = size * 0.5 = 5 -> 20 chars per line
        self.assertGreater(len(lines), 1)
        for line in lines:
            self.assertLessEqual(len(line), 20)
        self.assertEqual(" ".join(lines), "one two three four five six seven eight nine ten")

    def test_apply_overlay_composites_semi_transparent_color(self):
        img = Image.new("RGB", (4, 4), (255, 255, 255))
        out = apply_overlay(img, color=(0, 0, 0, 128))
        self.assertEqual(out.size, (4, 4))
        self.assertEqual(out.mode, "RGB")
        r, g, b = out.getpixel((0, 0))
        self.assertTrue(120 <= r <= 135, r)
        self.assertEqual((r, g, b), out.getpixel((3, 3)))

    def test_apply_grain_is_deterministic_and_adds_texture(self):
        img = Image.new("RGB", (64, 64), (128, 128, 128))
        first = apply_grain(img, seed=5, strength=8)
        second = apply_grain(img, seed=5, strength=8)
        self.assertEqual(first.size, img.size)
        self.assertEqual(first.mode, "RGB")
        self.assertEqual(first.tobytes(), second.tobytes())
        self.assertNotEqual(first.tobytes(), img.tobytes())

    def test_apply_vignette_darkens_corners_more_than_center(self):
        img = Image.new("RGB", (64, 36), (200, 200, 200))
        out = apply_vignette(img, strength=0.5)
        self.assertEqual(out.size, img.size)
        self.assertEqual(out.mode, "RGB")
        self.assertEqual(out.tobytes(), apply_vignette(img, strength=0.5).tobytes())
        center = sum(out.getpixel((32, 18)))
        corner = sum(out.getpixel((0, 0)))
        self.assertLess(corner, center)


class TestLayoutsCharacterization(unittest.TestCase):
    def _compose(self, layout_cls, quote="Focus on one thing at a time.", resolution=(640, 360)):
        background = Image.new("RGB", (200, 100), (40, 80, 120))
        palette = {"text_color": (255, 255, 255), "shadow_color": (0, 0, 0, 150)}
        return layout_cls({}).compose(background, quote, palette, resolution)

    def test_layouts_respect_target_resolution_and_are_deterministic(self):
        for layout_cls in (MinimalLayout, CenteredLayout):
            with self.subTest(layout=layout_cls.__name__):
                first = self._compose(layout_cls)
                second = self._compose(layout_cls)
                self.assertEqual(first.size, (640, 360))
                self.assertEqual(first.mode, "RGB")
                self.assertEqual(first.tobytes(), second.tobytes())

    def test_layout_output_differs_with_quote(self):
        for layout_cls in (MinimalLayout, CenteredLayout):
            with self.subTest(layout=layout_cls.__name__):
                a = self._compose(layout_cls, quote="First quote")
                b = self._compose(layout_cls, quote="Completely different words")
                self.assertNotEqual(a.tobytes(), b.tobytes())

    def test_minimal_and_centered_produce_different_compositions(self):
        minimal = self._compose(MinimalLayout)
        centered = self._compose(CenteredLayout)
        self.assertNotEqual(minimal.tobytes(), centered.tobytes())

    def test_get_layout_known_and_fallback(self):
        self.assertIsInstance(get_layout("minimal", {}), MinimalLayout)
        self.assertIsInstance(get_layout("centered", {}), CenteredLayout)

        buf = io.StringIO()
        with redirect_stdout(buf):
            layout = get_layout("does_not_exist", {})
        self.assertIsInstance(layout, MinimalLayout)
        self.assertIn("does_not_exist", buf.getvalue())
        self.assertIn("minimal", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
