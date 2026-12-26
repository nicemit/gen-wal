"""Image-provider selection and credentials: one config file, no environment."""
import asyncio
import contextlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

from PIL import Image

from src import ai_setup
from src.ai_setup import (
    ai_status,
    configure_interactive,
    mask_secrets,
    missing_key_reason,
    print_status,
    provider_config,
    remove_key,
    resolve_api_key,
    run_ai_command,
    set_key,
    set_provider,
)
from src.backgrounds import BackgroundError
from src.providers.images.ai import openrouter, pollinations
from src.services.wallpaper_service import WallpaperService
from tests.fakes import FakeBackend
from tests.helpers import isolated_xdg, write_config

try:  # optional dependency
    import mcp.server.mcpserver  # noqa: F401

    MCP_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised on base installs
    MCP_AVAILABLE = False

ROOT = Path(__file__).resolve().parent.parent
OR_KEY = "sk-or-v1-test-openrouter-0001"
POLL_KEY = "pk-test-pollinations-0002"
ENV_KEYS = {
    "OPENROUTER_API_KEY": "sk-or-from-environment",
    "POLLINATIONS_API_KEY": "pk-from-environment",
    "OPENAI_API_KEY": "sk-from-environment",
    "GENWAL_IMAGE_PROVIDER": "pollinations",
}
BASE = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 7,
    "resolution": {"width": 480, "height": 270},
    "palette_provider": "system_theme",
    "quote_provider": "csv",
    "color_mode": "balanced",
}


def fresh_config():
    cfg = json.loads((ROOT / "config.example.json").read_text())
    cfg.update(BASE)
    cfg["content"] = {"sources": []}
    return cfg


def read(values):
    return json.loads(Path(values["CONFIG_PATH"]).read_text())


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, prompt, seed, config, width, height):
        self.calls.append({"prompt": prompt, "config": dict(config)})
        return Image.new("RGB", (1024, 576), (30, 70, 60))


