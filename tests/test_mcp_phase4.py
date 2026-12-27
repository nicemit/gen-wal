import asyncio
import base64
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import src.mcp_server as mcp_entry
from src.backgrounds.models import BackgroundSource
from src.content.service import ContentService
from src.desktop import CAP_MULTIPLE_DISPLAYS, CAP_RESOLVE_LOCAL_BACKGROUND
from src.desktop.models import DisplayInfo
from src.services.wallpaper_catalog import WallpaperCatalog
from src.services.wallpaper_service import WallpaperService
from tests.fakes import FakeBackend, plain_snapshot
from tests.helpers import isolated_xdg, write_config

try:  # optional dependency
    import mcp.server.mcpserver  # noqa: F401

    MCP_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised on base installs
    MCP_AVAILABLE = False

if MCP_AVAILABLE:
    from src.mcp_server.server import create_server
else:  # pragma: no cover - optional dependency absent
    create_server = None

needs_mcp = unittest.skipUnless(
    MCP_AVAILABLE, "optional mcp>=2,<3 dependency is not installed"
)

BASE_CONFIG = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 42,
    "resolution": {"width": 200, "height": 112},
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "color_mode": "balanced",
    "content": {
        "sources": [{"provider": "local_json", "enabled": True, "limit": 5}]
    },
}

REQUIRED_TOOLS = {
    "get_wallpaper",
    "create_wallpaper",
    "preview_wallpaper",
    "set_wallpaper",
    "unset_wallpaper",
    "get_display_info",
    "get_wallpaper_preferences",
    "set_wallpaper_preferences",
    "reset_wallpaper_preferences",
    "list_presets",
    "refresh_wallpaper",
    "get_content",
    "list_content",
    "update_content",
    "add_content",
    "remove_content",
    "set_content_done",
    "list_content_sources",
}


def write_image(path, color=(30, 70, 110), size=(320, 180)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")
    return str(path)


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def call_sync(server, tool_name, arguments=None):
    async def run():
        return await server.call_tool(tool_name, arguments or {})

    result = asyncio.run(run())
    if result.structured_content is not None:
        return result, result.structured_content
    for content in result.content:
        if content.type == "text":
            return result, json.loads(content.text)
    raise AssertionError(f"No text or structured content for tool {tool_name}")


def call(server, tool_name, arguments=None):
    _, data = call_sync(server, tool_name, arguments)
    return data


class TestMcpOptionalDependency(unittest.TestCase):
    def test_run_stdio_reports_missing_optional_sdk(self):
        with mock.patch.object(
            mcp_entry,
            "_import_server_factory",
            side_effect=ImportError("No module named 'mcp'"),
        ), mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
            code = mcp_entry.run_stdio()
        self.assertEqual(code, 1)
        message = stderr.getvalue()
        self.assertIn("mcp", message)
        self.assertIn("requirements-mcp.txt", message)

    def test_run_stdio_uses_official_stdio_transport_only(self):
        fake_server = mock.Mock()
        with mock.patch.object(
            mcp_entry,
            "_import_server_factory",
            return_value=lambda: fake_server,
        ):
            code = mcp_entry.run_stdio()
        self.assertEqual(code, 0)
        fake_server.run.assert_called_once_with(transport="stdio")

    def test_import_does_not_load_mcp_sdk_lazily(self):
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; import src.mcp_server; print('mcp' in sys.modules)",
            ],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "False")

    def test_cli_mcp_dispatches_to_stdio_entrypoint(self):
        from src import cli

        with mock.patch.object(sys, "argv", ["genwal", "mcp"]), mock.patch(
            "src.mcp_server.run_stdio", return_value=0
        ) as run_stdio:
            with self.assertRaises(SystemExit) as ctx:
                cli.main()
        self.assertEqual(ctx.exception.code, 0)
        run_stdio.assert_called_once_with()

    def test_optional_requirements_pin_sdk_v2(self):
        root = Path(__file__).resolve().parent.parent
        text = (root / "requirements-mcp.txt").read_text(encoding="utf-8")
        self.assertIn("mcp>=2,<3", text)
        base = (root / "requirements.txt").read_text(encoding="utf-8")
        self.assertNotIn("mcp", base)


