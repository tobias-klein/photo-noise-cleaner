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
            ["sh", str(ROOT / "packaging/flatpak/with-ci-bus.sh"), "sh", "-c",
             command, "sh", "argument with spaces"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_ci_bus_propagates_command_failure(self):
        if not shutil.which("dbus-run-session"):
            self.skipTest("dbus-run-session is required")
        result = subprocess.run(
            ["sh", str(ROOT / "packaging/flatpak/with-ci-bus.sh"), "sh", "-c", "exit 42"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 42, result.stderr)

    def test_builds_both_packages_without_rofiles_fuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commands = root / "bin"
            commands.mkdir()
            flatpak = commands / "flatpak"
            flatpak.write_text(
                "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$FLATPAK_LOG\"\n"
                "case \"$*\" in *--transition*)\n"
                "touch \"$PHOTO_NOISE_SMOKE_DIR/transition-ready\"\n"
                "while [ ! -e \"$PHOTO_NOISE_SMOKE_DIR/transition-go\" ]; do sleep 0.1; done;;\n"
                "esac\n"
            )
            flatpak.chmod(0o755)
            builder = commands / "flatpak-builder"
            builder.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$BUILDER_LOG\"\n")
            builder.chmod(0o755)
            log = root / "builder.log"
            flatpak_log = root / "flatpak.log"
            env = dict(os.environ, PATH=f"{commands}{os.pathsep}{os.environ['PATH']}",
                       BUILDER_LOG=str(log), FLATPAK_LOG=str(flatpak_log))
            result = subprocess.run(
                ["sh", str(ROOT / "packaging/flatpak/build.sh"), str(root / "output")],
                text=True, capture_output=True, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            flatpak_calls = flatpak_log.read_text().splitlines()
            self.assertEqual([call.split()[0] for call in flatpak_calls[:4]],
                             ["remote-add", "install", "build-init", "build"])
            self.assertIn("--unshare=network", flatpak_calls[3].split())
            self.assertIn("/usr/bin/true", flatpak_calls[3].split())
            self.assertTrue(any("--transition" in call for call in flatpak_calls))
            self.assertTrue(any("PhotoNoiseCleaner.Cuda.flatpak" in call for call in flatpak_calls))
            calls = log.read_text().splitlines()
            self.assertEqual(len(calls), 2)
            for call in calls:
                self.assertIn("--disable-rofiles-fuse", call.split())
            self.assertIn("PhotoNoiseCleaner.json", calls[0])
            self.assertIn("PhotoNoiseCleaner.Cuda.json", calls[1])

    def test_release_tag_is_embedded_only_for_release_builds(self):
        for tag in ("", "v1.2.3"):
            with self.subTest(tag=tag), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                commands = root / "bin"
                commands.mkdir()
                flatpak = commands / "flatpak"
                flatpak.write_text(
                    "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$FLATPAK_LOG\"\n"
                    "case \"$*\" in *--transition*)\n"
                    "touch \"$PHOTO_NOISE_SMOKE_DIR/transition-ready\"\n"
                    "while [ ! -e \"$PHOTO_NOISE_SMOKE_DIR/transition-go\" ]; do sleep 0.1; done;;\n"
                    "esac\n"
                )
                flatpak.chmod(0o755)
                builder = commands / "flatpak-builder"
                builder.write_text(
                    "#!/bin/sh\nlast=\nprevious=\n"
                    "for arg do previous=$last; last=$arg; done\n"
                    "mkdir -p \"$previous/files/share/photo-noise-cleaner\"\n"
                )
                builder.chmod(0o755)
                env = dict(os.environ, PATH=f"{commands}{os.pathsep}{os.environ['PATH']}",
                           FLATPAK_LOG=str(root / "flatpak.log"), PHOTO_NOISE_RELEASE_TAG=tag)
                output = root / "output"
                result = subprocess.run(
                    ["sh", str(ROOT / "packaging/flatpak/build.sh"), str(output)],
                    text=True, capture_output=True, env=env,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                marker = output / "app-build/files/share/photo-noise-cleaner/release-tag"
                self.assertEqual(marker.exists(), bool(tag))
                if tag:
                    self.assertEqual(marker.read_text(), tag + "\n")
                    self.assertIn("build-export", (root / "flatpak.log").read_text())

    def test_fails_before_building_when_runner_cannot_sandbox(self):
        for error in (
            "bwrap: cannot mount proc",
            "bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted",
        ):
            with self.subTest(error=error):
                self.check_sandbox_failure(error)

    def check_sandbox_failure(self, error):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commands = root / "bin"
            commands.mkdir()
            flatpak_log = root / "flatpak.log"
            builder_log = root / "builder.log"
            flatpak = commands / "flatpak"
            flatpak.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$*\" >> \"$FLATPAK_LOG\"\n"
                f"if [ \"$1\" = build ]; then printf '%s\\n' '{error}' >&2; exit 1; fi\n"
            )
            flatpak.chmod(0o755)
            builder = commands / "flatpak-builder"
            builder.write_text("#!/bin/sh\necho called >> \"$BUILDER_LOG\"\n")
            builder.chmod(0o755)
            env = dict(os.environ, PATH=f"{commands}{os.pathsep}{os.environ['PATH']}",
                       FLATPAK_LOG=str(flatpak_log), BUILDER_LOG=str(builder_log))
            result = subprocess.run(
                ["sh", str(ROOT / "packaging/flatpak/build.sh"), str(root / "output")],
                text=True, capture_output=True, env=env,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            self.assertIn("network namespaces", result.stderr)
            self.assertIn("loopback", result.stderr)
            self.assertEqual([call.split()[0] for call in flatpak_log.read_text().splitlines()],
                             ["remote-add", "install", "build-init", "build"])
            self.assertFalse(builder_log.exists())


if __name__ == "__main__":
    unittest.main()
