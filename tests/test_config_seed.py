import os
import unittest
from unittest import mock

import src.config as config
import src.seed as seed
from tests.helpers import isolated_xdg, write_config


class TestConfigCharacterization(unittest.TestCase):
    def test_load_config_missing_file_returns_fallback_defaults(self):
        with isolated_xdg() as (_, values):
            cfg = config.load_config()
            self.assertEqual(
                cfg,
                {
                    "theme": "minimal",
                    "layout": "minimal",
                    "seed": "auto",
                    "resolution": {"width": 1920, "height": 1080},
                    "palette_provider": "system_theme",
                    "image_provider": "mesh",
                    "quote_provider": "csv",
                    "ai": {"backend": "openrouter"},
                },
            )
            # Calling load_config creates the XDG directories as a side effect.
            self.assertTrue(os.path.isdir(values["CONFIG_DIR"]))
            self.assertTrue(os.path.isdir(values["THEMES_DIR"]))
            self.assertTrue(os.path.isdir(values["HISTORY_DIR"]))
            for category in ("images", "palettes", "quotes"):
                self.assertTrue(os.path.isdir(os.path.join(values["PROVIDERS_DIR"], category)))

    def test_load_config_reads_existing_json(self):
        with isolated_xdg() as (_, values):
            expected = {"theme": "stoic", "seed": 123, "resolution": {"width": 800, "height": 600}}
            write_config(values, expected)
            self.assertEqual(config.load_config(), expected)

    def test_load_config_invalid_json_returns_empty_dict(self):
        with isolated_xdg() as (_, values):
            path = write_config(values, {})
            path.write_text("{not valid json")
            self.assertEqual(config.load_config(), {})

    def test_update_config_sets_top_level_key_and_preserves_rest(self):
        with isolated_xdg() as (_, values):
            write_config(values, {"theme": "stoic", "noise": {"opacity": 0.3}})
            self.assertTrue(config.update_config("seed", "random"))
            self.assertEqual(
                config.load_config(),
                {"theme": "stoic", "noise": {"opacity": 0.3}, "seed": "random"},
            )

    def test_update_config_on_missing_file_starts_from_fallback_defaults(self):
        with isolated_xdg():
            self.assertTrue(config.update_config("theme", "terminal"))
            cfg = config.load_config()
            self.assertEqual(cfg["theme"], "terminal")
            self.assertEqual(cfg["image_provider"], "mesh")
            self.assertEqual(cfg["ai"], {"backend": "openrouter"})


class TestSeedCharacterization(unittest.TestCase):
    def test_auto_seed_is_derived_from_date_and_theme(self):
        class FixedDate(seed.date):
            @classmethod
            def today(cls):
                return cls(2026, 1, 2)

        with mock.patch.object(seed, "date", FixedDate):
            expected = int(
                __import__("hashlib").sha1(b"2026-01-02-stoic").hexdigest(), 16
            )
            self.assertEqual(seed.generate_daily_seed("stoic", "auto"), expected)
            self.assertEqual(seed.generate_daily_seed("stoic", "AUTO"), expected)
            self.assertNotEqual(
                seed.generate_daily_seed("stoic", "auto"),
                seed.generate_daily_seed("minimal", "auto"),
            )

    def test_explicit_int_and_invalid_seed(self):
        self.assertEqual(seed.generate_daily_seed("stoic", 42), 42)
        self.assertEqual(seed.generate_daily_seed("stoic", "42"), 42)
        class FixedDate(seed.date):
            @classmethod
            def today(cls):
                return cls(2026, 1, 2)

        with mock.patch.object(seed, "date", FixedDate):
            self.assertEqual(
                seed.generate_daily_seed("stoic", "not-a-number"),
                seed.generate_daily_seed("stoic", "auto"),
            )

    def test_random_seed_is_an_integer_in_range(self):
        value = seed.generate_daily_seed("stoic", "random")
        self.assertIsInstance(value, int)
        self.assertGreaterEqual(value, 1)
        self.assertLessEqual(value, 10**16)

    def test_get_seed_info_variants(self):
        class FixedDate(seed.date):
            @classmethod
            def today(cls):
                return cls(2026, 1, 2)

        with mock.patch.object(seed, "date", FixedDate):
            auto = seed.get_seed_info("stoic", "auto")
            self.assertEqual(auto["derived"], "2026-01-02 + stoic")
            explicit = seed.get_seed_info("stoic", 7)
            self.assertEqual(explicit["seed"], 7)
            self.assertEqual(explicit["derived"], "config.json (explicit)")
            random_info = seed.get_seed_info("stoic", "random")
            self.assertEqual(random_info["derived"], "Pseudo-Random Number Generator (PRNG)")
            self.assertIsInstance(random_info["seed"], int)

    def test_derive_seed_deterministic_and_label_dependent(self):
        self.assertEqual(seed.derive_seed(123, "color"), seed.derive_seed(123, "color"))
        self.assertNotEqual(seed.derive_seed(123, "color"), seed.derive_seed(123, "pattern"))
        self.assertNotEqual(seed.derive_seed(123, "color"), seed.derive_seed(124, "color"))
        self.assertIsInstance(seed.derive_seed(123, "color"), int)


if __name__ == "__main__":
    unittest.main()
