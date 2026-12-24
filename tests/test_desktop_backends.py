import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from src.desktop.base import BackendError
from src.desktop.gnome import GnomeBackend
from src.desktop.kde import (
    KdePlasmaBackend,
    gvariant_literal,
    params_to_gvariant,
    parse_gdbus_map,
)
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


KSCREEN_JSON = json.dumps(
    {
        "outputs": [
            {
                "name": "DP-2",
                "enabled": True,
                "connected": True,
                "priority": 2,
                "size": {"width": 2560, "height": 1440},
                "pos": {"x": 1920, "y": 0},
                "scale": 1,
            },
            {
                "name": "DP-1",
                "enabled": True,
                "connected": True,
                "priority": 1,
                "size": {"width": 1920, "height": 1080},
                "pos": {"x": 0, "y": 0},
                "scale": 1.25,
            },
            {
                "name": "HDMI-3",
                "enabled": False,
                "connected": True,
                "priority": 3,
                "size": {"width": 800, "height": 600},
                "pos": {"x": 0, "y": 0},
                "scale": 1,
            },
            {
                "name": "DP-9",
                "enabled": True,
                "connected": False,
                "priority": 4,
                "size": {"width": 800, "height": 600},
                "pos": {"x": 0, "y": 0},
                "scale": 1,
            },
        ]
    }
)

BUSCTL_POTD = json.dumps(
    {
        "type": "a{sv}",
        "data": [
            {
                "Color": {"type": "(u)", "data": [4278190080]},
                "ColorDefault": {"type": "(u)", "data": [4278190080]},
                "FillMode": {"type": "i", "data": 2},
                "FillModeDefault": {"type": "i", "data": 0},
                "Provider": {"type": "s", "data": "bing"},
                "ProviderDefault": {"type": "s", "data": "apod"},
                "UpdateOverMeteredConnection": {"type": "i", "data": 1},
                "UpdateOverMeteredConnectionDefault": {"type": "i", "data": 0},
                "wallpaperPlugin": {"type": "s", "data": "org.kde.potd"},
            }
        ],
    }
)

GDBUS_IMAGE = (
    "({'Color': <(uint32 4294967295,)>, 'ColorDefault': <(uint32 4294967295,)>, "
    "'FillMode': <2>, 'FillModeDefault': <2>, 'Image': <'file:///tmp/my%20wall.jpg'>, "
    "'ImageDefault': <''>, 'SlidePaths': <['preferred://wallpaperlocations']>, "
    "'wallpaperPlugin': <'org.kde.image'>},)"
)


