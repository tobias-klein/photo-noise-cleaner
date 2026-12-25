import re
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]


class WindowsReleaseTests(unittest.TestCase):
    def test_windows_icon_is_generated_from_shared_svg_in_multiple_sizes(self):
        script = ROOT / "packaging/installer/windows/create_icon.py"
        with tempfile.TemporaryDirectory() as temp:
            icon = Path(temp) / "PhotoNoiseCleaner.ico"
            subprocess.run([sys.executable, str(script), str(icon)], check=True)
            with Image.open(icon) as image:
                self.assertEqual(image.format, "ICO")
                self.assertEqual(image.ico.sizes(), {
                    (16, 16), (24, 24), (32, 32), (48, 48),
                    (64, 64), (128, 128), (256, 256),
                })
                for size in image.ico.sizes():
                    self.assertIsNotNone(image.ico.getimage(size).getbbox(), size)
        workflow = (ROOT / ".github/workflows/release.yml").read_text()
        self.assertIn("python packaging/installer/windows/create_icon.py $env:PHOTO_NOISE_WINDOWS_ICON", workflow)
        self.assertIn('Copy-Item (Join-Path $env:RUNNER_TEMP "PhotoNoiseCleaner.ico")', workflow)
        installer = (ROOT / "packaging/installer/windows/PhotoNoiseCleaner.iss").read_text()
        self.assertIn(r"SetupIconFile=stage\PhotoNoiseCleaner\PhotoNoiseCleaner.ico", installer)

    def test_windows_icon_generation_rejects_invalid_svg(self):
        create_icon = runpy.run_path(str(ROOT / "packaging/installer/windows/create_icon.py"))["create_icon"]
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "Cannot load SVG icon"):
                create_icon(Path(temp) / "missing.svg", Path(temp) / "icon.ico")

    def test_release_workflow_stages_and_verifies_release_tag(self):
        workflow = (ROOT / ".github/workflows/release.yml").read_text()
        windows = workflow.split("\n  flatpak:", 1)[0]
        self.assertIn('RELEASE_TAG: ${{ github.event.release.tag_name }}', windows)
        self.assertIn('"$stage\\PhotoNoiseCleaner\\release-tag", "$env:RELEASE_TAG`n"', windows)
        self.assertIn('PHOTO_NOISE_RELEASE_TAG: ${{ github.event.release.tag_name }}', windows)
        self.assertIn('-ArgumentList "--self-test" -RedirectStandardInput $stdin', windows)
        self.assertIn("-RedirectStandardOutput $stdout -RedirectStandardError $stderr -Wait -PassThru", windows)
        self.assertIn("if ($process.ExitCode -ne 0)", windows)
        installer = (ROOT / "packaging/installer/windows/PhotoNoiseCleaner.iss").read_text()
        self.assertIn('Source: "stage\\PhotoNoiseCleaner\\*"', installer)

    def test_packaged_self_test_requires_and_checks_release_version(self):
        launcher = runpy.run_path(str(ROOT / "src/windows_launcher.py"))
        gui = types.ModuleType("denoise_gui")
        gui.application_release_tag = mock.Mock(return_value="v0.0.4")
        with mock.patch.dict(sys.modules, {"denoise_gui": gui}):
            self.assertEqual(launcher["verify_release_version"]("v0.0.4"), "v0.0.4")
            with self.assertRaisesRegex(RuntimeError, "version mismatch"):
                launcher["verify_release_version"]("v0.0.5")
            gui.application_release_tag.return_value = None
            with self.assertRaisesRegex(RuntimeError, "version mismatch"):
                launcher["verify_release_version"]("v0.0.4")

    def test_pyinstaller_spec_resolves_paths_from_spec_directory(self):
        spec = ROOT / "packaging/installer/windows/PhotoNoiseCleaner.spec"
        hooks = types.ModuleType("PyInstaller.utils.hooks")
        hooks.collect_all = mock.Mock(return_value=([], [], []))
        pyinstaller = types.ModuleType("PyInstaller")
        utils = types.ModuleType("PyInstaller.utils")
        analysis = mock.Mock(return_value=mock.Mock())
        exe = mock.Mock()
        modules = {
            "PyInstaller": pyinstaller,
            "PyInstaller.utils": utils,
            "PyInstaller.utils.hooks": hooks,
        }
        with mock.patch.dict(sys.modules, modules), \
             mock.patch.dict("os.environ", {"PHOTO_NOISE_WINDOWS_ICON": "generated.ico"}):
            runpy.run_path(str(spec), init_globals={
                "SPECPATH": str(spec.parent),
                "Analysis": analysis,
                "PYZ": mock.Mock(),
                "EXE": exe,
                "COLLECT": mock.Mock(),
            })
        args, kwargs = analysis.call_args
        self.assertEqual(args[0], [str(ROOT / "src/windows_launcher.py")])
        self.assertEqual(kwargs["pathex"], [
            str(ROOT / "src"),
            str(ROOT / "nind-denoise/src"),
            str(ROOT / "nind-denoise/src/nind_denoise"),
        ])
        self.assertTrue(all(Path(path).exists() for path in args[0] + kwargs["pathex"]))
        self.assertEqual(exe.call_args.kwargs["icon"], "generated.ico")

    def test_pinned_source_and_model_extract_without_checkout(self):
        workflow = (ROOT / ".github/workflows/release.yml").read_text()
        match = re.search(r'\$modelPath = "([^"]+)"', workflow)
        self.assertIsNotNone(match)
        model_path = match.group(1)
        self.assertIn("git -C nind-denoise archive FETCH_HEAD:src", workflow)
        self.assertIn("tar -xf $archive -C nind-denoise/src", workflow)
        self.assertIn("git -C nind-denoise cat-file blob FETCH_HEAD:$modelPath", workflow)
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD:nind-denoise"], cwd=ROOT, text=True
        ).strip()
        with tempfile.TemporaryDirectory() as temp:
            repository = Path(temp) / "nind-denoise"
            subprocess.run(["git", "init", "-q", str(repository)], check=True)
            subprocess.run(
                ["git", "-C", str(repository), "fetch", "-q", "--no-tags", "--depth=1",
                 str(ROOT / "nind-denoise"), revision], check=True,
            )
            archive = Path(temp) / "source.tar"
            source_dir = repository / "src"
            source_dir.mkdir()
            with archive.open("wb") as output:
                subprocess.run(
                    ["git", "-C", str(repository), "archive", "FETCH_HEAD:src"],
                    stdout=output, check=True,
                )
            subprocess.run(["tar", "-xf", str(archive), "-C", str(source_dir)], check=True)
            model = repository / "models/nind_denoise/generator_280.pt"
            model.parent.mkdir(parents=True)
            with model.open("wb") as output:
                subprocess.run(
                    ["git", "-C", str(repository), "cat-file", "blob", f"FETCH_HEAD:{model_path}"],
                    stdout=output, check=True,
                )
            actual = subprocess.check_output(["git", "hash-object", str(model)], text=True).strip()
            expected = subprocess.check_output(
                ["git", "-C", str(repository), "rev-parse", f"FETCH_HEAD:{model_path}"],
                text=True,
            ).strip()
            self.assertEqual(actual, expected)
            subprocess.run(
                ["git", "-C", str(repository), "apply", "--no-index",
                 str(ROOT / "patches/denoise-image-gui-api.patch")], check=True,
            )
            source = (repository / "src/nind_denoise/denoise_image.py").read_text()
            self.assertIn("def load_model(args):", source)


if __name__ == "__main__":
    unittest.main()
