import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class FlatpakBuildTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("dbus-run-session") and shutil.which("dbus-send"),
                         "D-Bus command-line tools are required")
    def test_ci_bus_is_private_and_available_as_system_and_session_bus(self):
        env = dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS="unix:path=/missing-system-bus")
        command = (
            'test "$DBUS_SYSTEM_BUS_ADDRESS" = "$DBUS_SESSION_BUS_ADDRESS" && '
            'dbus-send --system --print-reply --dest=org.freedesktop.DBus '
            '/org/freedesktop/DBus org.freedesktop.DBus.Peer.Ping && '
            'test "$1" = "argument with spaces"'
        )
        result = subprocess.run(
            ["sh", str(ROOT / "flatpak/with-ci-bus.sh"), "sh", "-c",
             command, "sh", "argument with spaces"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_ci_bus_propagates_command_failure(self):
        if not shutil.which("dbus-run-session"):
            self.skipTest("dbus-run-session is required")
        result = subprocess.run(
            ["sh", str(ROOT / "flatpak/with-ci-bus.sh"), "sh", "-c", "exit 42"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 42, result.stderr)

    def test_builds_both_packages_without_rofiles_fuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commands = root / "bin"
            commands.mkdir()
            flatpak = commands / "flatpak"
            flatpak.write_text("#!/bin/sh\nexit 0\n")
            flatpak.chmod(0o755)
            bwrap = commands / "bwrap"
            bwrap.write_text("#!/bin/sh\nexit 0\n")
            bwrap.chmod(0o755)
            builder = commands / "flatpak-builder"
            builder.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$BUILDER_LOG\"\n")
            builder.chmod(0o755)
            log = root / "builder.log"
            env = dict(os.environ, PATH=f"{commands}{os.pathsep}{os.environ['PATH']}", BUILDER_LOG=str(log))
            result = subprocess.run(
                ["sh", str(ROOT / "flatpak/build.sh"), str(root / "output")],
                text=True, capture_output=True, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = log.read_text().splitlines()
            self.assertEqual(len(calls), 2)
            for call in calls:
                self.assertIn("--disable-rofiles-fuse", call.split())
            self.assertIn("PhotoNoiseCleaner.json", calls[0])
            self.assertIn("PhotoNoiseCleaner.Cuda.json", calls[1])

    def test_fails_before_installing_runtimes_when_runner_cannot_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commands = root / "bin"
            commands.mkdir()
            flatpak_log = root / "flatpak.log"
            flatpak = commands / "flatpak"
            flatpak.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$FLATPAK_LOG\"\n")
            flatpak.chmod(0o755)
            bwrap = commands / "bwrap"
            bwrap.write_text("#!/bin/sh\necho 'bwrap: cannot mount proc' >&2\nexit 1\n")
            bwrap.chmod(0o755)
            env = dict(os.environ, PATH=f"{commands}{os.pathsep}{os.environ['PATH']}", FLATPAK_LOG=str(flatpak_log))
            result = subprocess.run(
                ["sh", str(ROOT / "flatpak/build.sh"), str(root / "output")],
                text=True, capture_output=True, env=env,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("bwrap: cannot mount proc", result.stderr)
            self.assertIn("Enable unprivileged user namespaces", result.stderr)
            self.assertFalse(flatpak_log.exists())


if __name__ == "__main__":
    unittest.main()