class TestKdeBackend(unittest.TestCase):
    def _backend(self, handler, which=lambda name: f"/usr/bin/{name}"):
        runner = RecordingRunner(handler)
        return KdePlasmaBackend(runner=runner, which=which), runner

    def test_get_displays_uses_kscreen_geometry_priority_and_primary_first(self):
        backend, runner = self._backend(
            lambda cmd: completed(cmd, stdout=KSCREEN_JSON)
        )
        displays = backend.get_displays()
        self.assertEqual([d.id for d in displays], ["DP-1", "DP-2"])
        self.assertEqual([d.index for d in displays], [0, 1])
        self.assertTrue(displays[0].primary)
        self.assertFalse(displays[1].primary)
        self.assertEqual((displays[0].width, displays[0].height), (1920, 1080))
        self.assertEqual(displays[0].scale, 1.25)
        self.assertEqual((displays[1].x, displays[1].y), (1920, 0))
        self.assertEqual(runner.commands[0], ["kscreen-doctor", "-j"])

    def test_get_displays_falls_back_to_plasma_screen_zero(self):
        backend, _ = self._backend(
            lambda cmd: completed(cmd, returncode=1, stderr="no kscreen")
        )
        displays = backend.get_displays()
        self.assertEqual(len(displays), 1)
        self.assertEqual(displays[0].index, 0)
        self.assertTrue(displays[0].primary)

    def test_get_snapshot_cleans_defaults_and_reads_potd(self):
        backend, runner = self._backend(
            lambda cmd: completed(cmd, stdout=BUSCTL_POTD)
        )
        display = DisplayInfo(id="DP-1", index=0, primary=True)
        snapshot = backend.get_snapshot(display)
        self.assertEqual(snapshot["plugin"], "org.kde.potd")
        self.assertEqual(snapshot["screen"], 0)
        self.assertEqual(
            snapshot["parameters"],
            {"FillMode": 2, "Provider": "bing", "UpdateOverMeteredConnection": 1},
        )
        self.assertNotIn("Color", snapshot["parameters"])
        self.assertIsNone(backend.path_from_snapshot(snapshot))
        self.assertTrue(any("busctl" in command[0] for command in runner.commands))

    def test_get_snapshot_falls_back_to_gdbus_and_parses_paths(self):
        def handler(cmd):
            if cmd[0] == "busctl":
                return completed(cmd, returncode=1, stderr="busctl missing")
            return completed(cmd, stdout=GDBUS_IMAGE)

        backend, runner = self._backend(handler)
        display = DisplayInfo(id="DP-1", index=0, primary=True)
        snapshot = backend.get_snapshot(display)
        self.assertEqual(snapshot["plugin"], "org.kde.image")
        self.assertEqual(snapshot["parameters"]["Image"], "file:///tmp/my%20wall.jpg")
        self.assertEqual(snapshot["parameters"]["SlidePaths"], ["preferred://wallpaperlocations"])
        self.assertEqual(backend.path_from_snapshot(snapshot), "/tmp/my wall.jpg")
        self.assertTrue(any(cmd[0] == "gdbus" for cmd in runner.commands))

    def test_parse_gdbus_map_handles_scalars_tuples_and_arrays(self):
        parsed = parse_gdbus_map(GDBUS_IMAGE)
        self.assertEqual(parsed["wallpaperPlugin"], "org.kde.image")
        self.assertEqual(parsed["FillMode"], 2)
        self.assertEqual(parsed["Color"], 4294967295)
        self.assertEqual(parsed["SlidePaths"], ["preferred://wallpaperlocations"])

    def test_gvariant_helpers_build_valid_text(self):
        self.assertEqual(gvariant_literal(True), "true")
        self.assertEqual(gvariant_literal(2), "int32 2")
        self.assertEqual(gvariant_literal(4_278_190_080), "uint32 4278190080")
        self.assertEqual(gvariant_literal("a'b"), "'a\\'b'")
        self.assertEqual(gvariant_literal(["x", "y"]), "['x', 'y']")
        text = params_to_gvariant({"Image": "file:///tmp/a.jpg", "FillMode": 2})
        self.assertEqual(
            text,
            "{'Image': <'file:///tmp/a.jpg'>, 'FillMode': <int32 2>}",
        )

    def test_set_wallpaper_uses_plasma_dbus_and_does_not_touch_other_screens(self):
        backend, runner = self._backend(
            lambda cmd: completed(cmd, stdout="()")
        )
        display = DisplayInfo(id="DP-1", index=0, primary=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "wall paper.jpg")
            open(path, "wb").close()
            backend.set_wallpaper(path, display)
        command = runner.commands[-1]
        self.assertEqual(command[0], "gdbus")
        self.assertIn("org.kde.PlasmaShell.setWallpaper", command)
        self.assertIn("org.kde.image", command)
        self.assertIn(f"'Image': <'{PathUri(path)}'>", command[-2])
        self.assertIn("'FillMode': <int32 2>", command[-2])
        self.assertEqual(command[-1], "0")

    def test_restore_snapshot_preserves_plugin_params_and_screen(self):
        backend, runner = self._backend(
            lambda cmd: completed(cmd, stdout="()")
        )
        snapshot = {
            "plugin": "org.kde.potd",
            "screen": 1,
            "parameters": {
                "Provider": "bing",
                "FillMode": 6,
                "Color": int("ff112233", 16),
            },
        }
        display = DisplayInfo(id="DP-2", index=1)
        backend.restore_snapshot(snapshot, display)
        command = runner.commands[-1]
        self.assertIn("org.kde.potd", command)
        self.assertIn("'Color': <'#ff112233'>", command[-2])
        self.assertIn("'FillMode': <int32 6>", command[-2])
        self.assertIn("'Provider': <'bing'>", command[-2])
        self.assertEqual(command[-1], "1")

    def test_set_failure_raises_backend_error_and_missing_gdbus_is_clear(self):
        backend, _ = self._backend(
            lambda cmd: completed(cmd, returncode=1, stderr="dbus error")
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "wall.jpg")
            open(path, "wb").close()
            with self.assertRaises(BackendError) as ctx:
                backend.set_wallpaper(path, DisplayInfo(id="DP-1", index=0))
            self.assertIn("dbus error", str(ctx.exception))

        backend_no_gdbus, _ = self._backend(
            lambda cmd: completed(cmd, returncode=0),
            which=lambda name: None if name == "gdbus" else f"/usr/bin/{name}",
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "wall.jpg")
            open(path, "wb").close()
            with self.assertRaises(BackendError) as ctx:
                backend_no_gdbus.set_wallpaper(path, DisplayInfo(id="DP-1", index=0))
            self.assertIn("gdbus", str(ctx.exception))

    def test_is_available_requires_kde_session_and_dbus_cli(self):
        with mock.patch("src.desktop.kde.shutil.which", return_value="/usr/bin/gdbus"):
            self.assertTrue(KdePlasmaBackend.is_available({"XDG_CURRENT_DESKTOP": "KDE"}))
            self.assertFalse(KdePlasmaBackend.is_available({"XDG_CURRENT_DESKTOP": "GNOME"}))
        with mock.patch("src.desktop.kde.shutil.which", return_value=None):
            self.assertFalse(KdePlasmaBackend.is_available({"XDG_CURRENT_DESKTOP": "KDE"}))