class TestConfigurationModel(unittest.TestCase):
    def test_fresh_install_defaults_to_openrouter(self):
        with isolated_xdg() as (_, values):
            write_config(values, fresh_config())
            status = ai_status(read(values))
            self.assertEqual(status["active_provider"], "openrouter")
            self.assertEqual(status["image_generation"], "ai")
            self.assertFalse(status["api_key_set"])
            self.assertTrue(status["fallback"]["active"])
            self.assertIn("genwal ai key set --provider openrouter", status["problems"][0])
            names = [p["name"] for p in status["providers"]]
            self.assertEqual(names[:2], ["openrouter", "pollinations"])
            self.assertIn("local", names)

    def test_keys_are_kept_per_provider_and_survive_switching(self):
        with isolated_xdg() as (_, values):
            write_config(values, fresh_config())
            set_key("openrouter", OR_KEY)
            set_key("pollinations", POLL_KEY)
            set_provider("pollinations")
            set_provider("local")
            status = set_provider("openrouter")
            saved = read(values)
            self.assertEqual(saved["ai"]["providers"]["openrouter"]["api_key"], OR_KEY)
            self.assertEqual(saved["ai"]["providers"]["pollinations"]["api_key"], POLL_KEY)
            self.assertEqual(status["active_provider"], "openrouter")
            self.assertTrue(status["api_key_set"])

            set_key("openrouter", "sk-or-v1-updated-0003")
            self.assertEqual(read(values)["ai"]["providers"]["openrouter"]["api_key"], "sk-or-v1-updated-0003")

    def test_removing_a_key_never_switches_provider(self):
        with isolated_xdg() as (_, values):
            write_config(values, fresh_config())
            set_key("openrouter", OR_KEY)
            set_key("pollinations", POLL_KEY)
            status, removed = remove_key("openrouter")
            self.assertTrue(removed)
            self.assertEqual(status["active_provider"], "openrouter")
            self.assertTrue(status["problems"])
            self.assertEqual(read(values)["ai"]["providers"]["pollinations"]["api_key"], POLL_KEY)
            _, removed_again = remove_key("openrouter")
            self.assertFalse(removed_again)

    def test_invalid_keys_and_providers_are_rejected_without_writing(self):
        with isolated_xdg() as (_, values):
            write_config(values, fresh_config())
            before = Path(values["CONFIG_PATH"]).read_text()
            for bad in ("", "   ", "has space inside", "YOUR_OPENROUTER_API_KEY", "x" * 600):
                with self.assertRaises(ValueError) as ctx:
                    set_key("openrouter", bad)
                if bad.strip():
                    self.assertNotIn(bad.strip(), str(ctx.exception))
            with self.assertRaises(ValueError):
                set_key("ollama", OR_KEY)
            with self.assertRaises(ValueError):
                set_provider("midjourney")
            self.assertEqual(Path(values["CONFIG_PATH"]).read_text(), before)

    def test_config_permissions_are_private(self):
        with isolated_xdg() as (_, values):
            path = write_config(values, fresh_config())
            path.chmod(0o644)
            path.parent.chmod(0o755)
            set_key("openrouter", OR_KEY)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)

    def test_upgrade_reads_legacy_flat_keys_and_migrates_on_write(self):
        legacy = dict(
            BASE,
            image_provider="ai",
            composition={"preset": "editorial"},
            ai={
                "backend": "openrouter",
                "api_key": OR_KEY,
                "model": "text/model",
                "image_model": "custom/image",
                "__api_key_note__": "or set OPENROUTER_API_KEY",
            },
        )
        with isolated_xdg() as (_, values):
            write_config(values, legacy)
            status = ai_status(read(values))
            self.assertTrue(status["api_key_set"])
            self.assertEqual(status["image_model"], "custom/image")
            self.assertEqual(provider_config(read(values)["ai"])["api_key"], OR_KEY)
            self.assertEqual(resolve_api_key(read(values)["ai"], "pollinations"), "")

            set_provider("pollinations")
            saved = read(values)
            self.assertEqual(saved["composition"], {"preset": "editorial"})
            self.assertNotIn("api_key", saved["ai"])
            self.assertNotIn("__api_key_note__", saved["ai"])
            self.assertEqual(
                saved["ai"]["providers"]["openrouter"],
                {"api_key": OR_KEY, "model": "text/model", "image_model": "custom/image"},
            )
            pollinations_settings = provider_config(saved["ai"])
            self.assertNotIn("api_key", pollinations_settings)
            self.assertEqual(pollinations_settings["image_model"], "flux")

    def test_environment_variables_are_never_used(self):
        with isolated_xdg() as (_, values), mock.patch.dict(os.environ, ENV_KEYS):
            write_config(values, fresh_config())
            ai = read(values)["ai"]
            for name in ("openrouter", "pollinations", "openai"):
                self.assertEqual(resolve_api_key(ai, name), "")
            self.assertTrue(missing_key_reason(ai, "openrouter"))
            self.assertTrue(missing_key_reason(ai, "openai"))
            self.assertEqual(ai_status(read(values))["active_provider"], "openrouter")
            self.assertEqual(pollinations.request_details({}, 1920, 1080)["tier"], "free")
            with self.assertRaises(ValueError):
                openrouter._headers({})

    def test_no_provider_code_reads_api_key_environment_variables(self):
        pattern = re.compile(r"environ[^\n]*(API_KEY|_KEY\b|PROVIDER|BACKEND)|getenv\(")
        for path in (ROOT / "src").rglob("*.py"):
            text = path.read_text()
            self.assertIsNone(pattern.search(text), path)
            self.assertNotIn("OPENROUTER_API_KEY", text, path)
            self.assertNotIn("POLLINATIONS_API_KEY", text, path)


