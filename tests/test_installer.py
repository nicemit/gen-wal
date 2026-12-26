"""End-to-end tests for install.sh with GitHub, systemd and pip stubbed out.

The real installer script runs in a temporary HOME. ``curl`` serves fixture
release metadata and archives, ``python3 -m venv`` creates a fake environment
whose ``pip`` only records what it was asked to install, and ``systemctl``
records its calls.
"""
from __future__ import annotations

import importlib.util
import json
import os
import pty
import select
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

from src.ai_setup import secret_values

# The fake venv runs the test interpreter, which may itself have the SDK.
TEST_PYTHON_HAS_MCP = importlib.util.find_spec("mcp") is not None
ROOT = Path(__file__).resolve().parent.parent
INSTALLER = ROOT / "install.sh"
RELEASE_FILES = (
    "src",
    "requirements.txt",
    "requirements-mcp.txt",
    "config.example.json",
    "genwal",
    "scripts/genwal-completion.bash",
    "uninstall.sh",
)

CURL_STUB = r'''#!{python}
import json, os, shutil, sys
fixtures = os.environ["FAKE_FIXTURES"]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write("curl " + " ".join(sys.argv[1:]) + "\n")
args = sys.argv[1:]
url = next(a for a in args if a.startswith("http"))
out = args[args.index("-o") + 1] if "-o" in args else None
prefix = "https://api.github.com/repos/nicemit/gen-wal/releases/"
if url.startswith(prefix):
    name = url[len(prefix):]
    path = os.path.join(fixtures, "latest.json" if name == "latest" else name.replace("tags/", "tag-") + ".json")
    if not os.path.exists(path):
        sys.exit(22)
    sys.stdout.write(open(path).read())
    sys.exit(0)
archive = "https://github.com/nicemit/gen-wal/archive/refs/tags/"
if url.startswith(archive) and out:
    path = os.path.join(fixtures, url[len(archive):])
    if not os.path.exists(path):
        sys.exit(22)
    shutil.copy(path, out)
    sys.exit(0)
sys.exit(7)
'''

PYTHON_STUB = r'''#!/bin/bash
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
    echo "venv $3" >> "$FAKE_LOG"
    mkdir -p "$3/bin" "$3/site"
    cat > "$3/bin/python" <<'EOF'
#!/bin/bash
VENV="$(cd "$(dirname "$0")/.." && pwd)"
if [ "$1" = "-m" ] && [ "$2" = "pip" ]; then
    echo "pip $*" >> "$FAKE_LOG"
    case "$*" in
        *requirements-mcp.txt*)
            mkdir -p "$VENV/site/mcp/server"
            touch "$VENV/site/mcp/__init__.py" "$VENV/site/mcp/server/__init__.py" \
                  "$VENV/site/mcp/server/mcpserver.py" ;;
    esac
    exit 0
fi
PYTHONPATH="$VENV/site${PYTHONPATH:+:$PYTHONPATH}" exec "$REAL_PYTHON" "$@"
EOF
    chmod +x "$3/bin/python"
    exit 0
fi
exec "$REAL_PYTHON" "$@"
'''

LOGGING_STUB = '''#!/bin/bash
echo "{name} $*" >> "$FAKE_LOG"
exit 0
'''


def _release_json(tag):
    return json.dumps({"tag_name": tag, "name": tag, "draft": False, "prerelease": False})


def _add_tree(archive, top):
    def skip_cache(info):
        return None if "__pycache__" in info.name else info

    for name in RELEASE_FILES:
        archive.add(ROOT / name, arcname=f"{top}/{name}", filter=skip_cache)


