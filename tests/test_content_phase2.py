import io
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from src.composition.preferences import (
    CompositionPreferences,
    ContentSourcePreference,
)
from src.content import (
    BUILTIN_CONTENT_TYPES,
    CONTENT_VERSION,
    ContentDocument,
    ContentError,
    ContentItem,
    ContentQuery,
    ContentRequest,
    ContentService,
    LocalJsonContentProvider,
    LocalJsonContentStore,
    auto_register_content_providers,
    filter_document,
    get_content_provider,
    list_content_providers,
    register_content_provider,
    starter_goals_document,
)
from src.content.models import parse_bool
from src.content import registry as content_registry
from src.providers.quotes.csv_prov import CsvQuoteProvider
from src.services.wallpaper_service import WallpaperService
from tests.helpers import isolated_xdg, write_config

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = str(REPO_ROOT / "src" / "cli.py")

BASE_CONFIG = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 42,
    "resolution": {"width": 160, "height": 90},
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "color_mode": "balanced",
}


def write_content(path, document):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(document, ContentDocument):
        document = document.to_dict()
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


class TestContentModels(unittest.TestCase):
    def test_generic_types_roundtrip_without_presentation_fields(self):
        document = ContentDocument(
            title="Mix",
            items=[
                ContentItem("g1", "goal", "Ship the content layer"),
                ContentItem("r1", "reminder", "Call home", done=True),
                ContentItem("i1", "intention", "Be present"),
                ContentItem("q1", "quote", "Make it simple"),
                ContentItem("c1", "custom", "Anything goes"),
                ContentItem("x1", "MY-TYPE", "Custom type normalized"),
            ],
        )
        data = document.to_dict()
        self.assertEqual(data["version"], CONTENT_VERSION)
        self.assertEqual(
            [item["type"] for item in data["items"]],
            ["goal", "reminder", "intention", "quote", "custom", "my-type"],
        )
        self.assertEqual(data["items"][1]["done"], True)

        allowed_item_keys = {"id", "type", "text", "done", "source"}
        forbidden_keys = {
            "layout",
            "theme",
            "font",
            "font_size",
            "color",
            "position",
            "opacity",
            "width",
            "height",
        }
        self.assertEqual(set(data.keys()), {"version", "title", "items"})
        for item in data["items"]:
            self.assertTrue(set(item.keys()) <= allowed_item_keys)
            self.assertFalse(set(item.keys()) & forbidden_keys)

        roundtrip = ContentDocument.from_dict(json.loads(json.dumps(data)))
        self.assertEqual(roundtrip.to_dict(), data)
        self.assertIn("goal", BUILTIN_CONTENT_TYPES)

    def test_done_flag_parsing_validation_and_duplicate_ids(self):
        self.assertFalse(ContentItem("a", "goal", "Text", done="false").done)
        self.assertTrue(ContentItem("a", "goal", "Text", done="yes").done)
        self.assertTrue(parse_bool("on"))
        with self.assertRaises(ContentError):
            ContentItem("a", "goal", "Text", done="maybe")

        generated = ContentItem("", "goal", "Text")
        self.assertTrue(generated.id)
        with self.assertRaises(ContentError):
            ContentItem("a", "goal", "   ")
        with self.assertRaises(ContentError):
            ContentItem("a", "", "Text")

        with self.assertRaises(ContentError):
            ContentDocument.from_dict(
                {
                    "version": 1,
                    "items": [
                        {"id": "same", "type": "goal", "text": "One"},
                        {"id": "same", "type": "goal", "text": "Two"},
                    ],
                }
            )
        with self.assertRaises(ContentError):
            ContentDocument.from_dict({"version": CONTENT_VERSION + 1, "items": []})
        with self.assertRaises(ContentError):
            ContentDocument.from_dict({"version": 1, "items": "nope"})

    def test_starter_document_and_query_filtering(self):
        starter = starter_goals_document()
        self.assertEqual(starter.title, "My Goals")
        self.assertTrue(starter.items)
        self.assertTrue(all(item.type == "goal" for item in starter.items))
        self.assertTrue(all(not item.done for item in starter.items))

        document = ContentDocument(
            items=[
                ContentItem("a", "goal", "Open goal"),
                ContentItem("b", "reminder", "Done reminder", done=True),
                ContentItem("c", "goal", "Done goal", done=True),
                ContentItem("d", "quote", "A quote"),
            ]
        )
        filtered = filter_document(
            document, ContentQuery(types="goal", include_done=False, limit=1)
        )
        self.assertEqual([item.id for item in filtered.items], ["a"])
        self.assertEqual(
            filter_document(document, ContentQuery(limit=0)).items, []
        )
        self.assertEqual(document.get("a").text, "Open goal")
        filtered.items[0].text = "Changed copy"
        self.assertEqual(document.get("a").text, "Open goal")

    def test_document_add_remove_and_grouping(self):
        document = ContentDocument(items=[ContentItem("a", "goal", "One")])
        with self.assertRaises(ContentError):
            document.add(ContentItem("a", "goal", "Duplicate"))
        document.add(ContentItem("b", "reminder", "Two"))
        self.assertEqual(
            [item.id for item in document.items_of_type("GOAL")], ["a"]
        )
        self.assertEqual(set(document.grouped()), {"goal", "reminder"})
        removed = document.remove("b")
        self.assertEqual(removed.id, "b")
        with self.assertRaises(ContentError):
            document.remove("missing")


