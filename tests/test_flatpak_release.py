import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP = "io.github.tobias_klein.PhotoNoiseCleaner"


class FlatpakReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.build = self.root / "build"
        self.build.mkdir()
        (self.build / f"{APP}.flatpak").write_bytes(b"cpu")
        (self.build / f"{APP}.Cuda.flatpak").write_bytes(b"abcdefghijk")
        self.assets = self.root / "assets"

    def prepare(self, part_bytes):
        env = dict(os.environ, FLATPAK_PART_BYTES=str(part_bytes))
        return subprocess.run(
            ["sh", str(ROOT / "packaging/flatpak/prepare-release.sh"), "v1.2.3",
             str(self.build), str(self.assets)],
            text=True, capture_output=True, env=env,
        )

    def test_splits_only_large_assets_and_hashes_reassembled_bundle(self):
        result = self.prepare(5)
        self.assertEqual(result.returncode, 0, result.stderr)
        cpu = self.assets / "PhotoNoiseCleaner-v1.2.3-CPU-x86_64.flatpak"
        name = "PhotoNoiseCleaner-v1.2.3-CUDA-x86_64.flatpak"
        parts = sorted(self.assets.glob(name + ".part*"))
        self.assertEqual(cpu.read_bytes(), b"cpu")
        self.assertEqual([len(part.read_bytes()) for part in parts], [5, 5, 1])
        self.assertEqual(b"".join(part.read_bytes() for part in parts), b"abcdefghijk")
        checksums = (self.assets / "SHA256SUMS").read_text()
        self.assertIn(f"{hashlib.sha256(b'abcdefghijk').hexdigest()}  {name}", checksums)
        for path in [cpu, *parts]:
            self.assertIn(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}", checksums)

    def test_rejects_nonempty_asset_directory(self):
        self.assets.mkdir()
        (self.assets / "existing").write_text("keep")
        result = self.prepare(5)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.assets / "existing").read_text(), "keep")

    def test_does_not_split_small_bundles(self):
        result = self.prepare(100)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list(self.assets.glob("*.flatpak"))), 2)
        self.assertEqual(len(list(self.assets.glob("*.part*"))), 0)

    def test_missing_bundle_fails_before_creating_assets(self):
        (self.build / f"{APP}.Cuda.flatpak").unlink()
        result = self.prepare(5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing or empty", result.stderr)
        self.assertEqual(list(self.assets.iterdir()), [])

    def test_rejects_tag_that_could_be_treated_as_an_option(self):
        result = subprocess.run(
            ["sh", str(ROOT / "packaging/flatpak/prepare-release.sh"), "-bad",
             str(self.build), str(self.assets)],
            text=True, capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid release version", result.stderr)


if __name__ == "__main__":
    unittest.main()