class TestCredentialCommands(unittest.TestCase):
    def run_cli(self, values, *args, stdin=None):
        env = dict(os.environ, **ENV_KEYS)
        for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
            env[name] = values[name]
        return subprocess.run(
            [sys.executable, "src/cli.py", *args],
            input=stdin, capture_output=True, text=True, cwd=ROOT, env=env, timeout=120,
        )

    def test_key_set_prompts_without_echo_and_never_prints_the_key(self):
        with isolated_xdg() as (_, values):
            write_config(values, fresh_config())
            out = io.StringIO()
            with mock.patch.object(ai_setup, "terminal_available", return_value=True), mock.patch(
                "getpass.getpass", return_value=POLL_KEY
            ) as prompt, contextlib.redirect_stdout(out):
                code = run_ai_command(
                    Namespace(ai_command="key", key_command="set", provider="pollinations", stdin=False)
                )
            self.assertEqual(code, 0)
            prompt.assert_called_once()
            self.assertIn("input hidden", prompt.call_args.args[0])
            self.assertNotIn(POLL_KEY, out.getvalue())
            self.assertEqual(read(values)["ai"]["providers"]["pollinations"]["api_key"], POLL_KEY)

    def test_key_set_without_a_terminal_requires_stdin(self):
        with isolated_xdg() as (_, values):
            write_config(values, fresh_config())
            err = io.StringIO()
            with mock.patch.object(ai_setup, "terminal_available", return_value=False), contextlib.redirect_stderr(err):
                code = run_ai_command(
                    Namespace(ai_command="key", key_command="set", provider="openrouter", stdin=False)
                )
            self.assertEqual(code, 1)
            self.assertIn("--stdin", err.getvalue())

    def test_interactive_configure(self):
        with isolated_xdg() as (_, values):
            write_config(values, fresh_config())
            answers = iter(["9", "2"])
            with contextlib.redirect_stdout(io.StringIO()) as out:
                status = configure_interactive(
                    input_fn=lambda prompt: next(answers), secret_fn=lambda prompt: POLL_KEY
                )
            self.assertEqual(status["active_provider"], "pollinations")
            self.assertTrue(status["api_key_set"])
            self.assertIn("Please enter a number", out.getvalue())
            self.assertNotIn(POLL_KEY, out.getvalue())

            with contextlib.redirect_stdout(io.StringIO()) as out:
                status = configure_interactive(
                    input_fn=lambda prompt: "1", secret_fn=lambda prompt: ""
                )
            self.assertEqual(status["active_provider"], "openrouter")
            self.assertIn("genwal ai key set --provider openrouter", out.getvalue())
            self.assertEqual(read(values)["ai"]["providers"]["pollinations"]["api_key"], POLL_KEY)

            with contextlib.redirect_stdout(io.StringIO()):
                status = configure_interactive(input_fn=lambda prompt: "3", secret_fn=lambda p: "unused")
            self.assertEqual((status["active_provider"], read(values)["image_provider"]), ("local", "mesh"))

    def test_cli_status_and_config_never_show_keys(self):
        with isolated_xdg() as (_, values):
            write_config(values, fresh_config())
            stored = self.run_cli(values, "ai", "key", "set", "--provider", "openrouter", "--stdin", stdin=OR_KEY + "\n")
            self.assertEqual(stored.returncode, 0, stored.stderr)
            outputs = [
                stored,
                self.run_cli(values, "ai", "status"),
                self.run_cli(values, "ai", "status", "--json"),
                self.run_cli(values, "ai", "status", "--short"),
                self.run_cli(values, "config", "get"),
                self.run_cli(values, "config", "get", "ai"),
                self.run_cli(values, "ai", "provider", "pollinations"),
                self.run_cli(values, "ai", "provider"),
            ]
            for result in outputs:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn(OR_KEY, result.stdout + result.stderr)
                self.assertNotIn("from-environment", result.stdout + result.stderr)
            status = json.loads(outputs[2].stdout)
            self.assertTrue(status["api_key_set"])
            self.assertIn("<hidden>", outputs[5].stdout)
            self.assertIn("Pollinations", outputs[7].stdout)

            refused = self.run_cli(values, "config", "set", "ai.providers.openrouter.api_key", "sk-typed")
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("genwal ai key set", refused.stderr)
            self.assertEqual(read(values)["ai"]["providers"]["openrouter"]["api_key"], OR_KEY)

            removed = self.run_cli(values, "ai", "key", "remove", "--provider", "openrouter")
            self.assertEqual(removed.returncode, 0, removed.stderr)
            self.assertEqual(read(values)["ai"]["backend"], "pollinations")

    def test_print_status_and_masking(self):
        with isolated_xdg() as (_, values):
            write_config(values, fresh_config())
            set_key("openrouter", OR_KEY)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                print_status(ai_status(read(values)))
            self.assertNotIn(OR_KEY, out.getvalue())
            self.assertIn("API key set", out.getvalue())
            self.assertNotIn(OR_KEY, json.dumps(mask_secrets(read(values))))


