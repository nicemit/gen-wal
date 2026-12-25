import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from src.desktop import (
    BACKENDS,
    CAPABILITY_NAMES,
    CAP_APPLY_WALLPAPER,
    CAP_DISPLAY_INFO,
    CAP_MULTIPLE_DISPLAYS,
    CAP_READ_CURRENT_WALLPAPER,
    CAP_RESOLVE_LOCAL_BACKGROUND,
    CAP_RESTORE_CONFIGURATION,
    BackendCapabilityError,
    DisplayInfo,
    GnomeBackend,
    KdePlasmaBackend,
    UnsupportedBackend,
    detect_backend,
    unavailable_capabilities,
)
from src.services.automation_service import AutomationService
from src.services.wallpaper_service import WallpaperService
import src.desktop as desktop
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


def write_image(path, color=(30, 70, 110), size=(320, 180)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")
    return str(path)


class TestBackendCapabilityDeclarations(unittest.TestCase):
    def test_kde_declares_capabilities_and_omits_multidisplay_without_kscreen(self):
        backend = KdePlasmaBackend(which=lambda name: f"/usr/bin/{name}")
        capabilities = backend.get_capabilities()
        for name in CAPABILITY_NAMES:
            self.assertTrue(capabilities[name], name)
        fallback = KdePlasmaBackend(
            which=lambda name: None if name == "kscreen-doctor" else f"/usr/bin/{name}"
        )
        capabilities = fallback.get_capabilities()
        self.assertTrue(capabilities[CAP_READ_CURRENT_WALLPAPER])
        self.assertTrue(capabilities[CAP_APPLY_WALLPAPER])
        self.assertTrue(capabilities[CAP_DISPLAY_INFO])
        self.assertFalse(capabilities[CAP_MULTIPLE_DISPLAYS])

    def test_gnome_declares_global_apply_without_per_display_support(self):
        capabilities = GnomeBackend().get_capabilities()
        self.assertEqual(
            capabilities,
            {
                CAP_READ_CURRENT_WALLPAPER: True,
                CAP_RESOLVE_LOCAL_BACKGROUND: True,
                CAP_APPLY_WALLPAPER: True,
                CAP_RESTORE_CONFIGURATION: True,
                CAP_DISPLAY_INFO: True,
                CAP_MULTIPLE_DISPLAYS: False,
            },
        )

    def test_unsupported_backend_reports_no_capabilities_and_structured_errors(self):
        backend = UnsupportedBackend("XFCE")
        self.assertEqual(backend.get_capabilities(), unavailable_capabilities())
        display = DisplayInfo(id="primary", index=0, primary=True)
        operations = [
            (lambda: backend.get_displays(), CAP_DISPLAY_INFO),
            (lambda: backend.get_snapshot(display), CAP_READ_CURRENT_WALLPAPER),
            (lambda: backend.set_wallpaper("/tmp/x.jpg", display), CAP_APPLY_WALLPAPER),
            (lambda: backend.restore_snapshot({}, display), CAP_RESTORE_CONFIGURATION),
        ]
        for operation, capability in operations:
            with self.subTest(capability=capability):
                with self.assertRaises(BackendCapabilityError) as ctx:
                    operation()
                self.assertEqual(ctx.exception.code, "unsupported_capability")
                self.assertEqual(ctx.exception.capability, capability)
                self.assertEqual(ctx.exception.backend, "unsupported")
        source = backend.resolve_background({})
        self.assertFalse(source.supported)
        self.assertEqual(source.error, "unsupported_capability")

    def test_undeclared_capabilities_fail_closed(self):
        class UndeclaredBackend(FakeBackend):
            id = "undeclared"
            label = "Undeclared"
            CAPABILITIES = {}

        backend = UndeclaredBackend()
        self.assertEqual(backend.get_capabilities(), unavailable_capabilities())

    def test_gnome_backend_rejects_secondary_display_without_calling_gsettings(self):
        backend = GnomeBackend()
        secondary = DisplayInfo(id="DP-2", index=1, name="DP-2")
        with mock.patch("src.desktop.gnome.subprocess.run") as run, mock.patch(
            "src.desktop.gnome.subprocess.check_output"
        ) as check_output:
            for operation in (
                lambda: backend.get_snapshot(secondary),
                lambda: backend.set_wallpaper("/tmp/x.jpg", secondary),
                lambda: backend.restore_snapshot({"settings": {}}, secondary),
            ):
                with self.assertRaises(BackendCapabilityError) as ctx:
                    operation()
                self.assertEqual(ctx.exception.code, "unsupported_capability")
                self.assertEqual(ctx.exception.capability, CAP_MULTIPLE_DISPLAYS)
            run.assert_not_called()
            check_output.assert_not_called()

    def test_backend_registry_supports_custom_backend_without_name_branches(self):
        class CustomSessionBackend(FakeBackend):
            id = "custom"
            label = "Custom"

            def __init__(self, env=None):
                super().__init__()

            @classmethod
            def matches_session(cls, env=None):
                return (env or {}).get("CUSTOM_SESSION") == "1"

            @classmethod
            def is_available(cls, env=None):
                return cls.matches_session(env)

        with mock.patch.dict(BACKENDS, {"custom": CustomSessionBackend}, clear=True):
            self.assertIsNone(detect_backend({"XDG_CURRENT_DESKTOP": "KDE"}))
            found = detect_backend(
                {"XDG_CURRENT_DESKTOP": "KDE", "CUSTOM_SESSION": "1"}
            )
            self.assertIsInstance(found, CustomSessionBackend)
            self.assertIsInstance(
                detect_backend(
                    {"CUSTOM_SESSION": "1"}, preferred="custom"
                ),
                CustomSessionBackend,
            )
            self.assertIsNone(detect_backend({}, preferred="custom"))


class TestServiceCapabilitySafety(unittest.TestCase):
    def _two_displays(self):
        return [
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

    def test_secondary_display_is_rejected_instead_of_applying_globally(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)
            backend = FakeBackend(
                displays=self._two_displays(),
                capabilities={CAP_MULTIPLE_DISPLAYS: False},
            )
            service = WallpaperService(backend=backend)

            applied = service.apply_file("/tmp/right.jpg", display="RIGHT")
            self.assertFalse(applied.applied)
            self.assertEqual(applied.error, "unsupported_capability")
            self.assertEqual(applied.capability, CAP_MULTIPLE_DISPLAYS)
            self.assertEqual(backend.set_calls, [])
            self.assertFalse(Path(values["STATE_PATH"]).exists())

            current = service.get_current_background(display="RIGHT")
            self.assertFalse(current["supported"])
            self.assertEqual(current["error"], "unsupported_capability")
            self.assertEqual(current["capability"], CAP_MULTIPLE_DISPLAYS)

            with self.assertRaises(BackendCapabilityError) as ctx:
                service.create_wallpaper(
                    transient_content={"items": ["No secondary"]},
                    display="RIGHT",
                )
            self.assertEqual(ctx.exception.capability, CAP_MULTIPLE_DISPLAYS)
            with self.assertRaises(BackendCapabilityError) as ctx:
                service.compose_current_wallpaper(
                    transient_content={"items": ["No secondary compose"]},
                    display="RIGHT",
                )
            self.assertEqual(ctx.exception.capability, CAP_MULTIPLE_DISPLAYS)
            with self.assertRaises(BackendCapabilityError) as ctx:
                service.get_display_info(display="RIGHT")
            self.assertEqual(ctx.exception.capability, CAP_MULTIPLE_DISPLAYS)

            restored = service.unset(display="RIGHT")
            self.assertFalse(restored.restored)
            self.assertEqual(restored.reason, "unsupported_capability")
            self.assertEqual(restored.capability, CAP_MULTIPLE_DISPLAYS)
            self.assertEqual(backend.set_calls, [])

            # Listing displays and using the primary/global display still works.
            listed = service.get_display_info()
            self.assertEqual([item["id"] for item in listed], ["LEFT", "RIGHT"])
            primary = service.apply_file("/tmp/left.jpg")
            self.assertTrue(primary.applied, primary.message)
            self.assertEqual(backend.set_calls, [("/tmp/left.jpg", "LEFT")])

    def test_missing_capabilities_return_structured_errors_without_backend_calls(self):
        with isolated_xdg() as (_, values):
            write_config(values, BASE_CONFIG)

            missing_apply = FakeBackend(
                capabilities={CAP_APPLY_WALLPAPER: False}
            )
            service = WallpaperService(backend=missing_apply)
            result = service.apply_file("/tmp/x.jpg")
            self.assertFalse(result.applied)
            self.assertEqual(result.error, "unsupported_capability")
            self.assertEqual(result.capability, CAP_APPLY_WALLPAPER)
            self.assertEqual(missing_apply.set_calls, [])

            missing_restore = FakeBackend(
                capabilities={CAP_RESTORE_CONFIGURATION: False}
            )
            service = WallpaperService(backend=missing_restore)
            result = service.apply_file("/tmp/x.jpg")
            self.assertFalse(result.applied)
            self.assertEqual(result.error, "unsupported_capability")
            self.assertEqual(result.capability, CAP_RESTORE_CONFIGURATION)
            unset = service.unset()
            self.assertFalse(unset.restored)
            self.assertEqual(unset.reason, "unsupported_capability")
            self.assertEqual(unset.capability, CAP_RESTORE_CONFIGURATION)

            missing_read = FakeBackend(
                capabilities={CAP_READ_CURRENT_WALLPAPER: False}
            )
            service = WallpaperService(backend=missing_read)
            current = service.get_current_background()
            self.assertFalse(current["supported"])
            self.assertEqual(current["error"], "unsupported_capability")
            self.assertEqual(current["capability"], CAP_READ_CURRENT_WALLPAPER)
            status = service.get_status()
            self.assertFalse(status.supported)
            self.assertFalse(status.capabilities[CAP_READ_CURRENT_WALLPAPER])
            self.assertIn(CAP_READ_CURRENT_WALLPAPER, status.message)

    def test_missing_display_and_background_resolution_capabilities(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            image = write_image(os.path.join(tmp, "original.png"))
            write_config(values, BASE_CONFIG)

            missing_display = FakeBackend(
                capabilities={CAP_DISPLAY_INFO: False}
            )
            service = WallpaperService(backend=missing_display)
            applied = service.apply_file("/tmp/x.jpg")
            self.assertFalse(applied.applied)
            self.assertEqual(applied.error, "unsupported_capability")
            self.assertEqual(applied.capability, CAP_DISPLAY_INFO)
            with self.assertRaises(BackendCapabilityError) as ctx:
                service.get_display_info()
            self.assertEqual(ctx.exception.capability, CAP_DISPLAY_INFO)
            self.assertFalse(service.get_status().supported)

            missing_resolve = FakeBackend(
                initial={"DISPLAY-1": plain_snapshot(image)},
                capabilities={CAP_RESOLVE_LOCAL_BACKGROUND: False},
            )
            service = WallpaperService(backend=missing_resolve)
            current = service.get_current_background()
            self.assertFalse(current["supported"])
            self.assertEqual(current["error"], "unsupported_capability")
            self.assertEqual(current["capability"], CAP_RESOLVE_LOCAL_BACKGROUND)
            with self.assertRaises(BackendCapabilityError) as ctx:
                service.compose_current_wallpaper(
                    transient_content={"items": ["No compose"]}
                )
            self.assertEqual(ctx.exception.capability, CAP_RESOLVE_LOCAL_BACKGROUND)

    def test_automation_respects_capabilities(self):
        with isolated_xdg() as (_, values), tempfile.TemporaryDirectory() as tmp:
            image = write_image(os.path.join(tmp, "original.png"))
            config = {
                **BASE_CONFIG,
                "automation": {
                    "enabled": True,
                    "delay_minutes": 5,
                    "check_interval_minutes": 5,
                },
            }
            write_config(values, config)
            backend = FakeBackend(
                initial={"DISPLAY-1": plain_snapshot(image)},
                capabilities={CAP_RESOLVE_LOCAL_BACKGROUND: False},
            )
            automation = AutomationService(backend=backend)
            result = automation.check()
            self.assertEqual(result["action"], "unsupported_capability")
            self.assertEqual(result["error"], "unsupported_capability")
            self.assertEqual(result["capability"], CAP_RESOLVE_LOCAL_BACKGROUND)
            self.assertFalse(result["checked"])
            self.assertEqual(backend.set_calls, [])


if __name__ == "__main__":
    unittest.main()
