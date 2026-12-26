import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = str(REPO_ROOT / "src" / "cli.py")


class TestCliCharacterization(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="genwal-cli-test-")
        root = Path(self.tmp.name)
        self.env = os.environ.copy()
        self.env.update(
            {
                "HOME": str(root / "home"),
                "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_DATA_HOME": str(root / "data"),
                "XDG_CACHE_HOME": str(root / "cache"),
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
            self.fail(f"CLI {' '.join(args)} failed:\nstdout={result.stdout}\nstderr={result.stderr}")
        return result

    def test_config_get_returns_fallback_json_and_get_key(self):
        result = self._run("config", "get")
        cfg = json.loads(result.stdout)
        self.assertEqual(cfg["theme"], "minimal")
        self.assertEqual(cfg["image_provider"], "mesh")

        self.assertEqual(self._run("config", "get", "theme").stdout.strip(), "minimal")

        self._run("config", "get", "missing.key")

    def test_config_set_roundtrip_dot_notation_and_string_values(self):
        self._run("config", "set", "layout", "centered")
        self._run("config", "set", "resolution.width", "2560")
        self._run("config", "set", "ai.model", "google/gemma-4-31b-it:free")
        self._run("config", "set", "noise.opacity", "0.4")

        cfg = json.loads(self._run("config", "get").stdout)
        self.assertEqual(cfg["layout"], "centered")
        self.assertEqual(cfg["resolution"]["width"], 2560)
        self.assertEqual(cfg["ai"]["model"], "google/gemma-4-31b-it:free")
        self.assertAlmostEqual(cfg["noise"]["opacity"], 0.4)

    def test_providers_list_shows_builtin_providers(self):
        result = self._run("providers", "list")
        for expected in ("mesh", "gradient", "openrouter", "pollinations", "csv", "system_theme"):
            self.assertIn(expected, result.stdout)
        self.assertIn("Providers (* = in use)", result.stdout)
        self.assertRegex(result.stdout, r"\*\s+mesh\b")
        self.assertRegex(result.stdout, r"\*\s+csv\b")

    def test_doctor_exits_cleanly(self):
        result = self._run("doctor")
        self.assertIn("Running Gen-Wal Diagnostics", result.stdout)

    def test_unset_on_unsupported_desktop_reports_clearly_without_polluting_state(self):
        env = dict(self.env)
        env["XDG_CURRENT_DESKTOP"] = "UnknownDE"
        env["XDG_STATE_HOME"] = str(Path(self.tmp.name) / "state")
        result = subprocess.run(
            [sys.executable, CLI, "unset"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("not fully supported", result.stdout)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