class TestProviderInteroperability(unittest.TestCase):
    def service(self, values, cfg):
        write_config(values, cfg)
        return WallpaperService(backend=FakeBackend())

    def configured(self):
        cfg = fresh_config()
        cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
        cfg["ai"]["providers"]["pollinations"]["api_key"] = POLL_KEY
        return cfg

    def test_same_request_works_with_either_adapter(self):
        request = {
            "transient_content": {"title": "Week", "items": ["Renew the passport before May"]},
            "background": {"kind": "generated", "prompt": "misty fjord at blue hour"},
            "resolution": (960, 540),
        }
        with isolated_xdg() as (_, values):
            service = self.service(values, self.configured())
            backends = {}
            for provider, module in (("openrouter", openrouter), ("pollinations", pollinations)):
                set_provider(provider)
                recorder = Recorder()
                with mock.patch.object(module, "generate_image", recorder):
                    result = service.create_wallpaper(**request)
                entry = service.get_wallpaper(result.wallpaper_id)
                backends[provider] = (recorder, entry)
            for provider, (recorder, entry) in backends.items():
                self.assertEqual(len(recorder.calls), 1)
                self.assertEqual(entry["background"]["generation"]["backend"], provider)
                self.assertNotIn("passport", recorder.calls[0]["prompt"].lower())
                self.assertEqual(entry["background"]["provider"], "ai")
            self.assertEqual(backends["openrouter"][0].calls[0]["config"]["api_key"], OR_KEY)
            self.assertEqual(backends["pollinations"][0].calls[0]["config"]["api_key"], POLL_KEY)
            self.assertEqual(backends["pollinations"][1]["background"]["generation"]["tier"], "api_key")

    def test_one_providers_key_is_never_sent_to_another(self):
        cfg = fresh_config()
        cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
        with isolated_xdg() as (_, values):
            service = self.service(values, cfg)
            recorder = Recorder()
            with mock.patch.object(pollinations, "generate_image", recorder):
                result = service.create_wallpaper(
                    transient_content={"items": ["x"]},
                    background={"kind": "generated", "prompt": "dunes", "backend": "pollinations"},
                    resolution=(640, 360),
                )
            self.assertNotIn("api_key", recorder.calls[0]["config"])
            generation = service.get_wallpaper(result.wallpaper_id)["background"]["generation"]
            self.assertEqual(generation["tier"], "free")
            self.assertIn("watermark", generation["limitations"])

    def test_explicit_failures_name_the_provider_and_hide_the_key(self):
        with isolated_xdg() as (_, values):
            service = self.service(values, self.configured())
            set_provider("pollinations")
            error = RuntimeError(f"HTTP 401: bad token {POLL_KEY}")
            with mock.patch.object(pollinations, "generate_image", side_effect=error):
                with self.assertRaises(BackgroundError) as ctx:
                    service.create_wallpaper(
                        transient_content={"items": ["x"]},
                        background={"kind": "generated", "prompt": "forest"},
                        resolution=(640, 360),
                    )
            self.assertEqual(ctx.exception.code, "image_generation_failed")
            self.assertEqual(ctx.exception.details["provider"], "pollinations")
            self.assertNotIn(POLL_KEY, ctx.exception.message)
            self.assertIn("HTTP 401", ctx.exception.message)

    def test_unattended_runs_fall_back_locally_and_record_it(self):
        with isolated_xdg() as (_, values):
            service = self.service(values, fresh_config())
            with mock.patch("requests.post", side_effect=AssertionError("network")), contextlib.redirect_stdout(
                io.StringIO()
            ) as out:
                result = service.create_wallpaper(transient_content={"items": ["x"]})
            background = service.get_wallpaper(result.wallpaper_id)["background"]
            self.assertEqual(background["provider"], "mesh")
            self.assertEqual(background["requested_provider"], "ai")
            fallback = background["generation"]["fallback"]
            self.assertEqual(fallback["code"], "image_provider_unavailable")
            self.assertIn("genwal ai key set --provider openrouter", fallback["reason"])
            self.assertIn("AI image unavailable", out.getvalue())

            with self.assertRaises(BackgroundError) as ctx:
                service.create_wallpaper(
                    transient_content={"items": ["x"]},
                    background={"kind": "generated", "prompt": "forest"},
                )
            self.assertEqual(ctx.exception.code, "image_provider_unavailable")

    def test_local_provider_needs_no_credentials(self):
        with isolated_xdg() as (_, values):
            service = self.service(values, fresh_config())
            set_provider("local")
            with mock.patch("requests.post", side_effect=AssertionError("network")), mock.patch(
                "requests.get", side_effect=AssertionError("network")
            ):
                result = service.create_wallpaper(transient_content={"items": ["x"]})
            background = service.get_wallpaper(result.wallpaper_id)["background"]
            self.assertEqual(background["provider"], "mesh")
            self.assertNotIn("generation", background)

    def test_quotes_with_an_image_only_provider_are_reported(self):
        with isolated_xdg() as (_, values):
            cfg = fresh_config()
            cfg["quote_provider"] = "ai"
            cfg["ai"]["backend"] = "pollinations"
            write_config(values, cfg)
            status = ai_status(read(values))
            self.assertTrue(any("cannot generate quotes" in p for p in status["problems"]))
            self.assertTrue(status["notes"])


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


