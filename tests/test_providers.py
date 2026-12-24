import io
import os
import random
import tempfile
import unittest
from contextlib import redirect_stdout

from src.providers import auto_register, get_provider, list_registered_providers
from src.providers import base as provider_base
from src.providers.palettes.system import SystemThemePaletteProvider
from src.providers.quotes.ai_provider import AIQuoteProvider
from src.providers.quotes.csv_prov import CsvQuoteProvider
from tests.helpers import isolated_xdg

PALETTE = {
    "background": "#101010",
    "secondary": "#00ff00",
    "accent": "#ff0000",
    "highlight": "#0000ff",
    "text_color": (255, 255, 255),
    "shadow_color": (0, 0, 0),
}


def _register_dummy(provider_type, name, registry):
    """Register a minimal provider class and return a cleanup callback."""
    class Dummy:
        @classmethod
        def name(cls):
            return name

        def __init__(self, config):
            self.config = config

    provider_base.register_provider(provider_type, Dummy, origin="builtin")

    def cleanup():
        registry.pop(name, None)

    return Dummy, cleanup


class TestProviderRegistryCharacterization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with isolated_xdg():
            auto_register()

    def test_builtin_providers_are_registered(self):
        registered = list_registered_providers()
        self.assertEqual(
            sorted(registered["image"].keys()),
            sorted(["ai", "aurora", "flow", "gradient", "mesh", "noise", "reaction", "ribbons", "voronoi", "waves"]),
        )
        self.assertEqual(sorted(registered["quote"].keys()), ["ai", "csv"])
        self.assertEqual(sorted(registered["palette"].keys()), ["system_theme"])
        # "ai" providers register under their own origin label.
        self.assertEqual(registered["image"]["ai"]["origin"], "ai")
        self.assertEqual(registered["quote"]["ai"]["origin"], "ai")
        self.assertEqual(registered["image"]["mesh"]["origin"], "builtin")

    def test_get_provider_passes_named_config_block(self):
        name = "_test_dummy_image_config"
        cls, cleanup = _register_dummy("image", name, provider_base._IMAGE_PROVIDERS)
        try:
            config = {name: {"width": 10}}
            instance = get_provider("image", name, config)
            self.assertIsInstance(instance, cls)
            self.assertEqual(instance.config, {"width": 10})
            self.assertEqual(get_provider("image", name, {}).config, {})
        finally:
            cleanup()

    def test_get_provider_unknown_name_raises_value_error(self):
        with self.assertRaises(ValueError) as ctx:
            get_provider("quote", "_does_not_exist", {})
        self.assertIn("_does_not_exist", str(ctx.exception))

    def test_user_provider_overrides_builtin_but_not_vice_versa(self):
        registry = provider_base._IMAGE_PROVIDERS
        name = "_test_precedence_provider"
        try:
            class BuiltinOne:
                @classmethod
                def name(cls):
                    return name

                def __init__(self, config):
                    self.config = config

            class UserOne(BuiltinOne):
                pass

            class BuiltinTwo(BuiltinOne):
                pass

            provider_base.register_provider("image", BuiltinOne, origin="builtin")
            self.assertIs(registry[name]["class"], BuiltinOne)

            provider_base.register_provider("image", UserOne, origin="user")
            self.assertIs(registry[name]["class"], UserOne)
            self.assertEqual(registry[name]["origin"], "user")

            # A later builtin registration must not replace the user provider.
            provider_base.register_provider("image", BuiltinTwo, origin="builtin")
            self.assertIs(registry[name]["class"], UserOne)
        finally:
            registry.pop(name, None)


