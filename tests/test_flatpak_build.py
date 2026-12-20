import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class FlatpakBuildTests(unittest.TestCase):
    def test_builds_both_packages_without_rofiles_fuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commands = root / "bin"
            commands.mkdir()
            flatpak = commands / "flatpak"
            flatpak.write_text("#!/bin/sh\nexit 0\n")
            flatpak.chmod(0o755)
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


if __name__ == "__main__":
    unittest.main()