class InstallerSandbox:
    def __init__(self, testcase):
        self.dir = Path(tempfile.mkdtemp(prefix="genwal-installer-"))
        testcase.addCleanup(shutil.rmtree, self.dir, True)
        self.home = self.dir / "home"
        self.bin = self.dir / "bin"
        self.fixtures = self.dir / "fixtures"
        self.log = self.dir / "calls.log"
        for path in (self.home, self.bin, self.fixtures):
            path.mkdir()
        self.log.touch()
        self._stub("curl", CURL_STUB.format(python=sys.executable))
        self._stub("python3", PYTHON_STUB)
        self._stub("systemctl", LOGGING_STUB.format(name="systemctl"))
        self._stub("apt-get", LOGGING_STUB.format(name="apt-get"))
        self._stub("sudo", LOGGING_STUB.format(name="sudo"))

    def _stub(self, name, body):
        path = self.bin / name
        path.write_text(body)
        path.chmod(0o755)

    def publish(self, tag, *, compatible=True, latest=False):
        (self.fixtures / f"tag-{tag}.json").write_text(_release_json(tag))
        if latest:
            (self.fixtures / "latest.json").write_text(_release_json(tag))
        top = f"gen-wal-{tag}"
        with tarfile.open(self.fixtures / f"{tag}.tar.gz", "w:gz") as archive:
            if compatible:
                _add_tree(archive, top)
            else:
                legacy = self.dir / "legacy"
                (legacy / "src").mkdir(parents=True, exist_ok=True)
                (legacy / "requirements.txt").write_text("pillow\n")
                (legacy / "config.example.yaml").write_text("theme: stoic\n")
                (legacy / "src" / "main.py").write_text("print('old')\n")
                archive.add(legacy, arcname=top)

    def env(self, **extra):
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "FAKE_FIXTURES": str(self.fixtures),
            "FAKE_LOG": str(self.log),
            "REAL_PYTHON": sys.executable,
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            # Model lookups during "ai enable" fail fast instead of hitting the network.
            "https_proxy": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "LANG": "C.UTF-8",
        }
        env.update(extra)
        return env

    def run(self, *args, **env):
        # Piping the script into bash is exactly how the public install URL runs it.
        return subprocess.run(
            ["bash", "-s", "--", *args],
            input=INSTALLER.read_bytes(),
            capture_output=True,
            env=self.env(**env),
            cwd=self.dir,
            timeout=180,
        )

    def calls(self):
        return self.log.read_text().splitlines()

    @property
    def install_dir(self):
        return self.home / ".gen-wal"

    @property
    def config(self):
        return json.loads((self.home / ".config/genwal/config.json").read_text())


def output(result):
    return result.stdout.decode() + result.stderr.decode()


class TestInstallerReleaseSelection(unittest.TestCase):
    def setUp(self):
        self.box = InstallerSandbox(self)

    def test_installs_latest_stable_release_by_default(self):
        self.box.publish("genwalv2.0.0", latest=True)
        result = self.box.run("--yes")
        text = output(result)
        self.assertEqual(result.returncode, 0, text)
        self.assertIn("Installing Gen-Wal 2.0.0 (release genwalv2.0.0)", text)
        self.assertEqual(
            (self.box.install_dir / ".genwal-release").read_text().strip(), "genwalv2.0.0"
        )
        self.assertTrue((self.box.install_dir / "src/version.py").exists())
        self.assertTrue((self.box.home / ".local/bin/genwal").exists())
        urls = [line for line in self.box.calls() if line.startswith("curl")]
        self.assertTrue(any("releases/latest" in url for url in urls))
        self.assertTrue(any("archive/refs/tags/genwalv2.0.0.tar.gz" in url for url in urls))
        self.assertFalse(any("main" in url.split("/")[-1] for url in urls))
        timer = (self.box.home / ".config/systemd/user/gen-wal.timer").read_text()
        self.assertIn("OnCalendar=*-*-* 06:30:00", timer)
        self.assertTrue(any("enable --now gen-wal.timer" in c for c in self.box.calls()))

    def test_version_override_uses_existing_tag_convention(self):
        self.box.publish("genwalv2.0.0", latest=True)
        self.box.publish("genwalv2.1.0")
        result = self.box.run("--yes", "--version", "2.1.0")
        self.assertEqual(result.returncode, 0, output(result))
        self.assertIn("Installing Gen-Wal 2.1.0 (release genwalv2.1.0)", output(result))
        self.assertFalse(any("releases/latest" in c for c in self.box.calls()))

    def test_version_from_environment_and_v_prefix(self):
        self.box.publish("genwalv2.1.0")
        result = self.box.run(GENWAL_VERSION="v2.1.0", GENWAL_NONINTERACTIVE="1")
        self.assertEqual(result.returncode, 0, output(result))
        self.assertIn("Gen-Wal 2.1.0", output(result))

    def test_missing_version_fails_without_fallback(self):
        self.box.publish("genwalv2.0.0", latest=True)
        result = self.box.run("--yes", "--version", "9.9.9")
        text = output(result)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("release '9.9.9' was not found", text)
        self.assertIn("https://github.com/nicemit/gen-wal/releases", text)
        calls = self.box.calls()
        self.assertFalse(any("archive" in c for c in calls), calls)
        self.assertFalse(any("releases/latest" in c for c in calls), calls)
        self.assertFalse(self.box.install_dir.exists())

    def test_no_published_release_fails_clearly(self):
        result = self.box.run("--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Could not find a published Gen-Wal release", output(result))
        self.assertFalse(any("archive" in c for c in self.box.calls()))

    def test_incompatible_old_release_is_refused(self):
        self.box.publish("genwalv1.0.0", compatible=False, latest=True)
        result = self.box.run("--yes", "--version", "1.0.0")
        text = output(result)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Gen-Wal 1.0.0 predates this installer", text)
        self.assertFalse(self.box.install_dir.exists())

    def test_unknown_option_and_bad_schedule(self):
        result = self.box.run("--frobnicate")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unknown option", output(result))
        self.box.publish("genwalv2.0.0", latest=True)
        result = self.box.run("--yes", "--schedule", "25:99")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid time", output(result))


