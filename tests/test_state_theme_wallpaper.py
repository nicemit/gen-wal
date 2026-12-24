import io
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

import src.history as history
import src.themes as themes
import src.wallpaper as wallpaper
import src.config as config
from tests.helpers import isolated_xdg, write_config


class TestHistoryCharacterization(unittest.TestCase):
    def test_get_history_sorts_newest_first(self):
        with isolated_xdg() as (_, values):
            hist_dir = values["HISTORY_DIR"]
            os.makedirs(hist_dir, exist_ok=True)
            old = os.path.join(hist_dir, "old.jpg")
            new = os.path.join(hist_dir, "new.jpg")
            open(old, "wb").close()
            open(new, "wb").close()
            os.utime(old, (1000, 1000))
            os.utime(new, (2000, 2000))
            self.assertEqual(history.get_history(), [new, old])

    def test_list_history_prints_entries_or_empty_message(self):
        with isolated_xdg() as (_, values):
            buf = io.StringIO()
            with redirect_stdout(buf):
                history.list_history()
            self.assertIn("No generation history found", buf.getvalue())

            hist_dir = values["HISTORY_DIR"]
            os.makedirs(hist_dir, exist_ok=True)
            path = os.path.join(hist_dir, "one.jpg")
            open(path, "wb").close()
            buf = io.StringIO()
            with redirect_stdout(buf):
                history.list_history()
            self.assertIn("[0] one.jpg", buf.getvalue())

    def test_apply_history_sets_wallpaper_and_rejects_bad_index(self):
        with isolated_xdg() as (_, values):
            hist_dir = values["HISTORY_DIR"]
            os.makedirs(hist_dir, exist_ok=True)
            path = os.path.join(hist_dir, "one.jpg")
            open(path, "wb").close()
            with mock.patch.object(history, "set_wallpaper") as set_wall, redirect_stdout(io.StringIO()):
                self.assertTrue(history.apply_history(0))
                set_wall.assert_called_once_with(path)
                self.assertFalse(history.apply_history(5))
                self.assertEqual(set_wall.call_count, 1)


class TestThemeCharacterization(unittest.TestCase):
    def test_load_theme_parses_yaml_frontmatter_and_body(self):
        with isolated_xdg():
            hints, body = themes.load_theme("stoic")
            self.assertEqual(hints["layout_hint"], "centered")
            self.assertEqual(hints["palette_hint"], "dark")
            self.assertEqual(hints["quote_style"], "stoic")
            self.assertIn("Stoic", body)
            self.assertNotIn("---", body)

    def test_user_theme_overrides_default(self):
        with isolated_xdg() as (_, values):
            os.makedirs(values["THEMES_DIR"], exist_ok=True)
            with open(os.path.join(values["THEMES_DIR"], "minimal.md"), "w") as f:
                f.write("---\nlayout_hint: centered\npalette_hint: light\n---\n\nCustom minimal body\n")
            hints, body = themes.load_theme("minimal")
            self.assertEqual(hints, {"layout_hint": "centered", "palette_hint": "light"})
            self.assertEqual(body, "Custom minimal body")

    def test_use_theme_merges_hints_into_config_and_preserves_keys(self):
        with isolated_xdg() as (_, values):
            write_config(values, {"image_provider": "mesh", "theme": "minimal"})
            with redirect_stdout(io.StringIO()):
                self.assertTrue(themes.use_theme("stoic"))
            cfg = config.load_config()
            self.assertEqual(cfg["theme"], "stoic")
            self.assertEqual(cfg["layout_hint"], "centered")
            self.assertEqual(cfg["palette_hint"], "dark")
            self.assertEqual(cfg["quote_style"], "stoic")
            self.assertIn("Stoic", cfg["description"])
            self.assertEqual(cfg["image_provider"], "mesh")

    def test_use_unknown_theme_returns_false_without_writing(self):
        with isolated_xdg():
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertFalse(themes.use_theme("nope"))
            self.assertIn("not found", buf.getvalue())

    def test_list_themes_includes_defaults(self):
        with isolated_xdg():
            buf = io.StringIO()
            with redirect_stdout(buf):
                names = themes.list_themes()
            for name in ("minimal", "stoic", "terminal"):
                self.assertIn(name, names)
                self.assertIn(name, buf.getvalue())


class TestWallpaperCharacterization(unittest.TestCase):
    def test_unknown_desktop_is_unsupported_noop(self):
        with isolated_xdg(), \
             mock.patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "UnknownDE"}), \
             mock.patch.object(wallpaper.subprocess, "run") as run:
            buf = io.StringIO()
            with redirect_stdout(buf):
                wallpaper.set_wallpaper("/tmp/example.jpg")
            run.assert_not_called()
            self.assertIn("not fully supported", buf.getvalue())

    def test_gnome_backend_calls_gsettings(self):
        target = "/tmp/gen-wal-test-wallpaper.jpg"
        uri = f"file://{os.path.abspath(target)}"
        with isolated_xdg(), \
             mock.patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "GNOME"}), \
             mock.patch.object(wallpaper.subprocess, "run") as run, \
             mock.patch.object(wallpaper.subprocess, "check_output", return_value="'file:///other.jpg'"):
            with redirect_stdout(io.StringIO()):
                wallpaper.set_wallpaper(target)
        calls = [call.args[0] for call in run.call_args_list]
        self.assertIn(["gsettings", "set", "org.gnome.desktop.background", "picture-options", "zoom"], calls)
        self.assertIn(["gsettings", "set", "org.gnome.desktop.background", "picture-uri", uri], calls)
        self.assertIn(["gsettings", "set", "org.gnome.desktop.background", "picture-uri-dark", uri], calls)


if __name__ == "__main__":
    unittest.main()