class TestLocalJsonContentStore(unittest.TestCase):
    def test_missing_file_returns_starter_in_memory_until_initialized(self):
        with isolated_xdg() as (_, values):
            store = LocalJsonContentStore()
            self.assertFalse(store.exists())
            document = store.load()
            self.assertEqual(document.to_dict(), starter_goals_document().to_dict())
            self.assertFalse(os.path.exists(values["CONTENT_PATH"]))

            initialized = store.ensure_initialized()
            self.assertTrue(os.path.isfile(values["CONTENT_PATH"]))
            raw = read_json(values["CONTENT_PATH"])
            self.assertEqual(raw["version"], CONTENT_VERSION)
            self.assertEqual(raw["title"], "My Goals")
            self.assertEqual(raw, initialized.to_dict())

    def test_crud_roundtrip_persists_versioned_json_under_lock(self):
        with isolated_xdg() as (_, values):
            store = LocalJsonContentStore()
            added = store.add_item("Ship Phase 2", type="reminder", id="ship")
            self.assertEqual(added.id, "ship")
            stored = read_json(values["CONTENT_PATH"])
            self.assertEqual(stored["version"], CONTENT_VERSION)
            ids = [item["id"] for item in stored["items"]]
            self.assertIn("ship", ids)

            updated = store.update_item(
                "ship", text="Ship content layer", type="goal", done="true"
            )
            self.assertEqual(updated.text, "Ship content layer")
            self.assertEqual(updated.type, "goal")
            self.assertTrue(updated.done)
            self.assertTrue(store.get_item("ship").done)

            undone = store.set_done("ship", False)
            self.assertFalse(undone.done)

            with self.assertRaises(ContentError):
                store.add_item("Duplicate", id="ship")
            with self.assertRaises(ContentError):
                store.update_item("missing", text="Nope")
            with self.assertRaises(ContentError):
                store.update_item("ship", text="   ")
            with self.assertRaises(ContentError):
                store.update_item("ship", done="not-a-bool")
            with self.assertRaises(ContentError):
                store.remove_item("missing")

            removed = store.remove_item("ship")
            self.assertEqual(removed.id, "ship")
            self.assertNotIn("ship", [i.id for i in store.load().items])
            leftovers = [
                name for name in os.listdir(os.path.dirname(values["CONTENT_PATH"]))
                if name.startswith(".tmp-")
            ]
            self.assertEqual(leftovers, [])

    def test_invalid_json_raises_content_error(self):
        with isolated_xdg() as (_, values):
            path = Path(values["CONTENT_PATH"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(ContentError):
                LocalJsonContentStore().load()

    def test_provider_fetches_filtered_document_from_custom_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_content(
                Path(tmp) / "goals.json",
                {
                    "version": 1,
                    "title": "Custom",
                    "items": [
                        {"id": "a", "type": "goal", "text": "Active"},
                        {"id": "b", "type": "goal", "text": "Done", "done": True},
                        {"id": "c", "type": "quote", "text": "Quote"},
                    ],
                },
            )
            provider = LocalJsonContentProvider({"file": str(path)})
            self.assertEqual(provider.name(), "local_json")
            document = provider.fetch(
                ContentRequest(query=ContentQuery(types=("goal",), include_done=False))
            )
            self.assertEqual([item.id for item in document.items], ["a"])
            self.assertEqual(document.items[0].source, "local_json")
            self.assertEqual(document.title, "Custom")
            all_items = provider.fetch()
            self.assertEqual(len(all_items.items), 3)
            self.assertTrue(all(item.source == "local_json" for item in all_items.items))


class TestContentRegistryAndComposition(unittest.TestCase):
    def test_builtin_provider_registered_and_unknown_raises(self):
        auto_register_content_providers()
        providers = list_content_providers()
        self.assertIn("local_json", providers)
        self.assertEqual(providers["local_json"]["origin"], "builtin")
        self.assertIsInstance(
            get_content_provider("local_json"), LocalJsonContentProvider
        )
        with self.assertRaises(ContentError):
            get_content_provider("does_not_exist")

    def test_user_provider_overrides_builtin_precedence(self):
        name = "_test_content_precedence"
        try:
            class BuiltinProvider(LocalJsonContentProvider):
                @classmethod
                def name(cls):
                    return name

            class UserProvider(BuiltinProvider):
                pass

            register_content_provider(BuiltinProvider, origin="builtin")
            register_content_provider(UserProvider, origin="user")
            register_content_provider(BuiltinProvider, origin="builtin")
            meta = content_registry._CONTENT_PROVIDERS[name]
            self.assertIs(meta["class"], UserProvider)
            self.assertEqual(meta["origin"], "user")
        finally:
            content_registry._CONTENT_PROVIDERS.pop(name, None)

    def test_composition_combines_multiple_sources_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = write_content(
                Path(tmp) / "first.json",
                {
                    "version": 1,
                    "title": "First",
                    "items": [
                        {"id": "dup", "type": "goal", "text": "First goal"},
                        {"id": "first-done", "type": "goal", "text": "Done goal", "done": True},
                        {"id": "first-quote", "type": "quote", "text": "First quote"},
                    ],
                },
            )
            second = write_content(
                Path(tmp) / "second.json",
                {
                    "version": 1,
                    "title": "Second",
                    "items": [
                        {"id": "dup", "type": "reminder", "text": "Second reminder"},
                        {"id": "second-2", "type": "goal", "text": "Second goal"},
                    ],
                },
            )
            service = ContentService(config={})
            sources = [
                ContentSourcePreference(
                    provider="local_json",
                    limit=2,
                    types=("goal",),
                    options={"file": str(first)},
                ),
                ContentSourcePreference(
                    provider="local_json",
                    options={"file": str(second)},
                ),
                ContentSourcePreference(
                    provider="local_json",
                    enabled=False,
                    options={"file": str(second)},
                ),
            ]
            document = service.collect(sources, seed=7)
            self.assertEqual(
                [item.text for item in document.items],
                ["First goal", "Second reminder", "Second goal"],
            )
            ids = [item.id for item in document.items]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertEqual(ids[0], "dup")
            self.assertTrue(ids[1].startswith("dup@local_json"))
            self.assertTrue(all(item.source == "local_json" for item in document.items))
            self.assertEqual(document.title, "First")

            # Dict sources are accepted too and disabled sources are skipped.
            document2 = service.get_document(
                [
                    {"provider": "local_json", "options": {"file": str(second)}},
                    {"provider": "local_json", "enabled": False},
                ]
            )
            self.assertEqual(
                [item.text for item in document2.items],
                ["Second reminder", "Second goal"],
            )

    def test_preferences_parse_sources_and_visual_settings(self):
        prefs = CompositionPreferences.from_config(
            {
                "theme": "legacy-theme",
                "layout": "legacy-layout",
                "content": {
                    "sources": [
                        "local_json",
                        {"provider": "local_json", "limit": 2, "types": "goal"},
                        {"provider": "local_json", "enabled": False},
                    ]
                },
                "composition": {
                    "layout": "centered",
                    "theme": "stoic",
                    "include_done": True,
                    "max_items": 5,
                },
            }
        )
        self.assertEqual(len(prefs.sources), 3)
        self.assertEqual(prefs.sources[1].types, ("goal",))
        self.assertEqual([s.provider for s in prefs.enabled_sources], ["local_json", "local_json"])
        self.assertEqual(prefs.layout, "centered")
        self.assertEqual(prefs.theme, "stoic")
        self.assertTrue(prefs.include_done)
        self.assertEqual(prefs.max_items, 5)

        legacy = CompositionPreferences.from_config(
            {"theme": "stoic", "layout": "centered"}
        )
        self.assertFalse(legacy.has_enabled_sources)
        self.assertEqual(legacy.layout, "centered")
        self.assertEqual(legacy.theme, "stoic")

        with self.assertRaises(ContentError):
            ContentSourcePreference(provider="")
        with self.assertRaises(ContentError):
            ContentSourcePreference(provider="local_json", limit=-1)

    def test_service_local_editing_respects_local_json_file_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            custom = Path(tmp) / "custom-content.json"
            service = ContentService(
                config={"content": {"local_json": {"file": str(custom)}}}
            )
            service.add_item("Custom location", id="custom")
            self.assertTrue(custom.is_file())
            self.assertEqual(service.get_item("custom").text, "Custom location")

    def test_service_local_editing_and_errors(self):
        with isolated_xdg() as (_, values):
            service = ContentService(config={})
            self.assertEqual(service.get_document().items, [])
            self.assertFalse(os.path.exists(values["CONTENT_PATH"]))
            items = service.list_items()
            self.assertEqual(len(items), len(starter_goals_document().items))

            added = service.add_item("Review goals", type="intention", id="review")
            self.assertEqual(added.type, "intention")
            self.assertTrue(os.path.isfile(values["CONTENT_PATH"]))
            self.assertEqual(service.get_item("review").text, "Review goals")
            updated = service.update_item("review", text="Review weekly", done=True)
            self.assertEqual(updated.text, "Review weekly")
            self.assertTrue(updated.done)
            active_ids = [
                item.id for item in service.list_items(include_done=False)
            ]
            self.assertNotIn("review", active_ids)
            self.assertIn(
                "review", [item.id for item in service.list_items(include_done=True)]
            )
            self.assertEqual(service.set_done("review", False).done, False)
            self.assertEqual(service.remove_item("review").id, "review")
            self.assertIsNone(service.get_item("review"))
            with self.assertRaises(ContentError):
                service.update_item("review")
            with self.assertRaises(ContentError):
                service.add_item("   ")


class TestPipelineContentIntegration(unittest.TestCase):
    def test_configured_content_sources_drive_wallpaper_text_deterministically(self):
        with isolated_xdg() as (_, values):
            cfg = dict(BASE_CONFIG)
            cfg["content"] = {
                "sources": [{"provider": "local_json", "enabled": True}]
            }
            write_config(values, cfg)
            write_content(
                values["CONTENT_PATH"],
                {
                    "version": 1,
                    "title": "Goals",
                    "items": [
                        {"id": "a", "type": "goal", "text": "Active goal"},
                        {"id": "b", "type": "goal", "text": "Finished goal", "done": True},
                    ],
                },
            )
            service = WallpaperService()
            first = service.generate(preview=False, log=False)
            self.assertEqual(first.quote, "Active goal")
            self.assertEqual(first.content_providers, ["local_json"])
            with open(first.path, "rb") as handle:
                first_bytes = handle.read()
            second = service.generate(preview=False, log=False)
            with open(second.path, "rb") as handle:
                second_bytes = handle.read()
            self.assertEqual(first.path, second.path)
            self.assertEqual(first_bytes, second_bytes)

            # include_done/layout are composition preferences, not content fields.
            cfg["composition"] = {"include_done": True, "layout": "centered"}
            write_config(values, cfg)
            with_done = service.generate(preview=False, log=False)
            self.assertEqual(with_done.quote, "Active goal\nFinished goal")
            self.assertEqual(with_done.layout, "centered")

    def test_existing_config_without_sources_keeps_quote_behavior(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            write_content(
                values["CONTENT_PATH"],
                {
                    "version": 1,
                    "items": [{"id": "a", "type": "goal", "text": "Must be ignored"}],
                },
            )
            result = WallpaperService().generate(preview=False, log=False)
            expected = CsvQuoteProvider({}).generate(42, {}, BASE_CONFIG)
            self.assertEqual(result.quote, expected)
            self.assertEqual(result.content_providers, [])
            self.assertNotIn("Must be ignored", result.quote)

    def test_multiple_sources_combine_and_empty_content_falls_back(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            first = write_content(
                Path(tmp) / "one.json",
                {
                    "version": 1,
                    "items": [{"id": "1", "type": "goal", "text": "First"}],
                },
            )
            second = write_content(
                Path(tmp) / "two.json",
                {
                    "version": 1,
                    "items": [{"id": "2", "type": "reminder", "text": "Second"}],
                },
            )
            cfg = dict(BASE_CONFIG)
            cfg["content"] = {
                "sources": [
                    {"provider": "local_json", "options": {"file": str(first)}},
                    {"provider": "local_json", "options": {"file": str(second)}},
                ]
            }
            write_config(values, cfg)
            result = WallpaperService().generate(preview=False, log=False)
            self.assertEqual(result.quote, "First\nSecond")
            self.assertEqual(result.content_providers, ["local_json", "local_json"])

            empty = write_content(
                Path(tmp) / "empty.json",
                {
                    "version": 1,
                    "items": [
                        {"id": "1", "type": "goal", "text": "Done", "done": True}
                    ],
                },
            )
            cfg["content"] = {
                "sources": [
                    {"provider": "local_json", "options": {"file": str(empty)}}
                ]
            }
            write_config(values, cfg)
            output = io.StringIO()
            with redirect_stdout(output):
                fallback = WallpaperService().generate(preview=False, log=True)
            self.assertEqual(fallback.content_providers, [])
            self.assertEqual(
                fallback.quote, CsvQuoteProvider({}).generate(42, {}, cfg)
            )
            self.assertIn("no visible items", output.getvalue())

    def test_unknown_content_provider_fails_clearly(self):
        with isolated_xdg() as (_, values):
            cfg = dict(BASE_CONFIG)
            cfg["content"] = {"sources": ["missing_provider"]}
            write_config(values, cfg)
            with self.assertRaises(ContentError) as ctx:
                WallpaperService().generate(preview=False, log=False)
            self.assertIn("missing_provider", str(ctx.exception))

    def test_content_text_is_not_passed_to_image_providers(self):
        from PIL import Image
        from src.providers import base as provider_base
        from src.providers.base import ImageProvider, register_provider

        captured = {}

        class RecordingImageProvider(ImageProvider):
            def __init__(self, config):
                self.config = config

            @classmethod
            def name(cls):
                return "_content_privacy_test_image"

            def generate(self, seed, env, theme_hints, width, height):
                captured["env"] = dict(env)
                return Image.new("RGB", (width, height), (10, 20, 30))

        register_provider("image", RecordingImageProvider, origin="builtin")
        try:
            with isolated_xdg() as (_, values):
                cfg = dict(BASE_CONFIG)
                cfg["image_provider"] = RecordingImageProvider.name()
                cfg["content"] = {
                    "sources": [{"provider": "local_json", "enabled": True}]
                }
                write_config(values, cfg)
                write_content(
                    values["CONTENT_PATH"],
                    {
                        "version": 1,
                        "items": [
                            {"id": "secret", "type": "goal", "text": "private goal text"}
                        ],
                    },
                )
                result = WallpaperService().generate(preview=False, log=False)
                self.assertEqual(result.quote, "private goal text")
                self.assertNotIn("quote", captured["env"])
                self.assertNotIn("private goal text", repr(captured["env"]))
        finally:
            provider_base._IMAGE_PROVIDERS.pop(RecordingImageProvider.name(), None)

    def test_config_example_enables_local_json_content(self):
        cfg = read_json(REPO_ROOT / "config.example.json")
        sources = cfg["content"]["sources"]
        self.assertTrue(
            any(
                source.get("provider") == "local_json"
                and source.get("enabled", True)
                for source in sources
            )
        )


class TestContentCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="genwal-content-cli-")
        root = Path(self.tmp.name)
        self.env = os.environ.copy()
        self.env.update(
            {
                "HOME": str(root / "home"),
                "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_DATA_HOME": str(root / "data"),
                "XDG_CACHE_HOME": str(root / "cache"),
                "XDG_STATE_HOME": str(root / "state"),
            }
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args, check=True):
        result = subprocess.run(
            [sys.executable, CLI, *args],
            cwd=str(REPO_ROOT),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if check and result.returncode != 0:
            self.fail(
                f"CLI {' '.join(args)} failed:\nstdout={result.stdout}\nstderr={result.stderr}"
            )
        return result

    def test_local_content_crud_commands(self):
        listing = self._run("content", "list")
        self.assertIn("Choose one meaningful task for today", listing.stdout)
        items = json.loads(self._run("content", "list", "--json").stdout)
        self.assertTrue(items)

        added = json.loads(
            self._run(
                "content", "add", "Ship Phase 2", "--type", "reminder", "--json"
            ).stdout
        )
        self.assertEqual(added["text"], "Ship Phase 2")
        self.assertEqual(added["type"], "reminder")
        self.assertFalse(added["done"])
        item_id = added["id"]

        got = json.loads(self._run("content", "get", item_id, "--json").stdout)
        self.assertEqual(got["id"], item_id)

        updated = json.loads(
            self._run(
                "content", "update", item_id,
                "--text", "Ship content layer", "--done", "--json",
            ).stdout
        )
        self.assertEqual(updated["text"], "Ship content layer")
        self.assertTrue(updated["done"])

        active = json.loads(
            self._run("content", "list", "--active", "--json").stdout
        )
        self.assertNotIn(item_id, [item["id"] for item in active])
        all_items = json.loads(self._run("content", "list", "--json").stdout)
        self.assertIn(item_id, [item["id"] for item in all_items])

        undone = json.loads(
            self._run("content", "done", item_id, "--undo", "--json").stdout
        )
        self.assertFalse(undone["done"])

        removed = json.loads(
            self._run("content", "remove", item_id, "--json").stdout
        )
        self.assertEqual(removed["id"], item_id)
        missing = self._run("content", "get", item_id, check=False)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("not found", missing.stderr)
        self.assertNotIn("Traceback", missing.stderr)

        bad_update = self._run(
            "content", "update", "missing", "--text", "Nope", check=False
        )
        self.assertNotEqual(bad_update.returncode, 0)
        self.assertNotIn("Traceback", bad_update.stderr)

    def test_init_path_providers_and_resolve(self):
        path = self._run("content", "path").stdout.strip()
        self.assertEqual(
            path, str(Path(self.env["XDG_DATA_HOME"]) / "genwal" / "content.json")
        )
        self.assertFalse(os.path.exists(path))
        init_result = self._run("content", "init", "--json")
        self.assertTrue(os.path.isfile(path))
        payload = json.loads(init_result.stdout)
        self.assertEqual(payload["path"], path)
        self.assertEqual(payload["document"]["version"], CONTENT_VERSION)

        providers = self._run("content", "providers")
        self.assertIn("local_json", providers.stdout)
        self.assertIn("builtin", providers.stdout)

        no_sources = self._run("content", "resolve")
        self.assertIn("No content sources configured", no_sources.stdout)
        empty = json.loads(self._run("content", "resolve", "--json").stdout)
        self.assertEqual(empty["items"], [])

        with tempfile.TemporaryDirectory() as tmp:
            first = write_content(
                Path(tmp) / "first.json",
                {
                    "version": 1,
                    "items": [
                        {"id": "a", "type": "goal", "text": "First"},
                        {"id": "b", "type": "goal", "text": "Done", "done": True},
                    ],
                },
            )
            second = write_content(
                Path(tmp) / "second.json",
                {
                    "version": 1,
                    "items": [{"id": "c", "type": "reminder", "text": "Second"}],
                },
            )
            config_dir = Path(self.env["XDG_CONFIG_HOME"]) / "genwal"
            config_dir.mkdir(parents=True, exist_ok=True)
            (config_dir / "config.json").write_text(
                json.dumps(
                    {
                        "content": {
                            "sources": [
                                {"provider": "local_json", "options": {"file": str(first)}},
                                {"provider": "local_json", "options": {"file": str(second)}},
                            ]
                        }
                    }
                )
            )
            resolved = json.loads(
                self._run("content", "resolve", "--json").stdout
            )
            self.assertEqual(
                [item["text"] for item in resolved["items"]],
                ["First", "Second"],
            )
            with_done = json.loads(
                self._run("content", "resolve", "--all", "--json").stdout
            )
            self.assertEqual(
                [item["text"] for item in with_done["items"]],
                ["First", "Done", "Second"],
            )

    def test_enable_updates_config_without_duplicates(self):
        config_dir = Path(self.env["XDG_CONFIG_HOME"]) / "genwal"
        config_dir.mkdir(parents=True, exist_ok=True)
        config_path = config_dir / "config.json"
        config_path.write_text(json.dumps({"theme": "stoic"}))
        result = self._run("content", "enable")
        self.assertIn("Enabled", result.stdout)
        cfg = json.loads(config_path.read_text())
        self.assertEqual(cfg["theme"], "stoic")
        self.assertEqual(
            cfg["content"]["sources"],
            [{"provider": "local_json", "enabled": True}],
        )
        again = self._run("content", "enable")
        self.assertIn("already enabled", again.stdout)
        cfg = json.loads(config_path.read_text())
        self.assertEqual(len(cfg["content"]["sources"]), 1)

        missing = self._run("content", "enable", "missing_provider", check=False)
        self.assertNotEqual(missing.returncode, 0)
        self.assertNotIn("Traceback", missing.stderr)
        cfg = json.loads(config_path.read_text())
        self.assertEqual(len(cfg["content"]["sources"]), 1)


if __name__ == "__main__":
    unittest.main()
