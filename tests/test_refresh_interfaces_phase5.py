import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from PIL import Image

from src import cli
from src.desktop import CAP_RESOLVE_LOCAL_BACKGROUND
from src.services.wallpaper_catalog import WallpaperCatalog
from src.services.wallpaper_service import WallpaperService
from tests.fakes import FakeBackend, plain_snapshot
from tests.helpers import isolated_xdg, write_config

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


class TestCliRefreshPhase5(unittest.TestCase):
    def test_refresh_help_lists_wallpaper_id_display_and_json(self):
        import subprocess

        proc = subprocess.run(
            [sys.executable, "src/cli.py", "refresh", "--help"],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        output = proc.stdout
        self.assertIn("wallpaper_id", output)
        self.assertIn("--display", output)
        self.assertIn("--json", output)
        self.assertIn("without applying", output)

    def test_refresh_json_uses_service_and_never_applies(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            first = write_image(os.path.join(tmp, "first.png"))
            second = write_image(
                os.path.join(tmp, "second.png"), color=(50, 60, 70)
            )
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(first)})
            service = WallpaperService(backend=backend)
            created = service.create_wallpaper(
                transient_content={"items": ["CLI refresh content"]},
                background={"kind": "current_desktop"},
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            output = io.StringIO()
            with mock.patch(
                "src.services.wallpaper_service.detect_backend",
                return_value=backend,
            ), mock.patch.object(
                sys,
                "argv",
                [
                    "genwal",
                    "refresh",
                    created.wallpaper_id,
                    "--display",
                    "DISPLAY-1",
                    "--json",
                ],
            ), redirect_stdout(output):
                cli.main()
            payload = json.loads(output.getvalue())
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["refreshed"])
            self.assertFalse(payload["applied"])
            self.assertNotEqual(payload["wallpaper_id"], created.wallpaper_id)
            self.assertEqual(payload["refresh_of"], created.wallpaper_id)
            self.assertEqual(payload["application_status"], "not_applied")
            self.assertTrue(os.path.isfile(payload["path"]))
            self.assertEqual(payload["background"]["path"], second)
            self.assertEqual(payload["adjustments"]["layout_reused"], True)
            self.assertEqual(backend.set_calls, [])
            self.assertFalse(Path(values["STATE_PATH"]).exists())

    def test_refresh_human_output(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            first = write_image(os.path.join(tmp, "first.png"))
            second = write_image(
                os.path.join(tmp, "second.png"), color=(40, 50, 60)
            )
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(first)})
            service = WallpaperService(backend=backend)
            created = service.create_wallpaper(
                transient_content={"items": ["Human output"]},
                background={"kind": "current_desktop"},
            )
            backend.force_snapshot("DISPLAY-1", plain_snapshot(second))
            output = io.StringIO()
            with mock.patch(
                "src.services.wallpaper_service.detect_backend",
                return_value=backend,
            ), mock.patch.object(
                sys,
                "argv",
                ["genwal", "refresh", created.wallpaper_id],
            ), redirect_stdout(output):
                cli.main()
            text = output.getvalue()
            self.assertIn("Refreshed wallpaper", text)
            self.assertIn("Not applied to the desktop.", text)
            self.assertEqual(backend.set_calls, [])

    def test_refresh_structured_errors_and_exit_codes(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            write_config(values, BASE_CONFIG)
            first = write_image(os.path.join(tmp, "first.png"))
            backend = FakeBackend(initial={"DISPLAY-1": plain_snapshot(first)})
            service = WallpaperService(backend=backend)
            created = service.create_wallpaper(
                transient_content={"items": ["Refresh errors"]},
                background={"kind": "current_desktop"},
            )

            # Missing wallpaper ID in JSON mode.
            output = io.StringIO()
            with mock.patch(
                "src.services.wallpaper_service.detect_backend",
                return_value=backend,
            ), mock.patch.object(
                sys,
                "argv",
                ["genwal", "refresh", "wp_0000000000000000", "--json"],
            ), redirect_stdout(output):
                with self.assertRaises(SystemExit) as ctx:
                    cli.main()
            self.assertEqual(ctx.exception.code, 1)
            payload = json.loads(output.getvalue())
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"], "wallpaper_not_found")

            # Legacy/missing plan error, human mode writes to stderr.
            WallpaperCatalog().update(created.wallpaper_id, content_plan=None)
            stderr = io.StringIO()
            with mock.patch(
                "src.services.wallpaper_service.detect_backend",
                return_value=backend,
            ), mock.patch.object(
                sys,
                "argv",
                ["genwal", "refresh", created.wallpaper_id],
            ), redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as ctx:
                    cli.main()
            self.assertEqual(ctx.exception.code, 1)
            self.assertIn("content plan", stderr.getvalue())

            # Unsupported backend capability is structured.
            limited = FakeBackend(
                initial={"DISPLAY-1": plain_snapshot(first)},
                capabilities={CAP_RESOLVE_LOCAL_BACKGROUND: False},
            )
            limited_service = WallpaperService(backend=limited)
            generated = limited_service.create_wallpaper(
                transient_content={"items": ["Limited backend"]},
                background={"kind": "generated"},
            )
            output = io.StringIO()
            with mock.patch(
                "src.services.wallpaper_service.detect_backend",
                return_value=limited,
            ), mock.patch.object(
                sys,
                "argv",
                ["genwal", "refresh", generated.wallpaper_id, "--json"],
            ), redirect_stdout(output):
                with self.assertRaises(SystemExit) as ctx:
                    cli.main()
            self.assertEqual(ctx.exception.code, 1)
            payload = json.loads(output.getvalue())
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"], "unsupported_capability")
            self.assertEqual(payload["capability"], CAP_RESOLVE_LOCAL_BACKGROUND)
            self.assertEqual(limited.set_calls, [])


if __name__ == "__main__":
    unittest.main()
