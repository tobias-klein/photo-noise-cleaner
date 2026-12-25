import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import cuda_installer as cuda


class CudaInstallerTests(unittest.TestCase):
    def setUp(self):
        self.tag = "v1.2.3"
        self.name = f"PhotoNoiseCleaner-{self.tag}-CUDA-x86_64.flatpak"
        self.url = "https://github.com/tobias-klein/photo_noise_cleaner/releases/download/v1.2.3/"

    def test_import_does_not_require_unix_pty_module(self):
        with mock.patch.dict(sys.modules, {"pty": None}):
            importlib.reload(cuda)

    def item(self, name, size=1, **overrides):
        return dict({"name": name, "size": size, "state": "uploaded",
                     "browser_download_url": self.url + name}, **overrides)

    def discover(self, items, checksum_names=None, **overrides):
        release = {"tag_name": self.tag, "draft": False, "assets": items}
        release.update(overrides)
        if checksum_names is None:
            checksum_names = [self.name] + [item["name"] for item in items
                                             if item["name"].startswith(self.name + ".part")]
        sums = "".join(f"{'a' * 64}  {name}\n" for name in checksum_names).encode()
        def read(url, limit):
            return json.dumps(release).encode() if url.startswith(cuda.API) else sums
        with mock.patch.object(cuda, "_read_limited", side_effect=read):
            return cuda.discover(self.tag)

    def test_discovers_single_bundle_and_ordered_parts(self):
        sums = self.item("SHA256SUMS")
        release = self.discover([self.item(self.name, 5), sums])
        self.assertEqual([p.name for p in release.parts], [self.name])
        release = self.discover([self.item(self.name + ".part001"), sums,
                                 self.item(self.name + ".part000")])
        self.assertEqual([p.name for p in release.parts],
                         [self.name + ".part000", self.name + ".part001"])

    def test_rejects_missing_ambiguous_or_unpublished_assets(self):
        sums = self.item("SHA256SUMS")
        for items in (
            [self.item(self.name)],
            [self.item(self.name + ".part001"), sums],
            [self.item(self.name), self.item(self.name + ".part000"), sums],
            [self.item(self.name, state="new"), sums],
            [self.item(self.name, browser_download_url="https://attacker.example/file"), sums],
        ):
            with self.subTest(items=items):
                self.assertIsNone(self.discover(items))
        self.assertIsNone(self.discover([self.item(self.name), sums], tag_name="v2"))
        self.assertIsNone(self.discover([self.item(self.name), sums], draft=True))
        self.assertIsNone(self.discover(
            [self.item(self.name + ".part000"), sums],
            checksum_names=[self.name, self.name + ".part000", self.name + ".part001"],
        ))
        with self.assertRaisesRegex(RuntimeError, "Duplicate"):
            self.discover([self.item(self.name), self.item(self.name), sums])

    def test_release_not_found_is_not_an_offer(self):
        error = HTTPError(cuda.API, 404, "not found", {}, None)
        with mock.patch.object(cuda, "_read_limited", side_effect=error):
            self.assertIsNone(cuda.discover(self.tag))

    def test_release_gate_and_nvidia_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "release-tag"
            with mock.patch.object(cuda, "RELEASE_TAG", marker), \
                 mock.patch.object(cuda, "CUDA_EXTENSION", root / "cuda"), \
                 mock.patch.dict(os.environ, {"FLATPAK_ID": cuda.FLATPAK_ID}), \
                 mock.patch.object(cuda, "has_nvidia_device", return_value=True), \
                 mock.patch.object(cuda, "read_flatpak_info", return_value={"Instance": {"arch": "x86_64"}}):
                self.assertIsNone(cuda.eligible())
                marker.write_text(self.tag)
                self.assertEqual(cuda.eligible(), self.tag)
                (root / "cuda/python").mkdir(parents=True)
                with self.assertRaisesRegex(RuntimeError, "incompatible"):
                    cuda.eligible()
                (root / "cuda/abi-1").touch()
                with self.assertRaisesRegex(RuntimeError, "incomplete"):
                    cuda.eligible()
                for package in ("torch", "torchvision"):
                    package_dir = root / "cuda/python" / package
                    package_dir.mkdir()
                    (package_dir / "__init__.py").touch()
                self.assertIsNone(cuda.eligible())
            with mock.patch.dict(os.environ, {"FLATPAK_ID": "different"}), \
                 mock.patch.object(cuda, "RELEASE_TAG", marker):
                self.assertIsNone(cuda.release_tag())

    def test_downloads_and_checks_split_bundle(self):
        content = {self.name + ".part000": b"abc", self.name + ".part001": b"defg"}
        items = [self.item(name, len(data)) for name, data in content.items()]
        release = self.discover(items + [self.item("SHA256SUMS")])
        hashes = {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}
        hashes[self.name] = hashlib.sha256(b"abcdefg").hexdigest()
        sums = "".join(f"{digest}  {name}\n" for name, digest in hashes.items()).encode()
        events = []
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(cuda, "_read_limited", return_value=sums), \
             mock.patch.object(cuda, "open_url", side_effect=lambda url: io.BytesIO(content[url.rsplit("/", 1)[-1]])):
            path = cuda.download(release, tmp, threading.Event(), lambda *args: events.append(args))
            self.assertEqual(path.read_bytes(), b"abcdefg")
        self.assertEqual(events[-1], (7, 7))

    def test_download_rejects_bad_checksum_missing_checksum_and_cancellation(self):
        item = self.item(self.name, 3)
        release = self.discover([item, self.item("SHA256SUMS")])
        bad = f"{'0' * 64}  {self.name}\n".encode()
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(cuda, "_read_limited", return_value=bad), \
             mock.patch.object(cuda, "open_url", return_value=io.BytesIO(b"abc")):
            with self.assertRaisesRegex(RuntimeError, "verification failed"):
                cuda.download(release, tmp, threading.Event(), lambda *_: None)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(cuda, "_read_limited", return_value=b""):
            with self.assertRaisesRegex(RuntimeError, "missing required"):
                cuda.download(release, tmp, threading.Event(), lambda *_: None)
        cancel = threading.Event()
        cancel.set()
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(cuda, "_read_limited", return_value=bad):
            with self.assertRaises(cuda.Cancelled):
                cuda.download(release, tmp, cancel, lambda *_: None)

    def test_checksum_file_rejects_duplicate_and_unsafe_names(self):
        digest = "a" * 64
        with self.assertRaisesRegex(RuntimeError, "Duplicate"):
            cuda.parse_checksums(f"{digest}  x\n{digest}  x\n".encode())
        with self.assertRaisesRegex(RuntimeError, "Invalid"):
            cuda.parse_checksums(f"{digest}  ../x\n".encode())

    def test_installation_matches_running_deployment_not_just_name(self):
        commit = "a" * 64
        instance = {"app-path": f"/system/app/{commit}/files", "app-commit": commit,
                    "arch": "x86_64", "branch": "stable"}
        listing = (f"{cuda.FLATPAK_ID}\tx86_64\tstable\tuser\n"
                   f"{cuda.FLATPAK_ID}\tx86_64\tstable\tsystem\n")

        def host(command, **_):
            if command[1] == "list":
                return mock.Mock(stdout=listing)
            return mock.Mock(stdout="/system/app/" + commit if "--system" in command else "/user/app/other")

        with mock.patch.object(cuda, "read_flatpak_info", return_value={"Instance": instance}), \
             mock.patch.object(cuda, "_host", side_effect=host):
            self.assertEqual(cuda.installation(), cuda.Installation("--system", commit, "x86_64", "stable"))

    def test_worker_preserves_runtime_filesystem_and_device_overrides(self):
        context = {"filesystems": r"home;/tmp/input:ro;!xdg-download;/tmp/a\;b;", "devices": "all;!dri;"}
        with mock.patch.object(cuda, "read_flatpak_info", return_value={"Context": context}):
            self.assertEqual(cuda.worker_permissions(), [
                "--filesystem=home", "--filesystem=/tmp/input:ro", "--nofilesystem=xdg-download",
                "--filesystem=/tmp/a;b",
                "--device=all", "--nodevice=dri",
            ])

    def test_invalid_bundle_is_rejected_before_install(self):
        release = self.discover([self.item(self.name), self.item("SHA256SUMS")])
        target = cuda.Installation("--user", "a" * 64, "x86_64", "stable")
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"XDG_CACHE_HOME": tmp}), \
             mock.patch.object(cuda, "installation", return_value=target), \
             mock.patch.object(cuda, "download", return_value=Path(tmp) / "bundle"), \
             mock.patch.object(cuda, "validate_bundle_ref", side_effect=RuntimeError("wrong ref")), \
             mock.patch.object(cuda, "run_install") as install:
            with self.assertRaisesRegex(RuntimeError, "wrong ref"):
                cuda.install(release, threading.Event(), lambda *_: None, lambda *_: None)
            install.assert_not_called()
            self.assertEqual(list(Path(tmp).iterdir()), [])

    @unittest.skipUnless(shutil.which("flatpak"), "Flatpak is required to build a test bundle")
    def test_reads_real_flatpak_bundle_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build = root / "extension"
            (build / "files").mkdir(parents=True)
            (build / "files/abi-1").touch()
            (build / "metadata").write_text(
                f"[Runtime]\nname={cuda.FLATPAK_ID}.Cuda\n"
                "runtime=org.freedesktop.Platform/x86_64/25.08\n"
                "sdk=org.freedesktop.Sdk/x86_64/25.08\n\n"
                f"[ExtensionOf]\nref=app/{cuda.FLATPAK_ID}/x86_64/stable\n"
                "runtime=org.freedesktop.Platform/x86_64/25.08\n"
            )
            repository = root / "repo"
            bundle = root / "extension.flatpak"
            subprocess.run(["flatpak", "build-export", "--runtime", str(repository), str(build), "1"],
                           check=True, capture_output=True)
            subprocess.run(["flatpak", "build-bundle", "--runtime", str(repository), str(bundle),
                            cuda.FLATPAK_ID + ".Cuda", "1"], check=True, capture_output=True)
            cuda.validate_bundle_ref(bundle)
            with mock.patch.object(cuda, "EXTENSION_REF", "runtime/wrong.Extension/x86_64/1"):
                with self.assertRaisesRegex(RuntimeError, "not the expected"):
                    cuda.validate_bundle_ref(bundle)

    def test_install_allows_polkit_and_reports_failures(self):
        target = cuda.Installation("--system", "a" * 64, "x86_64", "stable")
        with mock.patch.object(cuda, "_run_interactive_install") as launch:
            cuda.run_install(Path("/tmp/bundle"), target, threading.Event())
        command = launch.call_args.args[0]
        self.assertIn("--system", command)
        self.assertIn("--env=LC_ALL=C", command)
        self.assertNotIn("--assumeyes", command)
        self.assertNotIn("--noninteractive", command)

    def test_interactive_install_confirms_only_expected_prompt(self):
        prompt = "Proceed with these changes to the user installation? [Y/n]: "
        cuda._run_interactive_install(
            ["sh", "-c", f"test -t 0 && test -t 1 && printf '%s' '{prompt}' && "
             "read -r answer && test \"$answer\" = y"],
            threading.Event(),
        )
        with self.assertRaisesRegex(RuntimeError, "unexpected confirmation"):
            cuda._run_interactive_install(
                ["sh", "-c", "printf 'Install something else? [y/N]: '; read -r answer"],
                threading.Event(),
            )
        with self.assertRaisesRegex(RuntimeError, "unexpected confirmation"):
            cuda._run_interactive_install(
                ["sh", "-c", f"printf '%s' '{prompt}'; read -r answer; "
                 f"printf '%s' '{prompt}'; read -r answer"],
                threading.Event(),
            )
        with self.assertRaisesRegex(RuntimeError, "graphical authorization"):
            cuda._run_interactive_install(
                ["sh", "-c", "printf 'Password: '; read -r password"],
                threading.Event(),
            )
        with self.assertRaisesRegex(RuntimeError, "Not authorized"):
            cuda._run_interactive_install(
                ["sh", "-c", "printf 'Not authorized'; exit 1"], threading.Event()
            )

    def test_cancelling_flatpak_install_terminates_process(self):
        cancel = threading.Event()
        timer = threading.Timer(0.1, cancel.set)
        process = []
        popen = subprocess.Popen

        def launch(*args, **kwargs):
            child = popen(*args, **kwargs)
            process.append(child)
            return child

        timer.start()
        try:
            with mock.patch.object(cuda.subprocess, "Popen", side_effect=launch):
                with self.assertRaises(cuda.Cancelled):
                    cuda._run_interactive_install(["sleep", "30"], cancel)
        finally:
            timer.cancel()
            timer.join()
        self.assertIsNotNone(process[0].poll())
        cancel.set()
        with mock.patch.object(cuda.subprocess, "Popen") as launch:
            with self.assertRaises(cuda.Cancelled):
                cuda._run_interactive_install(["sleep", "30"], cancel)
        launch.assert_not_called()

    def test_unsafe_redirects_and_tags_are_rejected(self):
        self.assertFalse(cuda._allowed_url("https://github.com.evil.example/file"))
        self.assertFalse(cuda._allowed_url("http://github.com/file"))
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(cuda, "RELEASE_TAG", Path(tmp) / "release-tag"), \
             mock.patch.dict(os.environ, {"FLATPAK_ID": cuda.FLATPAK_ID}):
            cuda.RELEASE_TAG.write_text("../v1")
            with self.assertRaisesRegex(ValueError, "Invalid"):
                cuda.release_tag()


if __name__ == "__main__":
    unittest.main()
