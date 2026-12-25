"""CLI generation shares the catalog-backed workflow used by MCP."""
import asyncio
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from PIL import Image

import src.cli as cli
import src.history as history
import src.pipeline as pipeline
from src.services.wallpaper_catalog import is_valid_wallpaper_id
from src.services.wallpaper_service import WallpaperService
from tests.fakes import FakeBackend, plain_snapshot
from tests.helpers import isolated_xdg, write_config

try:  # optional dependency
    import mcp.server.mcpserver  # noqa: F401

    from src.mcp_server.server import create_server

    MCP_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised on base installs
    create_server = None
    MCP_AVAILABLE = False

BASE_CONFIG = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 42,
    "resolution": {"width": 200, "height": 112},
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "color_mode": "balanced",
}


def write_image(path, color=(30, 70, 110), size=(200, 112)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")
    return str(path)


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


class CliCatalogTestCase(unittest.TestCase):
    """Every WallpaperService() built by CLI code paths uses one fake backend."""

    def setUp(self):
        self._xdg = isolated_xdg()
        self.root, self.values = self._xdg.__enter__()
        self.addCleanup(self._xdg.__exit__, None, None, None)
        write_config(self.values, BASE_CONFIG)
        self.original = write_image(self.root / "desktop" / "original.png")
        self.backend = FakeBackend(
            initial={"DISPLAY-1": plain_snapshot(self.original)}
        )
        patcher = mock.patch(
            "src.services.wallpaper_service.detect_backend",
            return_value=self.backend,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = WallpaperService()

    def active_path(self):
        return self.backend.path_from_snapshot(self.backend.snapshots["DISPLAY-1"])

    def state_current(self):
        state = read_json(self.values["STATE_PATH"])
        return state["displays"]["fake:DISPLAY-1"]["current"]

    def remove_after(self, path):
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))


