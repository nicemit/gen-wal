import io
import os
import re
import unittest
from contextlib import redirect_stdout
from unittest import mock

from PIL import Image

import src.pipeline as pipeline
from tests.helpers import isolated_xdg, write_config

BASE_CONFIG = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 42,
    "resolution": {"width": 320, "height": 180},
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "color_mode": "balanced",
}


class TestPipelineCharacterization(unittest.TestCase):
    def test_run_generates_jpeg_and_applies_wallpaper(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            with mock.patch.object(pipeline, "set_wallpaper") as set_wall, redirect_stdout(io.StringIO()):
                pipeline.run_pipeline()

            set_wall.assert_called_once()
            out_path = set_wall.call_args.args[0]
            self.assertTrue(os.path.isfile(out_path))
            self.assertEqual(os.path.dirname(out_path), values["HISTORY_DIR"])
            self.assertRegex(
                os.path.basename(out_path),
                r"^\d{4}-\d{2}-\d{2}_minimal_42\.jpg$",
            )
            with Image.open(out_path) as img:
                self.assertEqual(img.format, "JPEG")
                self.assertEqual(img.size, (320, 180))

    def test_run_is_deterministic_for_same_config_and_seed(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            with mock.patch.object(pipeline, "set_wallpaper") as set_wall, redirect_stdout(io.StringIO()):
                pipeline.run_pipeline()
                first_path = set_wall.call_args.args[0]
                with open(first_path, "rb") as f:
                    first_bytes = f.read()

                pipeline.run_pipeline()
                second_path = set_wall.call_args.args[0]
                with open(second_path, "rb") as f:
                    second_bytes = f.read()

            self.assertEqual(first_path, second_path)
            self.assertEqual(first_bytes, second_bytes)

    def test_preview_does_not_apply_wallpaper_and_writes_preview_path(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            out_path = None
            try:
                # Current implementation prints: "💾 Saved to: <path>"
                buf = io.StringIO()
                with mock.patch.object(pipeline, "set_wallpaper") as set_wall, redirect_stdout(buf):
                    pipeline.run_pipeline(preview=True)
                set_wall.assert_not_called()
                match = re.search(r"Saved to: (.+)", buf.getvalue())
                self.assertIsNotNone(match)
                out_path = match.group(1).strip()
                self.assertTrue(out_path.startswith("/tmp/genwal_preview_"))
                self.assertTrue(out_path.endswith("_minimal_42.jpg"))
                self.assertTrue(os.path.isfile(out_path))
                with Image.open(out_path) as img:
                    self.assertEqual(img.size, (320, 180))
            finally:
                if out_path and os.path.exists(out_path):
                    os.remove(out_path)

    def test_ai_providers_fall_back_without_network_when_backend_missing(self):
        with isolated_xdg() as (_, values):
            cfg = dict(BASE_CONFIG)
            cfg["image_provider"] = "ai"
            cfg["quote_provider"] = "ai"
            cfg["ai"] = {"backend": "_missing_backend"}
            write_config(values, cfg)
            output = io.StringIO()
            with mock.patch.object(pipeline, "set_wallpaper") as set_wall, redirect_stdout(output):
                pipeline.run_pipeline(preview=True)
                set_wall.assert_not_called()
            match = re.search(r"Saved to: (.+)", output.getvalue())
            self.assertIsNotNone(match)
            out_path = match.group(1).strip()
            try:
                self.assertTrue(os.path.isfile(out_path))
                self.assertIn("AI image unavailable", output.getvalue())
                self.assertIn("AI quotes skipped: unknown image provider", output.getvalue())
            finally:
                if os.path.exists(out_path):
                    os.remove(out_path)


if __name__ == "__main__":
    unittest.main()