class TestInstallerOptionalParts(unittest.TestCase):
    def setUp(self):
        self.box = InstallerSandbox(self)
        self.box.publish("genwalv2.0.0", latest=True)

    def pip_calls(self):
        return [c for c in self.box.calls() if c.startswith("pip")]

    def test_default_install_has_no_mcp_dependencies_and_no_ai(self):
        result = self.box.run("--yes")
        text = output(result)
        self.assertEqual(result.returncode, 0, text)
        pip = self.pip_calls()
        self.assertTrue(any("requirements.txt" in c for c in pip))
        self.assertFalse(any("requirements-mcp.txt" in c for c in pip), pip)
        self.assertFalse((self.box.install_dir / "venv/site/mcp").exists())
        if not TEST_PYTHON_HAS_MCP:
            self.assertIn("MCP         : not installed", text)
            self.assertIn("re-running the installer with --mcp", text)
        config = self.box.config
        self.assertEqual(config["image_provider"], "ai")
        self.assertEqual(config["ai"]["backend"], "openrouter")
        self.assertEqual(config["quote_provider"], "csv")
        self.assertEqual(secret_values(config["ai"]), [])
        self.assertIn("Images      : OpenRouter · bytedance-seed/seedream-5-0-flash (API key not set", text)
        self.assertIn("genwal ai key set --provider openrouter", text)
        config_dir = self.box.home / ".config/genwal"
        self.assertEqual(config_dir.stat().st_mode & 0o777, 0o700)
        self.assertEqual((config_dir / "config.json").stat().st_mode & 0o777, 0o600)

    def test_mcp_flag_installs_and_verifies_sdk(self):
        result = self.box.run("--yes", "--mcp")
        text = output(result)
        self.assertEqual(result.returncode, 0, text)
        self.assertTrue(any("requirements-mcp.txt" in c for c in self.pip_calls()))
        self.assertIn("MCP         : installed", text)
        self.assertIn("MCP server: genwal mcp", text)
        self.assertIn("opencode.json", text)
        self.assertIn("claude mcp add gen-wal --", text)

    def test_mcp_environment_variable(self):
        result = self.box.run(GENWAL_MCP="1", GENWAL_NONINTERACTIVE="1")
        self.assertEqual(result.returncode, 0, output(result))
        self.assertTrue(any("requirements-mcp.txt" in c for c in self.pip_calls()))

    def test_api_key_environment_variables_are_ignored(self):
        result = self.box.run(
            "--yes", OPENROUTER_API_KEY="sk-or-test-key", POLLINATIONS_API_KEY="pk-test-key"
        )
        text = output(result)
        self.assertEqual(result.returncode, 0, text)
        self.assertNotIn("sk-or-test-key", text)
        config_text = (self.box.home / ".config/genwal/config.json").read_text()
        self.assertNotIn("sk-or-test-key", config_text)
        self.assertNotIn("pk-test-key", config_text)
        service = (self.box.home / ".config/systemd/user/gen-wal.service").read_text()
        self.assertNotIn("API_KEY", service)

    def test_provider_option_selects_the_provider_non_interactively(self):
        result = self.box.run("--yes", "--provider", "pollinations")
        self.assertEqual(result.returncode, 0, output(result))
        self.assertEqual(self.box.config["ai"]["backend"], "pollinations")
        self.assertEqual(self.box.config["image_provider"], "ai")
        self.assertIn("Images      : Pollinations · flux (no key: free tier", output(result))
        result = self.box.run("--yes", "--provider", "local")
        self.assertEqual(result.returncode, 0, output(result))
        self.assertEqual(self.box.config["image_provider"], "mesh")
        self.assertEqual(self.box.config["ai"]["backend"], "pollinations")
        bad = self.box.run("--yes", "--provider", "midjourney")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("Unknown image provider", output(bad))

    def test_systemd_runs_the_same_cli_and_config_as_the_terminal(self):
        result = self.box.run("--yes")
        self.assertEqual(result.returncode, 0, output(result))
        service = (self.box.home / ".config/systemd/user/gen-wal.service").read_text()
        self.assertIn(f"ExecStart={self.box.install_dir}/venv/bin/python src/cli.py run", service)
        self.assertIn(f"Environment=XDG_CONFIG_HOME={self.box.home / '.config'}", service)
        wrapper = (self.box.home / ".local/bin/genwal").read_text()
        self.assertIn(f'INSTALL_DIR="{self.box.install_dir}"', wrapper)

    def test_upgrade_preserves_provider_keys_and_settings(self):
        first = self.box.run("--yes")
        self.assertEqual(first.returncode, 0, output(first))
        config_path = self.box.home / ".config/genwal/config.json"
        config = json.loads(config_path.read_text())
        config["image_provider"] = "waves"
        config["ai"] = {
            "backend": "openrouter",
            "api_key": "sk-or-legacy-key",
            "image_model": "custom/model",
            "providers": {"pollinations": {"api_key": "pk-stored-key"}},
        }
        config_path.write_text(json.dumps(config))
        config_path.chmod(0o644)

        self.box.publish("genwalv2.1.0", latest=True)
        second = self.box.run("--yes")
        text = output(second)
        self.assertEqual(second.returncode, 0, text)
        self.assertNotIn("sk-or-legacy-key", text)
        self.assertNotIn("pk-stored-key", text)
        saved = self.box.config
        self.assertEqual(saved["image_provider"], "waves")
        self.assertEqual(saved["ai"]["api_key"], "sk-or-legacy-key")
        self.assertEqual(saved["ai"]["image_model"], "custom/model")
        self.assertEqual(saved["ai"]["providers"]["pollinations"]["api_key"], "pk-stored-key")
        self.assertEqual(config_path.stat().st_mode & 0o777, 0o600)
        self.assertIn("Images      : local procedural backgrounds (waves)", text)

    def test_upgrade_keeps_config_venv_and_schedule(self):
        first = self.box.run("--yes", "--schedule", "07:45")
        self.assertEqual(first.returncode, 0, output(first))
        config_path = self.box.home / ".config/genwal/config.json"
        config = json.loads(config_path.read_text())
        config["composition"]["preset"] = "editorial"
        config_path.write_text(json.dumps(config))
        marker = self.box.install_dir / "venv/keep-me"
        marker.write_text("x")

        self.box.publish("genwalv2.1.0", latest=True)
        second = self.box.run("--yes")
        self.assertEqual(second.returncode, 0, output(second))
        self.assertEqual(
            (self.box.install_dir / ".genwal-release").read_text().strip(), "genwalv2.1.0"
        )
        self.assertTrue(marker.exists())
        self.assertEqual(self.box.config["composition"]["preset"], "editorial")
        timer = (self.box.home / ".config/systemd/user/gen-wal.timer").read_text()
        self.assertIn("OnCalendar=*-*-* 07:45:00", timer)
        self.assertFalse(Path(str(self.box.install_dir) + ".previous").exists())

    def test_installed_cli_reports_version(self):
        result = self.box.run("--yes")
        self.assertEqual(result.returncode, 0, output(result))
        version = subprocess.run(
            [str(self.box.home / ".local/bin/genwal"), "--version"],
            capture_output=True,
            env=self.box.env(),
            timeout=60,
        )
        self.assertEqual(version.returncode, 0, output(version))
        from src.version import __version__

        self.assertEqual(version.stdout.decode().strip(), f"genwal {__version__}")