class TestPaletteProviderCharacterization(unittest.TestCase):
    def test_dark_and_light_palette_shapes(self):
        provider = SystemThemePaletteProvider({})

        dark = provider.generate(42, {}, {"palette_hint": "dark"})
        self.assertEqual(dark["text_color"], (240, 240, 240))
        self.assertEqual(dark["shadow_color"], (10, 10, 10))
        self.assertEqual(len(dark["accent_color"]), 3)
        self.assertEqual(dark, provider.generate(42, {}, {"palette_hint": "dark"}))

        # Fullscreen palette keys used by image providers are not produced here;
        # existing pipeline code supplies fallbacks.
        self.assertNotIn("background", dark)
        self.assertNotIn("secondary", dark)
        self.assertNotIn("accent", dark)

        light = provider.generate(1, {}, {"palette_hint": "light"})
        self.assertEqual(light["text_color"], (30, 30, 30))
        self.assertEqual(light["shadow_color"], (255, 255, 255))
        self.assertNotIn("background", light)

    def test_hacker_palette_and_env_fallback(self):
        provider = SystemThemePaletteProvider({})
        hacker = provider.generate(1, {}, {"palette_hint": "hacker"})
        self.assertEqual(hacker["text_color"], (0, 255, 0))
        self.assertEqual(hacker["shadow_color"], (0, 50, 0))
        self.assertEqual(hacker["accent_color"], (0, 200, 0))

        # Without a hint, the system theme reported in env is used.
        dark_env = provider.generate(1, {"system_theme": "dark"}, {})
        light_env = provider.generate(1, {"system_theme": "light"}, {})
        self.assertEqual(dark_env["text_color"], (240, 240, 240))
        self.assertEqual(light_env["text_color"], (30, 30, 30))


class TestCsvQuoteProviderCharacterization(unittest.TestCase):
    def test_reads_csv_file_and_selects_deterministically(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "quotes.csv")
            with open(path, "w") as f:
                f.write("First quote\nSecond quote\nThird quote\n")
            provider = CsvQuoteProvider({"file": path})
            expected_pool = ["First quote", "Second quote", "Third quote"]
            for seed_value in (0, 1, 2, 42):
                self.assertEqual(
                    provider.generate(seed_value, {}, {}),
                    random.Random(seed_value).choice(expected_pool),
                )

    def test_missing_file_uses_builtin_fallback_list(self):
        with isolated_xdg():
            provider = CsvQuoteProvider({})
            quote = provider.generate(7, {}, {})
            self.assertIsInstance(quote, str)
            self.assertTrue(quote.strip())
            self.assertEqual(quote, provider.generate(7, {}, {}))

    def test_default_path_under_xdg_data_home(self):
        with isolated_xdg() as (_, values):
            quotes_file = os.path.join(values["XDG_DATA_HOME"], "genwal", "quotes.csv")
            os.makedirs(os.path.dirname(quotes_file), exist_ok=True)
            with open(quotes_file, "w") as f:
                f.write("From XDG data dir\n")
            provider = CsvQuoteProvider({})
            self.assertEqual(provider.generate(5, {}, {}), "From XDG data dir")


class TestAiFallbacksCharacterization(unittest.TestCase):
    def test_ai_image_provider_falls_back_to_mesh_when_backend_missing(self):
        with isolated_xdg():
            auto_register()
            provider = get_provider("image", "ai", {"ai": {"backend": "_missing_backend"}})
            with redirect_stdout(io.StringIO()):
                img = provider.generate(3, {"palette": PALETTE, "quote": "q"}, {}, 160, 90)
            self.assertEqual(img.size, (160, 90))
            self.assertEqual(img.mode, "RGB")

    def test_ai_quote_provider_falls_back_to_csv_when_backend_missing(self):
        with isolated_xdg():
            auto_register()
            provider = AIQuoteProvider({"backend": "_missing_backend"})
            with redirect_stdout(io.StringIO()):
                quote = provider.generate(3, {}, {"quote_style": "stoic"})
            self.assertIsInstance(quote, str)
            self.assertTrue(quote.strip())


class TestProceduralImageProvidersCharacterization(unittest.TestCase):
    def setUp(self):
        with isolated_xdg():
            auto_register()

    def test_all_procedural_providers_are_deterministic_and_resolution_aware(self):
        with isolated_xdg():
            for name in ["mesh", "gradient", "noise", "flow", "voronoi", "aurora", "waves", "ribbons", "reaction"]:
                with self.subTest(provider=name):
                    provider = get_provider("image", name, {})
                    kwargs = dict(seed=7, env={"palette": PALETTE}, theme_hints={}, width=160, height=90)
                    first = provider.generate(**kwargs)
                    second = provider.generate(**kwargs)
                    self.assertEqual(first.size, (160, 90))
                    self.assertEqual(first.mode, "RGB")
                    self.assertEqual(first.tobytes(), second.tobytes())


if __name__ == "__main__":
    unittest.main()