OPENROUTER_CATALOG = {"data": [
    {"id": "acme/wide-4k", "name": "Acme Wide", "architecture": {"input_modalities": ["text", "image"]},
     "supported_parameters": {"aspect_ratio": {"values": ["16:9", "21:9"]}, "resolution": {"values": ["1K", "4K"]}}},
    {"id": "acme/standard", "name": "Acme Standard", "architecture": {"input_modalities": ["text"]},
     "supported_parameters": {"aspect_ratio": {"values": ["1:1", "16:9"]}}},
    {"id": "acme/remove-background", "architecture": {"input_modalities": ["image"]},
     "supported_parameters": {"aspect_ratio": {"values": ["16:9"]}}},
    {"id": "acme/panorama", "architecture": {"input_modalities": ["text"]}, "supported_parameters": {}},
]}
POLLINATIONS_CATALOG = [
    {"name": "bfl/flux.1-schnell", "title": "FLUX Schnell", "aliases": ["flux"], "output_modalities": ["image"]},
    {"name": "acme/paid-image", "title": "Paid", "paid_only": True, "output_modalities": ["image"]},
    {"name": "acme/video", "output_modalities": ["video", "audio"]},
    {"name": "community/someone/model", "community": True, "output_modalities": ["image"]},
    {"name": "acme/hidden", "output_modalities": ["image"], "health": {"listed": False}},
]
CATALOGS = {
    "openrouter": [{"id": "acme/wide-4k", "aliases": []}, {"id": "acme/standard", "aliases": []}],
    "pollinations": [{"id": "bfl/flux.1-schnell", "aliases": ["flux"]}],
}
TEXT_CATALOGS = {
    "openrouter": [{"id": "acme/writer:free", "aliases": [], "free": True}, {"id": "acme/poet", "aliases": []}],
}


def ai_cli(*argv):
    import argparse

    parser = argparse.ArgumentParser()
    ai_setup.add_ai_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["ai", *argv])
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = run_ai_command(args)
    return code, out.getvalue(), err.getvalue()


class TestModelSelection(unittest.TestCase):
    def catalogs(self):
        return mock.patch.object(
            ai_setup,
            "list_models",
            side_effect=lambda provider, kind="image": (CATALOGS if kind == "image" else TEXT_CATALOGS).get(provider),
        )

    def test_catalogs_keep_only_usable_image_models(self):
        with mock.patch.object(openrouter.requests, "get", return_value=FakeResponse(OPENROUTER_CATALOG)):
            models = {m["id"]: m for m in openrouter.list_image_models()}
        self.assertEqual(set(models), {"acme/wide-4k", "acme/standard"})
        self.assertTrue(models["acme/wide-4k"]["ultrawide"])
        self.assertEqual(models["acme/wide-4k"]["max_resolution"], "4K")
        self.assertFalse(models["acme/standard"]["ultrawide"])

        with mock.patch.object(pollinations.requests, "get", return_value=FakeResponse(POLLINATIONS_CATALOG)):
            models = {m["id"]: m for m in pollinations.list_image_models()}
        self.assertEqual(set(models), {"bfl/flux.1-schnell", "acme/paid-image"})
        self.assertEqual(models["bfl/flux.1-schnell"]["aliases"], ["flux"])
        self.assertTrue(models["acme/paid-image"]["key_required"])

    def test_set_model_is_checked_stored_per_provider_and_keeps_keys(self):
        with isolated_xdg() as (_, values), self.catalogs():
            cfg = fresh_config()
            cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
            write_config(values, cfg)

            ai_setup.set_model("openrouter", "acme/wide-4k")
            ai_setup.set_model("pollinations", "flux")
            saved = read(values)["ai"]["providers"]
            self.assertEqual(saved["openrouter"]["image_model"], "acme/wide-4k")
            self.assertEqual(saved["openrouter"]["api_key"], OR_KEY)
            self.assertEqual(saved["pollinations"]["image_model"], "flux")
            self.assertEqual(ai_status(read(values))["image_model"], "acme/wide-4k")

            with self.assertRaisesRegex(ValueError, "Did you mean: acme/wide-4k"):
                ai_setup.set_model("openrouter", "acme/wide-4")
            with self.assertRaisesRegex(ValueError, "spaces"):
                ai_setup.set_model("openrouter", "two words")
            self.assertEqual(read(values)["ai"]["providers"]["openrouter"]["image_model"], "acme/wide-4k")

            ai_setup.set_model("openrouter", "private/fine-tune", check=False)
            self.assertEqual(read(values)["ai"]["providers"]["openrouter"]["image_model"], "private/fine-tune")
            ai_setup.set_model("openrouter", None)
            self.assertEqual(
                read(values)["ai"]["providers"]["openrouter"]["image_model"], openrouter.DEFAULT_IMAGE_MODEL
            )
            self.assertEqual(read(values)["ai"]["providers"]["openrouter"]["api_key"], OR_KEY)

    def test_unreachable_catalog_saves_with_a_note_and_other_adapters_use_their_field(self):
        with isolated_xdg() as (_, values):
            write_config(values, fresh_config())
            with mock.patch.object(ai_setup, "list_models", side_effect=OSError("offline")):
                _, note = ai_setup.set_model("openrouter", "acme/anything")
            self.assertIn("saved without checking", note)
            self.assertEqual(read(values)["ai"]["providers"]["openrouter"]["image_model"], "acme/anything")

            _, note = ai_setup.set_model("openai", "gpt-image-1")
            self.assertEqual(note, "")
            self.assertEqual(read(values)["ai"]["providers"]["openai"], {"model": "gpt-image-1"})

    def test_selected_model_reaches_the_adapter_and_the_catalog_entry(self):
        with isolated_xdg() as (_, values), self.catalogs():
            cfg = fresh_config()
            cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
            write_config(values, cfg)
            ai_setup.set_model("openrouter", "acme/standard")
            recorder = Recorder()
            service = WallpaperService(backend=FakeBackend())
            with mock.patch.object(openrouter, "generate_image", recorder):
                result = service.create_wallpaper(
                    transient_content={"items": ["Stretch"]},
                    background={"kind": "generated", "prompt": "quiet harbour"},
                    resolution=(480, 270),
                )
            self.assertEqual(recorder.calls[0]["config"]["image_model"], "acme/standard")
            generation = service.get_wallpaper(result.wallpaper_id)["background"]["generation"]
            self.assertEqual(generation["model"], "acme/standard")
            self.assertEqual(
                service.get_wallpaper(result.wallpaper_id)["background"]["label"], "OpenRouter · acme/standard"
            )

    def test_cli_lists_marks_and_sets_models_without_showing_keys(self):
        with isolated_xdg() as (_, values):
            cfg = fresh_config()
            cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
            cfg["ai"]["providers"]["openrouter"]["image_model"] = "acme/wide-4k"
            write_config(values, cfg)
            with mock.patch.object(openrouter.requests, "get", return_value=FakeResponse(OPENROUTER_CATALOG)):
                code, out, _ = ai_cli("model", "--list")
                self.assertEqual(code, 0)
                self.assertRegex(out, r"\*\s+acme/wide-4k\s+21:9\s+up to 4K")
                self.assertNotIn("remove-background", out)
                self.assertNotIn(OR_KEY, out)

                code, out, _ = ai_cli("model", "acme/standard")
                self.assertEqual(code, 0)
                self.assertIn("OpenRouter image model: acme/standard", out)
                code, _, err = ai_cli("model", "acme/nope")
                self.assertEqual(code, 1)
                self.assertIn("--force", err)
            code, out, _ = ai_cli("model")
            self.assertIn("Image model : acme/standard", out)
            self.assertIn(f"Text model  : {openrouter.DEFAULT_TEXT_MODEL} (for AI quotes)", out)
            code, _, err = ai_cli("model", "acme/standard", "--list")
            self.assertEqual(code, 1)


