"""Opt-in live KDE Plasma integration test.

Run on a real Plasma session with:

    GENWAL_KDE_INTEGRATION=1 python3 -m unittest tests.test_kde_integration -v

The test applies a temporary generated wallpaper to the primary display and
restores the wallpaper that was active before; it is skipped otherwise.
"""
from __future__ import annotations

import os
import tempfile
import unittest

from src.desktop.kde import KdePlasmaBackend
from src.services.state import StateStore
from src.services.wallpaper_service import WallpaperService

CONFIG = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": 42,
    "resolution": {"width": 640, "height": 360},
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "color_mode": "balanced",
}


@unittest.skipUnless(
    os.environ.get("GENWAL_KDE_INTEGRATION") == "1",
    "set GENWAL_KDE_INTEGRATION=1 to run live KDE integration test",
)
class TestKdeLiveIntegration(unittest.TestCase):
    def test_preview_apply_and_safe_unset_on_primary_display(self):
        backend = KdePlasmaBackend()
        if not backend.is_available():
            self.skipTest("KDE Plasma backend is not available in this session")
        primary = backend.primary_display()
        if primary is None:
            self.skipTest("No KDE display available")
        original = backend.get_snapshot(primary)

        with tempfile.TemporaryDirectory(prefix="genwal-kde-it-") as tmp:
            store = StateStore(os.path.join(tmp, "state.json"))
            service = WallpaperService(
                backend=backend,
                state_store=store,
                history_dir=tmp,
                config_loader=lambda: dict(CONFIG),
            )
            preview = service.preview(log=False)
            try:
                # Preview must not alter the active wallpaper configuration.
                self.assertEqual(backend.get_snapshot(primary), original)
                self.assertFalse(
                    service.get_status().applied_by_genwal,
                    "preview must not mark a wallpaper as applied",
                )

                applied = service.apply(preview)
                self.assertTrue(applied.applied, applied.message)
                self.assertEqual(applied.backend, "kde")
                self.assertEqual(applied.display_id, primary.id)
                self.assertEqual(
                    backend.path_from_snapshot(backend.get_snapshot(primary)),
                    os.path.abspath(preview.path),
                )
                status = service.get_status()
                self.assertTrue(status.applied_by_genwal)
                self.assertTrue(status.previous_available)

                unset = service.unset()
                self.assertTrue(unset.restored, unset.message)
                restored = backend.get_snapshot(primary)
                self.assertEqual(
                    restored["plugin"], original["plugin"],
                    "restore must reopen the original wallpaper plugin",
                )
                self.assertEqual(
                    restored["parameters"], original["parameters"],
                    "restore must preserve the original wallpaper parameters",
                )
                self.assertFalse(service.get_status().applied_by_genwal)
            finally:
                # Always try to put the user's wallpaper back if anything failed.
                try:
                    current = backend.get_snapshot(primary)
                    if backend.path_from_snapshot(current) == os.path.abspath(preview.path):
                        backend.restore_snapshot(original, primary)
                except Exception:
                    pass
                if os.path.exists(preview.path):
                    os.remove(preview.path)


if __name__ == "__main__":
    unittest.main()