def PathUri(path):
    from pathlib import Path

    return Path(path).as_uri()


class TestGnomeBackend(unittest.TestCase):
    def test_get_displays_parses_xrandr_primary_and_multimonitor(self):
        xrandr = (
            "DP-2 connected 2560x1440+1920+0 (normal left inverted right x axis y axis)\n"
            "DP-1 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis)\n"
        )
        with mock.patch("src.desktop.gnome.subprocess.run", return_value=completed(["xrandr"], stdout=xrandr)):
            displays = GnomeBackend().get_displays()
        self.assertEqual([d.id for d in displays], ["DP-1", "DP-2"])
        self.assertEqual([d.index for d in displays], [0, 1])
        self.assertTrue(displays[0].primary)
        self.assertEqual((displays[0].width, displays[0].height), (1920, 1080))
        self.assertEqual((displays[1].x, displays[1].y), (1920, 0))

    def test_snapshot_restore_and_path_extraction(self):
        values = {
            "picture-uri": "'file:///tmp/old%20wall.jpg'",
            "picture-uri-dark": "'file:///tmp/old%20wall.jpg'",
            "picture-options": "'zoom'",
            "primary-color": "'#000000'",
            "secondary-color": "'#ffffff'",
            "color-shading-type": "'solid'",
        }

        def check_output(command, text=True):
            key = command[-1]
            return values[key] + "\n"

        with mock.patch("src.desktop.gnome.subprocess.check_output", side_effect=check_output):
            snapshot = GnomeBackend().get_snapshot(DisplayInfo(id="primary", index=0))
        self.assertEqual(snapshot["settings"]["picture-options"], "zoom")
        self.assertEqual(GnomeBackend().path_from_snapshot(snapshot), "/tmp/old wall.jpg")

        calls = []
        def fake_run(command, check=False):
            calls.append(command)

        with mock.patch("src.desktop.gnome.subprocess.run", side_effect=fake_run):
            GnomeBackend().restore_snapshot(snapshot, DisplayInfo(id="primary", index=0))
        self.assertIn(["gsettings", "set", "org.gnome.desktop.background", "picture-options", "zoom"], calls)
        self.assertIn(["gsettings", "set", "org.gnome.desktop.background", "picture-uri", "file:///tmp/old%20wall.jpg"], calls)

    def test_unsupported_when_no_settings_and_availability(self):
        with mock.patch("src.desktop.gnome.subprocess.check_output", side_effect=OSError("no gsettings")):
            with self.assertRaises(BackendError):
                GnomeBackend().get_snapshot(DisplayInfo(id="primary", index=0))

        with mock.patch("src.desktop.gnome.shutil.which", return_value="/usr/bin/gsettings"):
            self.assertTrue(GnomeBackend.is_available({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}))
            self.assertFalse(GnomeBackend.is_available({"XDG_CURRENT_DESKTOP": "KDE"}))
        with mock.patch("src.desktop.gnome.shutil.which", return_value=None):
            self.assertFalse(GnomeBackend.is_available({"XDG_CURRENT_DESKTOP": "GNOME"}))


if __name__ == "__main__":
    unittest.main()