class TestModelVisibility(unittest.TestCase):
    def test_sources_name_the_provider_and_each_model(self):
        cfg = fresh_config()
        cfg["image_provider"] = "ai"
        self.assertEqual(
            ai_setup.image_source(cfg), f"OpenRouter · {openrouter.DEFAULT_IMAGE_MODEL}"
        )
        self.assertEqual(ai_setup.quote_source(cfg), "bundled quote list (csv)")
        cfg["quote_provider"] = "ai"
        self.assertEqual(ai_setup.quote_source(cfg), f"OpenRouter · {openrouter.DEFAULT_TEXT_MODEL}")

        cfg["ai"]["backend"] = "pollinations"
        self.assertEqual(ai_setup.image_source(cfg), "Pollinations · flux")
        self.assertEqual(ai_setup.quote_source(cfg), "bundled quote list (Pollinations cannot write quotes)")

        cfg["image_provider"] = "waves"
        self.assertEqual(ai_setup.image_source(cfg), "local procedural backgrounds (waves)")

        ai = {"backend": "openai", "providers": {}}
        self.assertEqual(ai_setup.provider_models(ai, "openai"), {"image": "dall-e-3", "text": "gpt-4o-mini"})
        ai["providers"]["openai_compatible"] = {"model": "my-local"}
        self.assertEqual(
            ai_setup.provider_models(ai, "openai_compatible"), {"image": "my-local", "text": "my-local"}
        )
        ai["providers"]["openai_compatible"]["text_model"] = "my-writer"
        self.assertEqual(ai_setup.provider_models(ai, "openai_compatible")["text"], "my-writer")
        self.assertEqual(ai_setup.provider_models(ai, "pollinations")["text"], "")

    def test_providers_list_puts_ai_services_with_the_other_providers(self):
        from src.providers import auto_register, list_registered_providers

        auto_register()
        cfg = fresh_config()
        cfg["image_provider"] = "ai"
        cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ai_setup.print_provider_overview(cfg, list_registered_providers())
        text = out.getvalue()
        self.assertRegex(text, r"\*\s+openrouter\s+OpenRouter\s+key set")
        self.assertIn(f"image {openrouter.DEFAULT_IMAGE_MODEL} · text {openrouter.DEFAULT_TEXT_MODEL}", text)
        self.assertRegex(text, r"\n\s{5}mesh\n")
        self.assertRegex(text, rf"\n\s{{5}}ai\s+OpenRouter · {re.escape(openrouter.DEFAULT_TEXT_MODEL)}")
        self.assertNotIn(OR_KEY, text)

        cfg["image_provider"] = "waves"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ai_setup.print_provider_overview(cfg, list_registered_providers())
        self.assertRegex(out.getvalue(), r"\*\s+waves\n")
        self.assertNotRegex(out.getvalue(), r"\*\s+openrouter")

    def test_generation_lists_every_provider_and_accepts_an_ai_service_name(self):
        with isolated_xdg() as (_, values):
            cfg = fresh_config()
            cfg["image_provider"] = "ai"
            cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
            write_config(values, cfg)
            service = WallpaperService(backend=FakeBackend())
            out = io.StringIO()
            with mock.patch.object(pollinations, "generate_image", Recorder()), contextlib.redirect_stdout(out):
                result = service.generate(preview=True, overrides={"image_provider": "pollinations"})
            text = out.getvalue()
            self.assertIn("Image   : Pollinations · flux", text)
            self.assertIn("Text    : none (Pollinations has no text model)", text)
            self.assertIn("Quotes  : bundled quote list (csv)", text)
            self.assertIn("Palette : system_theme", text)
            self.assertIn("Generating Image (Pollinations · flux)", text)
            background = service.get_wallpaper(result.wallpaper_id)["background"]
            self.assertEqual(background["generation"]["backend"], "pollinations")
            self.assertEqual(read(values)["ai"]["backend"], "openrouter")

    def test_naming_an_ai_service_for_one_run_never_hands_it_another_providers_key(self):
        legacy = {"image_provider": "pollinations", "ai": {"backend": "openrouter", "api_key": OR_KEY}}
        cfg = ai_setup.apply_image_choice(legacy)
        self.assertEqual((cfg["image_provider"], cfg["ai"]["backend"]), ("ai", "pollinations"))
        self.assertEqual(resolve_api_key(cfg["ai"], "pollinations"), "")
        self.assertEqual(resolve_api_key(cfg["ai"], "openrouter"), OR_KEY)
        self.assertEqual(ai_setup.apply_image_choice({"image_provider": "local"})["image_provider"], "mesh")

    def test_openai_writes_quotes_with_its_text_model_not_the_image_model(self):
        from src.providers.images.ai import openai

        calls = []
        with mock.patch.object(openai, "compat_generate_text", lambda p, s, c: calls.append(c["model"]) or "ok"):
            openai.generate_text("q", 1, {"api_key": "sk-test-openai-0003", "model": "gpt-image-1"})
            openai.generate_text("q", 1, {"api_key": "sk-test-openai-0003", "text_model": "gpt-4.1"})
        self.assertEqual(calls, ["gpt-4o-mini", "gpt-4.1"])

    def test_status_lists_image_and_text_models_without_keys(self):
        with isolated_xdg() as (_, values):
            cfg = fresh_config()
            cfg["image_provider"] = "ai"
            cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
            write_config(values, cfg)
            status = ai_status(read(values))
            self.assertEqual(status["image_model"], openrouter.DEFAULT_IMAGE_MODEL)
            self.assertEqual(status["text_model"], openrouter.DEFAULT_TEXT_MODEL)
            openai_entry = next(p for p in status["providers"] if p["name"] == "openai")
            self.assertEqual(openai_entry["text_model"], "gpt-4o-mini")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                print_status(status)
            text = out.getvalue()
            self.assertIn(f"Images           : OpenRouter · {openrouter.DEFAULT_IMAGE_MODEL}", text)
            self.assertIn("Quotes           : bundled quote list (csv)", text)
            self.assertIn(f"image {openrouter.DEFAULT_IMAGE_MODEL} · text {openrouter.DEFAULT_TEXT_MODEL}", text)
            self.assertNotIn(OR_KEY, text)

    def test_text_model_is_set_listed_and_reset_separately(self):
        with isolated_xdg() as (_, values):
            cfg = fresh_config()
            cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
            write_config(values, cfg)
            with mock.patch.object(
                ai_setup, "list_models",
                side_effect=lambda provider, kind="image": (CATALOGS if kind == "image" else TEXT_CATALOGS).get(provider),
            ):
                code, out, _ = ai_cli("model", "acme/poet", "--text")
                self.assertEqual(code, 0, out)
                self.assertIn("OpenRouter text model: acme/poet", out)
                code, _, err = ai_cli("model", "acme/wide-4k", "--text")
                self.assertEqual(code, 1)
                self.assertIn("--list --text", err)
            saved = read(values)["ai"]["providers"]["openrouter"]
            self.assertEqual(saved["model"], "acme/poet")
            self.assertEqual(saved["image_model"], openrouter.DEFAULT_IMAGE_MODEL)
            self.assertEqual(saved["api_key"], OR_KEY)

            code, out, _ = ai_cli("model", "--text")
            self.assertEqual(out.strip(), "OpenRouter text model: acme/poet")
            ai_cli("model", "--text", "--reset")
            self.assertEqual(read(values)["ai"]["providers"]["openrouter"]["model"], openrouter.DEFAULT_TEXT_MODEL)

            with mock.patch.object(ai_setup, "list_models", return_value=TEXT_CATALOGS["openrouter"]):
                code, out, _ = ai_cli("model", "--list", "--text")
            self.assertRegex(out, r"acme/writer:free\s+free")

            code, _, err = ai_cli("model", "x", "--text", "--provider", "pollinations")
            self.assertEqual(code, 1)
            self.assertIn("does not use a text model", err)