class TestInstallerPrompts(unittest.TestCase):
    def test_script_has_no_profile_questionnaire(self):
        script = INSTALLER.read_text()
        for removed in ("Mindset", "mindset", "Your name", "FOCUS_CHOICE", "USER_NAME"):
            self.assertNotIn(removed, script)
        self.assertNotIn("git clone", script)
        self.assertNotIn("git pull", script)

    def run_on_terminal(self, box, answers, *args):
        script = box.dir / "install.sh"
        shutil.copy(INSTALLER, script)
        master, slave = pty.openpty()
        slave_name = os.ttyname(slave)

        def controlling_tty():
            os.setsid()
            os.close(os.open(slave_name, os.O_RDWR))

        proc = subprocess.Popen(
            ["bash", str(script), *args],
            stdin=subprocess.DEVNULL,
            stdout=slave,
            stderr=slave,
            env=box.env(),
            cwd=box.dir,
            preexec_fn=controlling_tty,
        )
        os.close(slave)
        transcript = ""
        pending = dict(answers)
        deadline = time.time() + 180
        try:
            while time.time() < deadline:
                ready, _, _ = select.select([master], [], [], 0.5)
                if ready:
                    try:
                        chunk = os.read(master, 4096).decode(errors="replace")
                    except OSError:
                        break
                    if not chunk:
                        break
                    transcript += chunk
                    for prompt in list(pending):
                        if prompt in transcript:
                            os.write(master, (pending.pop(prompt) + "\n").encode())
                elif proc.poll() is not None:
                    break
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=30)
            os.close(master)
        self.assertEqual(proc.returncode, 0, transcript)
        self.assertFalse(pending, f"prompts not shown: {list(pending)}\n{transcript}")
        return transcript

    def test_interactive_prompts_on_a_terminal(self):
        box = InstallerSandbox(self)
        box.publish("genwalv2.0.0", latest=True)
        transcript = self.run_on_terminal(
            box,
            {
                "Install MCP support for AI agents such as OpenCode and Claude Code? [y/N]": "y",
                "Choose an image provider [1]:": "2",
                "Pollinations API key (input hidden, Enter to skip):": "pk-typed-secret-123",
            },
        )
        for removed in ("Mindset", "Your name", "refresh your wallpaper", "When should"):
            self.assertNotIn(removed, transcript)
        self.assertIn("1) OpenRouter (default)", transcript)
        self.assertIn("3) Local procedural backgrounds", transcript)
        self.assertIn("free tier is limited to 1024 px", transcript)
        self.assertNotIn("pk-typed-secret-123", transcript)
        config = json.loads((box.home / ".config/genwal/config.json").read_text())
        self.assertEqual(config["ai"]["backend"], "pollinations")
        self.assertEqual(config["ai"]["providers"]["pollinations"]["api_key"], "pk-typed-secret-123")
        timer = (box.home / ".config/systemd/user/gen-wal.timer").read_text()
        self.assertIn("OnCalendar=*-*-* 06:30:00", timer)
        self.assertTrue(any("requirements-mcp.txt" in c for c in box.calls()))
        self.assertIn("claude mcp add gen-wal", transcript)

    def test_interactive_defaults_choose_openrouter_and_allow_skipping_the_key(self):
        box = InstallerSandbox(self)
        box.publish("genwalv2.0.0", latest=True)
        transcript = self.run_on_terminal(
            box,
            {
                "Install MCP support for AI agents such as OpenCode and Claude Code? [y/N]": "",
                "Choose an image provider [1]:": "",
                "OpenRouter API key (input hidden, Enter to skip):": "",
            },
        )
        self.assertIn("genwal ai key set --provider openrouter", transcript)
        config = json.loads((box.home / ".config/genwal/config.json").read_text())
        self.assertEqual((config["image_provider"], config["ai"]["backend"]), ("ai", "openrouter"))
        self.assertEqual(secret_values(config["ai"]), [])
        self.assertFalse(any("requirements-mcp.txt" in c for c in box.calls()))


class TestInstallerSyntax(unittest.TestCase):
    def test_bash_syntax(self):
        subprocess.run(["bash", "-n", str(INSTALLER)], check=True)

    def test_help(self):
        result = subprocess.run(
            ["bash", str(INSTALLER), "--help"], capture_output=True, timeout=30
        )
        self.assertEqual(result.returncode, 0)
        text = result.stdout.decode()
        for option in ("--version", "--mcp", "--no-mcp", "--provider", "--yes", "GENWAL_MCP"):
            self.assertIn(option, text)
        self.assertNotIn("OPENROUTER_API_KEY", INSTALLER.read_text())
        self.assertNotIn("POLLINATIONS_API_KEY", INSTALLER.read_text())

    def test_published_installer_matches_the_repository_copy(self):
        self.assertEqual((ROOT / "docs" / "install").read_text(), INSTALLER.read_text())


if __name__ == "__main__":
    unittest.main()