@needs_mcp
class TestMcpRegistration(unittest.TestCase):
    def test_tools_schemas_and_resources_are_registered(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            server = create_server(
                wallpaper_service=WallpaperService(backend=FakeBackend())
            )

            async def inspect():
                return (
                    await server.list_tools(),
                    await server.list_resource_templates(),
                )

            tools, templates = asyncio.run(inspect())
            by_name = {tool.name: tool for tool in tools}
            self.assertEqual(len(tools), 20)
            self.assertTrue(REQUIRED_TOOLS.issubset(by_name))
            self.assertIn("get_current_background", by_name)
            self.assertIn("compose_current_wallpaper", by_name)
            # No shell/config/provider-management tools are exposed through MCP.
            for forbidden in (
                "run_shell",
                "shell",
                "execute_command",
                "config_set",
                "edit_config",
                "create_provider",
                "install",
                "restore",
                "restore_wallpaper",
            ):
                self.assertNotIn(forbidden, by_name)

            for name in REQUIRED_TOOLS:
                tool = by_name[name]
                self.assertTrue(tool.description and tool.description.strip())
                self.assertEqual(tool.input_schema.get("type"), "object")

            create_schema = by_name["create_wallpaper"].input_schema
            expected_props = {
                "title",
                "items",
                "types",
                "content_mode",
                "preset",
                "preferences",
                "background",
                "resolution",
                "width",
                "height",
                "display",
            }
            self.assertTrue(expected_props.issubset(create_schema["properties"]))
            self.assertIsNotNone(by_name["create_wallpaper"].output_schema)
            self.assertIsNotNone(by_name["get_wallpaper"].output_schema)

            set_schema = by_name["set_wallpaper"].input_schema
            self.assertIn("wallpaper_id", set_schema["properties"])
            self.assertIn("wallpaper_id", set_schema.get("required", []))

            refresh_schema = by_name["refresh_wallpaper"].input_schema
            self.assertIn("wallpaper_id", refresh_schema["properties"])
            self.assertIn("wallpaper_id", refresh_schema.get("required", []))
            self.assertIn("background", refresh_schema["properties"])
            self.assertIn("display", refresh_schema["properties"])
            self.assertIsNotNone(by_name["refresh_wallpaper"].output_schema)

            prefs_schema = by_name["set_wallpaper_preferences"].input_schema
            for key in (
                "updates",
                "preset",
                "resolution",
                "background",
                "typography",
            ):
                self.assertIn(key, prefs_schema["properties"])

            by_uri = {tpl.uri_template: tpl for tpl in templates}
            self.assertIn("genwal://wallpapers/{wallpaper_id}/image", by_uri)
            self.assertEqual(
                by_uri["genwal://wallpapers/{wallpaper_id}/image"].mime_type,
                "image/jpeg",
            )
            self.assertIn("genwal://wallpapers/{wallpaper_id}/metadata", by_uri)
            self.assertEqual(
                by_uri["genwal://wallpapers/{wallpaper_id}/metadata"].mime_type,
                "application/json",
            )


@needs_mcp
class TestMcpWallpaperWorkflow(unittest.TestCase):
    def _setup(self, tmp, config=None, backend_initial=None):
        original = write_image(os.path.join(tmp, "original.png"))
        initial = backend_initial or {
            "DISPLAY-1": plain_snapshot(original),
        }
        backend = FakeBackend(initial=initial)
        service = WallpaperService(backend=backend)
        server = create_server(wallpaper_service=service)
        return server, service, backend, original

    def test_create_transient_vs_saved_and_preview_resources(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            server, service, backend, _ = self._setup(tmp)
            content_path = Path(values["CONTENT_PATH"])
            self.assertFalse(content_path.exists())

            created = call(
                server,
                "create_wallpaper",
                {
                    "title": "Sprint",
                    "items": [
                        {"text": "Ship catalog", "type": "goal"},
                        "Review tests",
                    ],
                    "types": ["goal", "intention"],
                    "preset": "editorial",
                },
            )
            self.assertTrue(created["ok"], created)
            wallpaper_id = created["wallpaper_id"]
            self.assertTrue(wallpaper_id.startswith("wp_"))
            self.assertIn(
                os.path.join(values["STATE_DIR"], "wallpapers", wallpaper_id),
                created["image_path"],
            )
            self.assertEqual(created["resolution"], {"width": 200, "height": 112})
            self.assertEqual(created["preset"], "editorial")
            self.assertEqual(created["content_mode"], "transient")
            self.assertEqual(created["content_summary"]["item_count"], 2)
            self.assertEqual(created["content_summary"]["types"], {"goal": 1, "intention": 1})
            self.assertEqual(created["generation_status"], "completed")
            self.assertEqual(created["application_status"], "not_applied")
            self.assertEqual(created["image_uri"], f"genwal://wallpapers/{wallpaper_id}/image")
            self.assertEqual(created["metadata"]["id"], wallpaper_id)
            self.assertTrue(os.path.isfile(created["path"]))
            self.assertTrue(os.path.isfile(created["metadata_path"]))
            # Transient content never mutates saved content or the desktop.
            self.assertFalse(content_path.exists())
            self.assertEqual(backend.set_calls, [])
            self.assertFalse(Path(values["STATE_PATH"]).exists())

            fetched = call(server, "get_wallpaper", {"wallpaper_id": wallpaper_id})
            self.assertTrue(fetched["ok"])
            self.assertEqual(fetched["wallpaper_id"], wallpaper_id)
            self.assertEqual(fetched["metadata"]["id"], wallpaper_id)

            result, preview_data = call_sync(
                server, "preview_wallpaper", {"wallpaper_id": wallpaper_id}
            )
            self.assertTrue(preview_data["ok"])
            self.assertTrue(preview_data["preview"])
            self.assertEqual(preview_data["application_status"], "not_applied")
            images = [c for c in result.content if c.type == "image"]
            self.assertEqual(len(images), 1)
            self.assertEqual(images[0].mime_type, "image/jpeg")
            decoded = base64.b64decode(images[0].data)
            with Image.open(io.BytesIO(decoded)) as image:
                self.assertEqual(image.size, (200, 112))
            self.assertEqual(backend.set_calls, [])

            async def read_resources():
                from pydantic import AnyUrl

                image_res = await server.read_resource(
                    AnyUrl(f"genwal://wallpapers/{wallpaper_id}/image")
                )
                meta_res = await server.read_resource(
                    AnyUrl(f"genwal://wallpapers/{wallpaper_id}/metadata")
                )
                return image_res, meta_res

            image_res, meta_res = asyncio.run(read_resources())
            self.assertEqual(image_res[0].mime_type, "image/jpeg")
            self.assertEqual(image_res[0].content, Path(created["path"]).read_bytes())
            meta_res_data = json.loads(meta_res[0].content)
            self.assertEqual(meta_res_data["id"], wallpaper_id)
            self.assertEqual(meta_res[0].mime_type, "application/json")

            # Saved-content workflow uses ContentService local content.
            added = call(
                server,
                "add_content",
                {"text": "Saved MCP goal", "type": "goal"},
            )
            self.assertTrue(added["ok"])
            saved = call(server, "create_wallpaper", {"content_mode": "saved"})
            self.assertTrue(saved["ok"], saved)
            self.assertEqual(saved["content_mode"], "saved")
            self.assertIn("Saved MCP goal", saved["metadata"]["quote"])
            self.assertNotEqual(saved["wallpaper_id"], wallpaper_id)

    def test_apply_by_id_never_regenerates_and_unset_restores_original(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            server, service, backend, original = self._setup(tmp)
            original_bytes = Path(original).read_bytes()
            created = call(
                server,
                "create_wallpaper",
                {"items": ["Apply this exactly once"]},
            )
            before = Path(created["path"]).read_bytes()
            with mock.patch(
                "src.services.wallpaper_service.render_wallpaper_asset",
                side_effect=AssertionError("MCP apply must not regenerate"),
            ):
                preview = call(
                    server,
                    "preview_wallpaper",
                    {"wallpaper_id": created["wallpaper_id"]},
                )
                self.assertTrue(preview["preview"])
                applied = call(
                    server,
                    "set_wallpaper",
                    {"wallpaper_id": created["wallpaper_id"]},
                )
            self.assertTrue(applied["ok"], applied)
            self.assertTrue(applied["applied"])
            self.assertEqual(applied["wallpaper_id"], created["wallpaper_id"])
            self.assertEqual(applied["application_status"], "applied")
            self.assertEqual(applied["path"], created["path"])
            self.assertEqual(Path(created["path"]).read_bytes(), before)
            self.assertEqual(backend.set_calls, [(created["path"], "DISPLAY-1")])
            self.assertTrue(service.get_status().applied_by_genwal)
            entry = call(server, "get_wallpaper", {"wallpaper_id": created["wallpaper_id"]})
            self.assertEqual(entry["application_status"], "applied")

            current = call(server, "get_wallpaper", {})
            self.assertTrue(current["ok"])
            self.assertEqual(current["wallpaper_id"], created["wallpaper_id"])
            self.assertTrue(current["genwal_owned"])
            self.assertEqual(current["preset"], "minimal")
            self.assertEqual(current["content_summary"]["item_count"], 1)

            restored = call(server, "unset_wallpaper", {})
            self.assertTrue(restored["ok"], restored)
            self.assertTrue(restored["restored"])
            self.assertEqual(restored["reason"], "restored")
            self.assertEqual(restored["restored_path"], original)
            self.assertEqual(backend.path_from_snapshot(backend.snapshots["DISPLAY-1"]), original)
            self.assertEqual(len(backend.restore_calls), 1)
            self.assertEqual(Path(original).read_bytes(), original_bytes)

            # No tracked state: safe no-op, not an error.
            again = call(server, "unset_wallpaper", {})
            self.assertTrue(again["ok"])
            self.assertFalse(again["restored"])
            self.assertEqual(again["reason"], "no_state")

    def test_compose_current_repeated_uses_original_and_never_applies(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            server, service, backend, original = self._setup(tmp)
            original_bytes = Path(original).read_bytes()

            current = call(server, "get_current_background", {})
            self.assertTrue(current["ok"], current)
            self.assertTrue(current["supported"])
            self.assertFalse(current["genwal_owned"])
            self.assertEqual(current["source"]["path"], original)
            self.assertEqual(current["source"]["kind"], "current_desktop")

            composed = call(
                server,
                "compose_current_wallpaper",
                {"title": "Overlay", "items": ["First compose"], "preset": "photography"},
            )
            self.assertTrue(composed["ok"], composed)
            self.assertTrue(composed["composed"])
            self.assertFalse(composed["applied"])
            self.assertEqual(composed["application_status"], "not_applied")
            self.assertEqual(composed["background"]["path"], original)
            self.assertEqual(composed["resolution"], {"width": 320, "height": 180})
            self.assertEqual(composed["original_background"]["snapshot"]["image"], original)
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(Path(original).read_bytes(), original_bytes)

            applied = call(
                server, "set_wallpaper", {"wallpaper_id": composed["wallpaper_id"]}
            )
            self.assertTrue(applied["applied"])
            self.assertEqual(len(backend.set_calls), 1)
            owned = call(server, "get_current_background", {})
            self.assertTrue(owned["ok"])
            self.assertTrue(owned["genwal_owned"])
            self.assertEqual(owned["source"]["path"], original)
            self.assertEqual(owned["active_source"]["path"], composed["path"])

            second = call(
                server,
                "compose_current_wallpaper",
                {"items": ["Second compose"]},
            )
            self.assertTrue(second["ok"], second)
            self.assertNotEqual(second["wallpaper_id"], composed["wallpaper_id"])
            self.assertEqual(second["background"]["path"], original)
            self.assertNotEqual(second["background"]["path"], composed["path"])
            self.assertEqual(backend.set_calls, [(composed["path"], "DISPLAY-1")])
            self.assertEqual(Path(original).read_bytes(), original_bytes)

    def test_read_only_tools_never_mutate_desktop_or_config(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            server, service, backend, _ = self._setup(tmp)
            config_before = Path(values["CONFIG_PATH"]).read_bytes()
            content_path = Path(values["CONTENT_PATH"])
            for name, args in (
                ("get_wallpaper", {}),
                ("get_display_info", {}),
                ("get_wallpaper_preferences", {}),
                ("list_presets", {}),
                ("list_content", {}),
                ("get_content", {}),
                ("list_content_sources", {}),
                ("get_current_background", {}),
            ):
                payload = call(server, name, args)
                self.assertIn("ok", payload, name)
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(backend.restore_calls, [])
            self.assertEqual(Path(values["CONFIG_PATH"]).read_bytes(), config_before)
            self.assertFalse(content_path.exists())
            self.assertFalse(Path(values["STATE_PATH"]).exists())

    def test_validation_errors_are_structured(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            server, service, backend, original = self._setup(tmp)
            cases = [
                (
                    "create_wallpaper",
                    {"title": "No items"},
                    "invalid_input",
                ),
                (
                    "create_wallpaper",
                    {"content_mode": "saved", "items": ["nope"]},
                    "invalid_input",
                ),
                (
                    "create_wallpaper",
                    {"items": ["x"] * 101},
                    "payload_too_large",
                ),
                (
                    "create_wallpaper",
                    {"items": ["x" * 2001]},
                    "payload_too_large",
                ),
                (
                    "create_wallpaper",
                    {"items": ["y" * 2000 for _ in range(100)]},
                    "payload_too_large",
                ),
                (
                    "create_wallpaper",
                    {"items": [{"text": "x", "shell": "rm -rf /"}]},
                    "invalid_input",
                ),
                (
                    "create_wallpaper",
                    {"items": ["x"], "resolution": {"width": 99999, "height": 10}},
                    "invalid_resolution",
                ),
                (
                    "create_wallpaper",
                    {"items": ["x"], "preset": "not-a-preset"},
                    "invalid_content",
                ),
                (
                    "create_wallpaper",
                    {
                        "items": ["x"],
                        "background": {"kind": "user_file", "path": os.path.join(tmp, "missing.png")},
                    },
                    "missing_file",
                ),
                (
                    "create_wallpaper",
                    {"items": ["x"], "background": {"kind": "unsupported"}},
                    "invalid_content",
                ),
                (
                    "get_wallpaper",
                    {"wallpaper_id": "../escape"},
                    "invalid_wallpaper_id",
                ),
                (
                    "get_wallpaper",
                    {"wallpaper_id": "wp_0000000000000000"},
                    "wallpaper_not_found",
                ),
                (
                    "preview_wallpaper",
                    {"wallpaper_id": "wp_0000000000000000"},
                    "wallpaper_not_found",
                ),
                (
                    "set_wallpaper",
                    {"wallpaper_id": "../escape"},
                    "invalid_wallpaper_id",
                ),
                (
                    "set_wallpaper",
                    {"wallpaper_id": "wp_0000000000000000"},
                    "wallpaper_not_found",
                ),
                (
                    "get_display_info",
                    {"display": "NOT-A-DISPLAY"},
                    "display_not_found",
                ),
                (
                    "set_wallpaper_preferences",
                    {"updates": {"api_key": "sk-secret"}},
                    "invalid_content",
                ),
                (
                    "set_wallpaper_preferences",
                    {"updates": {"preset": "unknown"}},
                    "invalid_content",
                ),
                (
                    "set_wallpaper_preferences",
                    {"resolution": {"width": 0, "height": 10}},
                    "invalid_resolution",
                ),
            ]
            for tool_name, args, expected_error in cases:
                with self.subTest(tool=tool_name, expected=expected_error):
                    payload = call(server, tool_name, args)
                    self.assertFalse(payload["ok"], payload)
                    self.assertEqual(payload["error"], expected_error, payload)
                    self.assertTrue(payload["message"])
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(Path(original).read_bytes(), Path(original).read_bytes())

    def test_unsupported_dynamic_plugin_is_structured_and_not_flattened(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            snapshot = {
                "plugin": "org.kde.potd",
                "parameters": {"Provider": "bing", "UpdateInterval": 60},
                "raw_parameters": {"Provider": "bing", "UpdateInterval": 60},
            }
            server, service, backend, _ = self._setup(
                tmp, backend_initial={"DISPLAY-1": snapshot}
            )
            backend.resolve_background = lambda snap, display=None: BackgroundSource(
                kind="current_desktop",
                provider="kde",
                display_id=getattr(display, "id", ""),
                plugin="org.kde.potd",
                parameters=dict(snap.get("parameters") or {}),
                snapshot=snap,
                fingerprint="potd-fp",
                supported=False,
                error="unsupported_wallpaper_plugin",
                message="KDE Plasma wallpaper plugin 'org.kde.potd' is dynamic.",
            )
            current = call(server, "get_current_background", {})
            self.assertFalse(current["ok"])
            self.assertEqual(current["error"], "unsupported_wallpaper_plugin")
            self.assertIn("org.kde.potd", current["message"])
            composed = call(
                server,
                "compose_current_wallpaper",
                {"items": ["Do not flatten"]},
            )
            self.assertFalse(composed["ok"])
            self.assertEqual(composed["error"], "unsupported_wallpaper_plugin")
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(backend.snapshots["DISPLAY-1"], snapshot)

    def test_capability_errors_and_capabilities_are_structured(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            displays = [
                DisplayInfo(
                    id="LEFT",
                    index=0,
                    name="LEFT",
                    width=1920,
                    height=1080,
                    primary=True,
                ),
                DisplayInfo(
                    id="RIGHT",
                    index=1,
                    name="RIGHT",
                    width=2560,
                    height=1440,
                    x=1920,
                ),
            ]
            backend = FakeBackend(
                displays=displays,
                initial={
                    "LEFT": plain_snapshot(os.path.join(tmp, "left.png")),
                    "RIGHT": plain_snapshot(os.path.join(tmp, "right.png")),
                },
                capabilities={CAP_MULTIPLE_DISPLAYS: False},
            )
            service = WallpaperService(backend=backend)
            server = create_server(wallpaper_service=service)

            info = call(server, "get_display_info", {})
            self.assertTrue(info["ok"], info)
            self.assertFalse(info["capabilities"][CAP_MULTIPLE_DISPLAYS])
            self.assertEqual(info["count"], 2)

            selected = call(server, "get_display_info", {"display": "RIGHT"})
            self.assertFalse(selected["ok"], selected)
            self.assertEqual(selected["error"], "unsupported_capability")
            self.assertEqual(selected["capability"], CAP_MULTIPLE_DISPLAYS)

            current = call(server, "get_current_background", {"display": "RIGHT"})
            self.assertFalse(current["ok"], current)
            self.assertEqual(current["error"], "unsupported_capability")
            self.assertEqual(current["capability"], CAP_MULTIPLE_DISPLAYS)

            overview = call(server, "get_wallpaper", {"display": "RIGHT"})
            self.assertFalse(overview["ok"], overview)
            self.assertEqual(overview["error"], "unsupported_capability")
            self.assertEqual(overview["capability"], CAP_MULTIPLE_DISPLAYS)

            created = call(server, "create_wallpaper", {"items": ["Capability"]})
            self.assertTrue(created["ok"], created)
            applied = call(
                server,
                "set_wallpaper",
                {"wallpaper_id": created["wallpaper_id"], "display": "RIGHT"},
            )
            self.assertFalse(applied["ok"], applied)
            self.assertEqual(applied["error"], "unsupported_capability")
            self.assertEqual(applied["capability"], CAP_MULTIPLE_DISPLAYS)
            self.assertFalse(applied["applied"])
            self.assertEqual(backend.set_calls, [])

    def test_refresh_tool_preserves_exact_content_and_never_applies(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            server, service, backend, original = self._setup(tmp)
            original_bytes = Path(original).read_bytes()
            created = call(
                server,
                "create_wallpaper",
                {
                    "title": "Refresh",
                    "items": [
                        {"id": "g1", "text": "Keep exactly", "type": "goal"},
                        {"id": "r1", "text": "Done reminder", "type": "reminder", "done": True},
                    ],
                    "preferences": {"preset": "editorial", "include_done": True},
                    "background": {"kind": "current_desktop"},
                },
            )
            self.assertTrue(created["ok"], created)
            entry1 = service.get_wallpaper(created["wallpaper_id"])
            replacement = write_image(
                os.path.join(tmp, "replacement.png"), color=(60, 80, 100), size=(320, 180)
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(replacement))

            refreshed = call(
                server,
                "refresh_wallpaper",
                {
                    "wallpaper_id": created["wallpaper_id"],
                    "display": "DISPLAY-1",
                },
            )
            self.assertTrue(refreshed["ok"], refreshed)
            self.assertTrue(refreshed["refreshed"])
            self.assertFalse(refreshed["applied"])
            self.assertNotEqual(refreshed["wallpaper_id"], created["wallpaper_id"])
            self.assertEqual(refreshed["refresh_of"], created["wallpaper_id"])
            self.assertEqual(refreshed["application_status"], "not_applied")
            self.assertEqual(refreshed["background"]["path"], replacement)
            self.assertEqual(
                refreshed["original_background"]["source_path"], replacement
            )
            self.assertEqual(
                refreshed["image_uri"],
                f"genwal://wallpapers/{refreshed['wallpaper_id']}/image",
            )
            self.assertEqual(
                refreshed["metadata_uri"],
                f"genwal://wallpapers/{refreshed['wallpaper_id']}/metadata",
            )
            self.assertTrue(os.path.isfile(refreshed["metadata_path"]))
            self.assertEqual(refreshed["metadata"]["id"], refreshed["wallpaper_id"])
            self.assertTrue(refreshed["refresh"]["layout_reused"])
            self.assertEqual(refreshed["adjustments"], refreshed["refresh"])
            entry2 = service.get_wallpaper(refreshed["wallpaper_id"])
            self.assertEqual(
                entry2["content_plan"]["document"],
                entry1["content_plan"]["document"],
            )
            self.assertEqual(
                entry2["content_plan"]["render_context"]["palette"],
                entry1["content_plan"]["render_context"]["palette"],
            )
            self.assertEqual(backend.set_calls, [])
            self.assertEqual(Path(original).read_bytes(), original_bytes)
            self.assertFalse(Path(values["STATE_PATH"]).exists())

            async def read_resources():
                from pydantic import AnyUrl

                return (
                    await server.read_resource(
                        AnyUrl(refreshed["image_uri"])
                    ),
                    await server.read_resource(
                        AnyUrl(refreshed["metadata_uri"])
                    ),
                )

            image_res, meta_res = asyncio.run(read_resources())
            self.assertEqual(image_res[0].mime_type, "image/jpeg")
            self.assertEqual(
                image_res[0].content, Path(refreshed["path"]).read_bytes()
            )
            self.assertEqual(json.loads(meta_res[0].content)["id"], refreshed["wallpaper_id"])

            # Explicit background argument is accepted as well.
            explicit_image = write_image(
                os.path.join(tmp, "explicit.png"), color=(120, 90, 40), size=(320, 180)
            )
            explicit = call(
                server,
                "refresh_wallpaper",
                {
                    "wallpaper_id": created["wallpaper_id"],
                    "background": {"kind": "user_file", "path": explicit_image},
                },
            )
            self.assertTrue(explicit["ok"], explicit)
            self.assertNotEqual(explicit["wallpaper_id"], refreshed["wallpaper_id"])
            self.assertEqual(explicit["background"]["path"], explicit_image)
            self.assertEqual(backend.set_calls, [])

    def test_refresh_tool_error_paths_are_structured(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            server, service, backend, original = self._setup(tmp)
            cases = [
                ({"wallpaper_id": "../escape"}, "invalid_wallpaper_id"),
                ({"wallpaper_id": "wp_0000000000000000"}, "wallpaper_not_found"),
            ]
            for args, expected in cases:
                payload = call(server, "refresh_wallpaper", args)
                self.assertFalse(payload["ok"], payload)
                self.assertEqual(payload["error"], expected)
                self.assertTrue(payload["message"])

            created = call(
                server,
                "create_wallpaper",
                {"items": ["Legacy plan"], "background": {"kind": "current_desktop"}},
            )
            WallpaperCatalog().update(created["wallpaper_id"], content_plan=None)
            legacy = call(
                server, "refresh_wallpaper", {"wallpaper_id": created["wallpaper_id"]}
            )
            self.assertFalse(legacy["ok"], legacy)
            self.assertEqual(legacy["error"], "content_plan_unavailable")

            malformed = call(
                server,
                "create_wallpaper",
                {"items": ["Malformed plan"], "background": {"kind": "current_desktop"}},
            )
            entry = service.get_wallpaper(malformed["wallpaper_id"])
            plan = copy.deepcopy(entry["content_plan"])
            plan["render_context"]["palette"] = None
            WallpaperCatalog().update(malformed["wallpaper_id"], content_plan=plan)
            bad = call(
                server, "refresh_wallpaper", {"wallpaper_id": malformed["wallpaper_id"]}
            )
            self.assertFalse(bad["ok"], bad)
            self.assertEqual(bad["error"], "invalid_content_plan")
            self.assertEqual(backend.set_calls, [])

            limited = FakeBackend(
                initial={"DISPLAY-1": plain_snapshot(original)},
                capabilities={CAP_RESOLVE_LOCAL_BACKGROUND: False},
            )
            limited_server = create_server(
                wallpaper_service=WallpaperService(backend=limited)
            )
            generated = call(
                limited_server,
                "create_wallpaper",
                {"items": ["Limited"], "background": {"kind": "generated"}},
            )
            self.assertTrue(generated["ok"], generated)
            unsupported = call(
                limited_server,
                "refresh_wallpaper",
                {"wallpaper_id": generated["wallpaper_id"]},
            )
            self.assertFalse(unsupported["ok"], unsupported)
            self.assertEqual(unsupported["error"], "unsupported_capability")
            self.assertEqual(unsupported["capability"], CAP_RESOLVE_LOCAL_BACKGROUND)
            self.assertEqual(unsupported["backend"], "fake")
            self.assertEqual(limited.set_calls, [])

    def test_preferences_privacy_and_no_secrets_writable(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            config = copy.deepcopy(BASE_CONFIG)
            config["ai"] = {
                "backend": "openrouter",
                "api_key": "sk-super-secret",
                "model": "secret-model",
            }
            write_config(values, config)
            server, service, backend, _ = self._setup(tmp)
            initial = call(server, "get_wallpaper_preferences", {})
            self.assertTrue(initial["ok"])
            serialized = json.dumps(initial)
            self.assertNotIn("sk-super-secret", serialized)
            self.assertNotIn("secret-model", serialized)
            self.assertIn("minimal", initial["presets"])
            self.assertIn("composition", initial)
            self.assertIn("automation", initial)

            updated = call(
                server,
                "set_wallpaper_preferences",
                {
                    "updates": {"composition": {"preset": "editorial"}},
                    "typography": {"scale": 1.1},
                    "contrast": {"min_ratio": 5.0},
                    "resolution": "300x200",
                    "background": {"kind": "image_provider", "image_provider": "mesh"},
                },
            )
            self.assertTrue(updated["ok"], updated)
            self.assertEqual(updated["composition"]["preset"], "editorial")
            self.assertEqual(updated["composition"]["typography"]["scale"], 1.1)
            self.assertEqual(updated["composition"]["contrast"]["min_ratio"], 5.0)
            self.assertEqual(updated["resolution"], {"width": 300, "height": 200})
            self.assertEqual(updated["background"]["image_provider"], "mesh")
            saved = read_json(values["CONFIG_PATH"])
            self.assertEqual(saved["ai"]["api_key"], "sk-super-secret")
            self.assertEqual(saved["ai"]["model"], "secret-model")
            # Preferences must not expose or allow writable automation/secrets.
            for bad in (
                {"updates": {"api_key": "new"}},
                {"updates": {"automation": {"enabled": True}}},
                {"updates": {"content": {"sources": []}}},
            ):
                payload = call(server, "set_wallpaper_preferences", bad)
                self.assertFalse(payload["ok"], payload)
                self.assertEqual(payload["error"], "invalid_content")
            self.assertEqual(
                read_json(values["CONFIG_PATH"])["ai"]["api_key"],
                "sk-super-secret",
            )
            self.assertEqual(backend.set_calls, [])

    def test_transient_content_not_sent_to_image_provider(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            server, service, backend, _ = self._setup(tmp)
            captured = {}
            from src.providers import get_provider as real_get_provider

            class CaptureImageProvider:
                def __init__(self, real):
                    self._real = real

                def generate(self, seed, env, theme_hints, width, height):
                    captured["env"] = copy.deepcopy(env)
                    captured["theme_hints"] = copy.deepcopy(theme_hints)
                    return self._real.generate(seed, env, theme_hints, width, height)

            def fake_get_provider(category, name, cfg):
                provider = real_get_provider(category, name, cfg)
                if category == "image":
                    return CaptureImageProvider(provider)
                return provider

            secret_title = "PRIVATE TITLE"
            secret_item = "SECRET_PERSONAL_CONTENT_987"
            with mock.patch(
                "src.providers.get_provider", side_effect=fake_get_provider
            ):
                payload = call(
                    server,
                    "create_wallpaper",
                    {
                        "title": secret_title,
                        "items": [secret_item],
                        "background": {"kind": "image_provider", "image_provider": "mesh"},
                    },
                )
            self.assertTrue(payload["ok"], payload)
            self.assertTrue(captured)
            self.assertNotIn("quote", captured["env"])
            dumped = json.dumps(captured)
            self.assertNotIn(secret_title, dumped)
            self.assertNotIn(secret_item, dumped)


@needs_mcp
class TestMcpContentTools(unittest.TestCase):
    def test_content_crud_validation_and_sources(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            config = copy.deepcopy(BASE_CONFIG)
            config["content"]["local_json"] = {"secret_option": "top-secret-option"}
            write_config(values, config)
            backend = FakeBackend()
            server = create_server(
                wallpaper_service=WallpaperService(backend=backend)
            )

            listed = call(server, "list_content", {})
            self.assertTrue(listed["ok"])
            self.assertEqual(listed["count"], 3)
            self.assertEqual(listed["content_path"], values["CONTENT_PATH"])

            added = call(
                server,
                "add_content",
                {"text": "MCP reminder", "type": "reminder", "id": "mcp-1"},
            )
            self.assertTrue(added["ok"])
            self.assertEqual(added["item"]["id"], "mcp-1")
            self.assertTrue(os.path.isfile(values["CONTENT_PATH"]))

            got_one = call(server, "get_content", {"item_id": "mcp-1"})
            self.assertTrue(got_one["ok"])
            self.assertEqual(got_one["item"]["text"], "MCP reminder")

            resolved = call(
                server,
                "get_content",
                {"types": ["reminder"], "include_done": True},
            )
            self.assertTrue(resolved["ok"])
            self.assertEqual(resolved["source"], "configured_sources")
            self.assertEqual(resolved["count"], 1)
            self.assertEqual(resolved["items"][0]["text"], "MCP reminder")

            updated = call(
                server,
                "update_content",
                {"item_id": "mcp-1", "text": "Updated reminder", "done": True},
            )
            self.assertTrue(updated["ok"])
            self.assertEqual(updated["item"]["text"], "Updated reminder")
            self.assertTrue(updated["item"]["done"])

            undone = call(
                server, "set_content_done", {"item_id": "mcp-1", "done": False}
            )
            self.assertTrue(undone["ok"])
            self.assertFalse(undone["item"]["done"])

            filtered = call(
                server, "list_content", {"types": ["reminder"], "limit": 10}
            )
            self.assertEqual(filtered["count"], 1)

            removed = call(server, "remove_content", {"item_id": "mcp-1"})
            self.assertTrue(removed["ok"])
            self.assertTrue(removed["removed"])
            missing = call(server, "get_content", {"item_id": "mcp-1"})
            self.assertFalse(missing["ok"])
            self.assertEqual(missing["error"], "content_not_found")

            sources = call(server, "list_content_sources", {})
            self.assertTrue(sources["ok"])
            self.assertEqual(sources["enabled_count"], 1)
            self.assertEqual(sources["sources"][0]["provider"], "local_json")
            provider_names = {p["name"] for p in sources["providers"]}
            self.assertIn("local_json", provider_names)
            serialized = json.dumps(sources)
            self.assertNotIn("top-secret-option", serialized)
            self.assertNotIn("sk-", serialized)

            # Validation and error handling reuse the content layer.
            errors = [
                ({"text": "   "}, "invalid_input"),
                ({"text": "x" * 2001}, "payload_too_large"),
                ({"text": "ok", "type": ""}, "invalid_input"),
            ]
            for args, error in errors:
                payload = call(server, "add_content", args)
                self.assertFalse(payload["ok"], payload)
                self.assertEqual(payload["error"], error)
            no_fields = call(server, "update_content", {"item_id": "starter-1"})
            self.assertFalse(no_fields["ok"])
            self.assertEqual(no_fields["error"], "invalid_input")
            missing_update = call(
                server, "update_content", {"item_id": "nope", "text": "x"}
            )
            self.assertFalse(missing_update["ok"])
            self.assertEqual(missing_update["error"], "content_not_found")
            missing_remove = call(server, "remove_content", {"item_id": "nope"})
            self.assertFalse(missing_remove["ok"])
            self.assertEqual(missing_remove["error"], "content_not_found")
            self.assertEqual(backend.set_calls, [])


@needs_mcp
class TestMcpStdioHandshake(unittest.TestCase):
    def test_stdio_handshake_lists_all_tools_including_refresh(self):
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            env = os.environ.copy()
            for key in (
                "XDG_CONFIG_HOME",
                "XDG_DATA_HOME",
                "XDG_CACHE_HOME",
                "XDG_STATE_HOME",
            ):
                env[key] = values[key]

            async def handshake():
                params = StdioServerParameters(
                    command=sys.executable,
                    args=[
                        "-c",
                        "from src.mcp_server import run_stdio; "
                        "raise SystemExit(run_stdio())",
                    ],
                    env=env,
                    cwd=str(Path(__file__).resolve().parent.parent),
                )
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        initialized = await session.initialize()
                        tools = await session.list_tools()
                        templates = await session.list_resource_templates()
                        return initialized, tools, templates

            initialized, tools, templates = asyncio.run(handshake())
            self.assertIsNotNone(initialized)
            names = {tool.name for tool in tools.tools}
            self.assertEqual(len(names), 20)
            self.assertIn("refresh_wallpaper", names)
            self.assertTrue(REQUIRED_TOOLS.issubset(names))
            uris = {tpl.uri_template for tpl in templates.resource_templates}
            self.assertIn("genwal://wallpapers/{wallpaper_id}/image", uris)
            self.assertIn("genwal://wallpapers/{wallpaper_id}/metadata", uris)


if __name__ == "__main__":
    unittest.main()