@unittest.skipUnless(MCP_AVAILABLE, "optional mcp>=2,<3 dependency is not installed")
class TestMcpUsesTheSameConfiguration(unittest.TestCase):

    def call(self, server, name, arguments=None):
        result = asyncio.run(server.call_tool(name, arguments or {}))
        if result.structured_content is not None:
            return result.structured_content
        return json.loads(next(c.text for c in result.content if c.type == "text"))

    def test_text_to_image_prompt_is_sent_and_recorded_through_mcp(self):
        from src.mcp_server.server import create_server

        with isolated_xdg() as (_, values):
            cfg = fresh_config()
            cfg["image_provider"] = "ai"
            cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
            write_config(values, cfg)
            server = create_server(wallpaper_service=WallpaperService(backend=FakeBackend()))
            recorder = Recorder()
            with mock.patch.object(openrouter, "generate_image", recorder):
                created = self.call(
                    server,
                    "create_wallpaper",
                    {
                        "items": ["Ship it"],
                        "background": {"kind": "generated", "prompt": "misty cedar forest at dawn"},
                        "width": 640,
                        "height": 360,
                    },
                )
            self.assertTrue(created["ok"], created)
            self.assertIn("misty cedar forest at dawn", recorder.calls[0]["prompt"])
            generation = created["metadata"]["background"]["generation"]
            self.assertEqual(generation["description"], "misty cedar forest at dawn")
            self.assertIn("misty cedar forest at dawn", generation["prompt"])
            self.assertIn("no text", generation["prompt"])
            self.assertTrue(created["metadata"]["background"]["label"].startswith("OpenRouter · "))

            rejected = self.call(
                server,
                "create_wallpaper",
                {"items": ["Ship it"], "background": {"kind": "generated", "promt": "cedar"}},
            )
            self.assertFalse(rejected["ok"])
            self.assertIn("promt", rejected["message"])

    def test_provider_switch_applies_to_mcp_without_changing_calls(self):
        from src.mcp_server.server import create_server

        with isolated_xdg() as (_, values):
            cfg = fresh_config()
            cfg["ai"]["providers"]["openrouter"]["api_key"] = OR_KEY
            write_config(values, cfg)
            server = create_server(wallpaper_service=WallpaperService(backend=FakeBackend()))
            self.assertEqual(len(asyncio.run(server.list_tools())), 20)
            arguments = {
                "items": ["Call the landlord"],
                "background": {"kind": "generated", "prompt": "quiet harbour at dawn"},
                "width": 960,
                "height": 540,
            }
            responses = []
            for provider, module in (("openrouter", openrouter), ("pollinations", pollinations)):
                set_provider(provider)
                with mock.patch.object(module, "generate_image", Recorder()):
                    created = self.call(server, "create_wallpaper", arguments)
                self.assertTrue(created["ok"], created)
                self.assertEqual(created["metadata"]["background"]["generation"]["backend"], provider)
                responses.append(created)

            set_provider("openrouter")
            remove_key("openrouter")
            failed = self.call(server, "create_wallpaper", arguments)
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["error"], "image_provider_unavailable")
            self.assertEqual(failed["details"]["provider"], "openrouter")
            self.assertIn("genwal ai key set --provider openrouter", failed["message"])
            responses.append(failed)
            responses.append(self.call(server, "get_wallpaper_preferences", {"include_options": True}))
            for response in responses:
                self.assertNotIn(OR_KEY, json.dumps(response))


if __name__ == "__main__":
    unittest.main()