class TestCliGenerationIsCataloged(CliCatalogTestCase):
    def test_run_catalogs_wallpaper_and_applies_it_by_id(self):
        with redirect_stdout(io.StringIO()) as out:
            result = pipeline.run_pipeline(preview=False)

        self.assertTrue(is_valid_wallpaper_id(result.wallpaper_id))
        self.assertIn(f"Wallpaper ID: {result.wallpaper_id}", out.getvalue())
        # Legacy history export is unchanged in location and name.
        self.assertEqual(os.path.dirname(result.path), self.values["HISTORY_DIR"])
        self.assertRegex(os.path.basename(result.path), r"^\d{4}-\d{2}-\d{2}_minimal_42\.jpg$")

        entry = self.service.get_wallpaper(result.wallpaper_id)
        self.assertEqual(entry["origin"], "cli")
        self.assertEqual(entry["legacy_path"], result.path)
        self.assertFalse(entry["preview"])
        self.assertIn("content_plan", entry)
        self.assertEqual(
            Path(entry["image_path"]).read_bytes(), Path(result.path).read_bytes()
        )

        # `run` applies through the catalog, exactly like MCP set_wallpaper.
        self.assertEqual(self.active_path(), entry["image_path"])
        self.assertEqual(self.state_current()["wallpaper_id"], result.wallpaper_id)
        self.assertEqual(
            self.service.get_wallpaper(result.wallpaper_id)["application_status"],
            "applied",
        )
        self.assertEqual(
            self.service.catalog_wallpaper_id_for_image(result.path),
            result.wallpaper_id,
        )

    def test_preview_catalogs_without_touching_desktop_or_state(self):
        with redirect_stdout(io.StringIO()):
            result = pipeline.run_pipeline(preview=True)
        self.remove_after(result.path)

        self.assertTrue(result.path.startswith("/tmp/genwal_preview_"))
        self.assertTrue(os.path.isfile(result.path))
        self.assertTrue(is_valid_wallpaper_id(result.wallpaper_id))
        entry = self.service.get_wallpaper(result.wallpaper_id)
        self.assertTrue(entry["preview"])
        self.assertEqual(entry["application_status"], "not_applied")
        self.assertEqual(self.backend.set_calls, [])
        self.assertEqual(self.active_path(), self.original)
        self.assertFalse(Path(self.values["STATE_PATH"]).exists())

    def test_cli_wallpaper_supports_catalog_preview_apply_and_refresh(self):
        with redirect_stdout(io.StringIO()):
            generated = self.service.generate(preview=False, log=False)
        wallpaper_id = generated.wallpaper_id

        previewed = self.service.preview_wallpaper(wallpaper_id=wallpaper_id)
        self.assertEqual(previewed.wallpaper_id, wallpaper_id)
        self.assertTrue(previewed.preview)
        self.assertEqual(self.backend.set_calls, [])

        replacement = write_image(self.root / "desktop" / "replacement.png", (200, 40, 40))
        self.backend.force_snapshot("DISPLAY-1", plain_snapshot(replacement))
        refreshed = self.service.refresh_wallpaper(wallpaper_id)
        self.assertTrue(refreshed.refreshed)
        self.assertEqual(refreshed.refresh_of, wallpaper_id)
        self.assertFalse(refreshed.applied)
        self.assertEqual(self.backend.set_calls, [])
        self.assertEqual(
            self.service.get_content_plan(refreshed.wallpaper_id)["document"],
            self.service.get_content_plan(wallpaper_id)["document"],
        )

        applied = self.service.apply_wallpaper(wallpaper_id)
        self.assertTrue(applied.applied, applied.message)
        self.assertEqual(self.active_path(), self.service.get_wallpaper(wallpaper_id)["image_path"])
        self.assertEqual(self.state_current()["wallpaper_id"], wallpaper_id)

    def test_cli_and_service_created_entries_share_the_catalog_schema(self):
        with redirect_stdout(io.StringIO()):
            cli_entry = self.service.get_wallpaper(
                self.service.generate(preview=False, log=False).wallpaper_id
            )
        mcp_entry = self.service.get_wallpaper(
            self.service.create_wallpaper().wallpaper_id
        )
        cli_only = {"origin", "legacy_path"}
        self.assertEqual(set(cli_entry) - cli_only, set(mcp_entry))
        self.assertEqual(cli_entry["image_path"].rsplit(os.sep, 2)[0],
                         mcp_entry["image_path"].rsplit(os.sep, 2)[0])

    def test_cli_refresh_command_accepts_cli_created_id(self):
        with redirect_stdout(io.StringIO()):
            generated = self.service.generate(preview=False, log=False)
        argv = ["genwal", "refresh", generated.wallpaper_id, "--json"]
        with mock.patch("sys.argv", argv), redirect_stdout(io.StringIO()) as out:
            cli.main()
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"], payload)
        self.assertEqual(payload["refresh_of"], generated.wallpaper_id)
        self.assertEqual(self.backend.set_calls, [])


