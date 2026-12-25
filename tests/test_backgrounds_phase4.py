import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from src.backgrounds import (
    BackgroundError,
    canonical_snapshot_fingerprint,
    load_background_image,
    resolve_local_background,
    resolve_user_file,
    source_fingerprint,
    validate_image_file,
)
from src.desktop.gnome import GnomeBackend
from src.desktop.kde import KdePlasmaBackend
from src.desktop.models import DisplayInfo


def completed(command, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr=stderr)


class RecordingRunner:
    def __init__(self, handler):
        self.handler = handler
        self.commands = []

    def __call__(self, command):
        self.commands.append(list(command))
        return self.handler(list(command))


def write_image(path, color=(30, 70, 110), size=(64, 36), fmt=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size, color)
    image.save(path, format=fmt)
    return str(path)


def gdbus_image_snapshot(image_value):
    return {
        "backend": "kde",
        "display_id": "DP-1",
        "screen": 0,
        "plugin": "org.kde.image",
        "parameters": {"Image": image_value, "FillMode": 2},
    }


class TestKdeBackgroundResolution(unittest.TestCase):
    def _backend(self):
        return KdePlasmaBackend(
            runner=RecordingRunner(lambda cmd: completed(cmd, stdout="()")),
            which=lambda name: f"/usr/bin/{name}",
        )

    def test_local_org_kde_image_resolves_supported_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_image(os.path.join(tmp, "wallpaper.png"), fmt="PNG")
            snapshot = gdbus_image_snapshot(Path(path).as_uri())
            source = self._backend().resolve_background(
                snapshot, DisplayInfo(id="DP-1", index=0, primary=True)
            )
            self.assertTrue(source.supported)
            self.assertEqual(source.kind, "current_desktop")
            self.assertEqual(source.provider, "kde")
            self.assertEqual(source.plugin, "org.kde.image")
            self.assertEqual(source.path, path)
            self.assertEqual((source.width, source.height), (64, 36))
            self.assertEqual(source.format, "PNG")
            self.assertEqual(source.snapshot, snapshot)
            self.assertEqual(source.parameters["Image"], Path(path).as_uri())
            self.assertTrue(source.fingerprint)
            self.assertNotEqual(
                source.fingerprint,
                canonical_snapshot_fingerprint(snapshot),
            )

    def test_dynamic_plugin_is_reported_unsupported_without_flattening(self):
        snapshot = {
            "backend": "kde",
            "display_id": "DP-1",
            "screen": 0,
            "plugin": "org.kde.potd",
            "parameters": {
                "Provider": "bing",
                "UpdateOverMeteredConnection": 1,
                "FillMode": 2,
            },
        }
        source = self._backend().resolve_background(
            snapshot, DisplayInfo(id="DP-1", index=0, primary=True)
        )
        self.assertFalse(source.supported)
        self.assertIsNone(source.path)
        self.assertEqual(source.error, "unsupported_wallpaper_plugin")
        self.assertIn("org.kde.potd", source.message)
        self.assertEqual(source.plugin, "org.kde.potd")
        self.assertEqual(source.parameters, snapshot["parameters"])
        self.assertEqual(source.snapshot, snapshot)
        self.assertEqual(source.display_id, "DP-1")
        self.assertTrue(source.fingerprint)

    def test_remote_image_plugin_source_is_unsupported(self):
        snapshot = gdbus_image_snapshot("https://example.invalid/wall.jpg")
        source = self._backend().resolve_background(snapshot, None)
        self.assertFalse(source.supported)
        self.assertIsNone(source.path)
        self.assertEqual(source.error, "unsupported_remote_source")
        self.assertIn("https", source.message)

    def test_missing_or_invalid_local_source_is_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "missing.jpg")
            source = self._backend().resolve_background(
                gdbus_image_snapshot(Path(missing).as_uri()), None
            )
            self.assertFalse(source.supported)
            self.assertEqual(source.error, "missing_file")
            self.assertEqual(source.plugin, "org.kde.image")

            broken = Path(tmp) / "broken.png"
            broken.write_bytes(b"not an image")
            source = self._backend().resolve_background(
                gdbus_image_snapshot(broken.as_uri()), None
            )
            self.assertFalse(source.supported)
            self.assertEqual(source.error, "invalid_image")
            self.assertIn("decode", source.message.lower())


