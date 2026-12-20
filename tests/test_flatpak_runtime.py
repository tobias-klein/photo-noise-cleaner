import ctypes
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import flatpak_runtime


class FlatpakRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        patcher = mock.patch.object(flatpak_runtime, "CUDA_EXTENSION", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_extension(self):
        (self.root / "abi-1").touch()
        for package in ("torch", "torchvision"):
            directory = self.root / "python" / package
            directory.mkdir(parents=True)
            (directory / "__init__.py").touch()

    def test_non_flatpak_environment_is_unchanged(self):
        env = {"PYTHONPATH": "existing"}
        self.assertIsNone(flatpak_runtime.configure_worker_environment(env))
        self.assertEqual(env["PYTHONPATH"], "existing")

    def test_missing_extension_uses_cpu(self):
        env = {"FLATPAK_ID": flatpak_runtime.FLATPAK_ID, "PYTHONPATH": "existing"}
        self.assertIn("not installed", flatpak_runtime.configure_worker_environment(env))
        self.assertEqual(env["PYTHONPATH"], "existing")

    def test_extension_with_no_driver_uses_cpu(self):
        self.install_extension()
        env = {"FLATPAK_ID": flatpak_runtime.FLATPAK_ID, "PYTHONPATH": "existing"}
        with mock.patch.object(flatpak_runtime, "has_nvidia_device", return_value=False):
            self.assertIn("no compatible NVIDIA", flatpak_runtime.configure_worker_environment(env))
        self.assertEqual(env["PYTHONPATH"], "existing")

    def test_extension_with_gpu_is_first_on_worker_pythonpath(self):
        self.install_extension()
        env = {"FLATPAK_ID": flatpak_runtime.FLATPAK_ID, "PYTHONPATH": "existing"}
        with mock.patch.object(flatpak_runtime, "has_nvidia_device", return_value=True):
            self.assertIsNone(flatpak_runtime.configure_worker_environment(env))
        self.assertEqual(env["PYTHONPATH"], os.pathsep.join((str(self.root / "python"), "existing")))
        self.assertEqual(env["PHOTO_NOISE_FLATPAK_CUDA"], "1")

    def test_incomplete_or_incompatible_extension_fails_explicitly(self):
        env = {"FLATPAK_ID": flatpak_runtime.FLATPAK_ID}
        (self.root / "python").mkdir()
        with self.assertRaisesRegex(RuntimeError, "incompatible"):
            flatpak_runtime.configure_worker_environment(env)
        (self.root / "python").rmdir()
        (self.root / "abi-1").touch()
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            flatpak_runtime.configure_worker_environment(env)

    def test_worker_rejects_mixed_cpu_and_cuda_packages(self):
        self.install_extension()
        torch = mock.Mock(__file__=str(self.root / "python/torch/__init__.py"))
        torch.__version__ = "2.8.0+cu128"
        torchvision = mock.Mock(__file__="/app/lib/python3.13/site-packages/torchvision/__init__.py")
        torchvision.__version__ = "0.23.0+cu128"
        with mock.patch.dict(os.environ, {"FLATPAK_ID": flatpak_runtime.FLATPAK_ID, "PHOTO_NOISE_FLATPAK_CUDA": "1"}), \
             mock.patch.dict(sys.modules, {"torch": torch, "torchvision": torchvision}):
            with self.assertRaisesRegex(RuntimeError, "incompatible PyTorch"):
                flatpak_runtime.validate_worker_cuda()
            torchvision.__file__ = str(self.root / "python/torchvision/__init__.py")
            flatpak_runtime.validate_worker_cuda()
            torch.__version__ = "2.9.0+cu128"
            with self.assertRaisesRegex(RuntimeError, "incompatible PyTorch"):
                flatpak_runtime.validate_worker_cuda()

    def test_worker_restarts_with_cpu_stack_if_cuda_is_unavailable(self):
        torch = mock.Mock()
        torch.cuda.is_available.return_value = False
        cuda_path = str(self.root / "python")
        env = {
            "FLATPAK_ID": flatpak_runtime.FLATPAK_ID,
            "PHOTO_NOISE_FLATPAK_CUDA": "1",
            "PYTHONPATH": os.pathsep.join((cuda_path, "upstream", "cpu")),
        }
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(flatpak_runtime, "validate_worker_cuda"), \
             mock.patch.dict(sys.modules, {"torch": torch}), \
             mock.patch.object(flatpak_runtime.os, "execve") as execute:
            flatpak_runtime.prepare_worker_cuda()
        executable, arguments, restarted_env = execute.call_args.args
        self.assertEqual(executable, sys.executable)
        self.assertEqual(arguments[:2], [sys.executable, "-u"])
        self.assertEqual(restarted_env["PYTHONPATH"], os.pathsep.join(("upstream", "cpu")))
        self.assertNotIn("PHOTO_NOISE_FLATPAK_CUDA", restarted_env)
        self.assertEqual(restarted_env["PHOTO_NOISE_FLATPAK_CUDA_FALLBACK"], "1")

    def test_worker_keeps_cuda_stack_when_available(self):
        torch = mock.Mock()
        torch.cuda.is_available.return_value = True
        with mock.patch.dict(os.environ, {"FLATPAK_ID": flatpak_runtime.FLATPAK_ID,
                                          "PHOTO_NOISE_FLATPAK_CUDA": "1"}, clear=True), \
             mock.patch.object(flatpak_runtime, "validate_worker_cuda"), \
             mock.patch.dict(sys.modules, {"torch": torch}), \
             mock.patch.object(flatpak_runtime.os, "execve") as execute:
            flatpak_runtime.prepare_worker_cuda()
        execute.assert_not_called()

    def test_nvidia_driver_detection(self):
        driver = mock.Mock()
        driver.cuInit.return_value = 0

        def count_devices(count):
            ctypes.cast(count, ctypes.POINTER(ctypes.c_int)).contents.value = 1
            return 0

        driver.cuDeviceGetCount.side_effect = count_devices
        with mock.patch.object(flatpak_runtime.ctypes, "CDLL", return_value=driver):
            self.assertTrue(flatpak_runtime.has_nvidia_device())
            driver.cuInit.return_value = 1
            self.assertFalse(flatpak_runtime.has_nvidia_device())
        with mock.patch.object(flatpak_runtime.ctypes, "CDLL", side_effect=OSError):
            self.assertFalse(flatpak_runtime.has_nvidia_device())


if __name__ == "__main__":
    unittest.main()