class TestHistoryCompatibility(CliCatalogTestCase):
    def write_legacy_history_file(self, name="2020-01-01_minimal_7.jpg"):
        path = write_image(Path(self.values["HISTORY_DIR"]) / name, (10, 120, 10))
        os.utime(path, (1000, 1000))
        return path

    def test_list_shows_catalog_ids_only_for_cataloged_files(self):
        legacy = self.write_legacy_history_file()
        with redirect_stdout(io.StringIO()):
            generated = self.service.generate(preview=False, log=False)

        with redirect_stdout(io.StringIO()) as out:
            history.list_history()
        lines = out.getvalue().splitlines()
        self.assertIn(
            f"  [0] {os.path.basename(generated.path)}  ({generated.wallpaper_id})",
            lines,
        )
        self.assertIn(f"  [1] {os.path.basename(legacy)}", lines)

    def test_apply_legacy_file_without_catalog_entry_still_applies_by_path(self):
        legacy = self.write_legacy_history_file()
        with redirect_stdout(io.StringIO()):
            self.assertTrue(history.apply_history(0))
        self.assertEqual(self.active_path(), legacy)
        self.assertEqual(self.state_current()["path"], legacy)
        self.assertEqual(self.state_current()["wallpaper_id"], "")

    def test_apply_cli_history_file_applies_catalog_wallpaper(self):
        self.write_legacy_history_file()
        with redirect_stdout(io.StringIO()):
            generated = self.service.generate(preview=False, log=False)
            self.assertTrue(history.apply_history(0))
        entry = self.service.get_wallpaper(generated.wallpaper_id)
        self.assertEqual(self.active_path(), entry["image_path"])
        self.assertEqual(self.state_current()["wallpaper_id"], generated.wallpaper_id)
        self.assertEqual(entry["application_status"], "applied")

    def test_reused_history_filename_maps_to_newest_entry(self):
        with redirect_stdout(io.StringIO()):
            first = self.service.generate(preview=False, log=False)
            second = self.service.generate(preview=False, log=False)
        self.assertEqual(first.path, second.path)
        self.assertNotEqual(first.wallpaper_id, second.wallpaper_id)
        self.assertEqual(
            self.service.catalog_wallpaper_id_for_image(second.path),
            second.wallpaper_id,
        )


@unittest.skipUnless(MCP_AVAILABLE, "optional mcp>=2,<3 dependency is not installed")
class TestMcpOperatesOnCliWallpapers(CliCatalogTestCase):
    def call(self, server, tool, arguments=None):
        result = asyncio.run(server.call_tool(tool, arguments or {}))
        if result.structured_content is not None:
            return result, result.structured_content
        for content in result.content:
            if content.type == "text":
                return result, json.loads(content.text)
        raise AssertionError(f"No structured content for {tool}")

    def test_mcp_tools_and_resources_accept_cli_created_ids(self):
        from pydantic import AnyUrl

        with redirect_stdout(io.StringIO()):
            generated = pipeline.run_pipeline(preview=True)
        self.remove_after(generated.path)
        wallpaper_id = generated.wallpaper_id
        server = create_server(wallpaper_service=self.service)

        _, fetched = self.call(server, "get_wallpaper", {"wallpaper_id": wallpaper_id})
        self.assertTrue(fetched["ok"], fetched)
        self.assertEqual(fetched["metadata"]["origin"], "cli")

        result, previewed = self.call(
            server, "preview_wallpaper", {"wallpaper_id": wallpaper_id}
        )
        self.assertTrue(previewed["ok"], previewed)
        self.assertEqual(len([c for c in result.content if c.type == "image"]), 1)
        self.assertEqual(self.backend.set_calls, [])

        async def read_resources():
            image = await server.read_resource(
                AnyUrl(f"genwal://wallpapers/{wallpaper_id}/image")
            )
            metadata = await server.read_resource(
                AnyUrl(f"genwal://wallpapers/{wallpaper_id}/metadata")
            )
            return image, metadata

        image_res, meta_res = asyncio.run(read_resources())
        self.assertEqual(image_res[0].content, Path(generated.path).read_bytes())
        self.assertEqual(json.loads(meta_res[0].content)["id"], wallpaper_id)

        replacement = write_image(self.root / "desktop" / "replacement.png", (200, 40, 40))
        self.backend.force_snapshot("DISPLAY-1", plain_snapshot(replacement))
        _, refreshed = self.call(server, "refresh_wallpaper", {"wallpaper_id": wallpaper_id})
        self.assertTrue(refreshed["ok"], refreshed)
        self.assertEqual(refreshed["refresh_of"], wallpaper_id)
        self.assertEqual(self.backend.set_calls, [])

        _, applied = self.call(server, "set_wallpaper", {"wallpaper_id": wallpaper_id})
        self.assertTrue(applied["ok"], applied)
        self.assertTrue(applied["applied"])
        self.assertEqual(self.state_current()["wallpaper_id"], wallpaper_id)


if __name__ == "__main__":
    unittest.main()