class TestGnomeBackgroundResolution(unittest.TestCase):
    def test_local_file_uri_resolves_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_image(os.path.join(tmp, "wall.jpeg"), fmt="JPEG")
            snapshot = {
                "backend": "gnome",
                "settings": {"picture-uri": Path(path).as_uri()},
            }
            source = GnomeBackend(env={}).resolve_background(snapshot, None)
            self.assertTrue(source.supported)
            self.assertEqual(source.path, path)
            self.assertEqual(source.provider, "gnome")

    def test_remote_or_empty_uri_is_unsupported(self):
        backend = GnomeBackend(env={})
        remote = {
            "backend": "gnome",
            "settings": {"picture-uri": "https://example.invalid/wall.jpg"},
        }
        source = backend.resolve_background(remote, None)
        self.assertFalse(source.supported)
        self.assertEqual(source.error, "unsupported_remote_source")
        empty = {"backend": "gnome", "settings": {}}
        source = backend.resolve_background(empty, None)
        self.assertFalse(source.supported)
        self.assertEqual(source.error, "unsupported_source")


class TestBackgroundValidationAndFingerprints(unittest.TestCase):
    def test_user_file_validation_and_loading_are_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_image(os.path.join(tmp, "source.jpg"), fmt="JPEG")
            before = Path(path).read_bytes()
            source = resolve_user_file(path)
            self.assertTrue(source.supported)
            self.assertEqual(source.kind, "user_file")
            self.assertEqual(source.provider, "file")
            image = load_background_image(source)
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.size, (64, 36))
            self.assertEqual(Path(path).read_bytes(), before)
            fp = source_fingerprint(None, path)
            self.assertEqual(fp, source_fingerprint(None, path))
            self.assertTrue(fp)

    def test_image_size_pixel_and_format_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_image(os.path.join(tmp, "source.png"), fmt="PNG")
            with self.assertRaises(BackgroundError) as ctx:
                validate_image_file(path, max_bytes=10)
            self.assertEqual(ctx.exception.code, "image_too_large")
            with self.assertRaises(BackgroundError) as ctx:
                validate_image_file(path, max_pixels=100)
            self.assertEqual(ctx.exception.code, "image_too_large")
            bad = Path(tmp) / "wall.bmp"
            Image.new("RGB", (8, 8), (1, 2, 3)).save(bad, format="BMP")
            with self.assertRaises(BackgroundError) as ctx:
                validate_image_file(str(bad))
            self.assertEqual(ctx.exception.code, "unsupported_format")

            source = resolve_local_background(
                str(Path(tmp) / "missing.png"), kind="user_file", provider="file"
            )
            self.assertFalse(source.supported)
            self.assertEqual(source.error, "missing_file")
            with self.assertRaises(BackgroundError):
                load_background_image(source)

    def test_fingerprint_changes_for_snapshot_params_and_same_path_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_image(os.path.join(tmp, "wall.png"), color=(10, 20, 30), fmt="PNG")
            snapshot_a = gdbus_image_snapshot(Path(path).as_uri())
            snapshot_b = dict(snapshot_a)
            snapshot_b["parameters"] = {"Image": Path(path).as_uri(), "FillMode": 6}
            fp_a = source_fingerprint(snapshot_a, path)
            fp_b = source_fingerprint(snapshot_b, path)
            self.assertNotEqual(fp_a, fp_b)

            write_image(path, color=(200, 100, 50), fmt="PNG")
            fp_changed = source_fingerprint(snapshot_a, path)
            self.assertNotEqual(fp_a, fp_changed)


if __name__ == "__main__":
    unittest.main()
