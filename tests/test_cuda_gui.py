import io
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QSettings
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cuda_installer
import denoise_gui


class CudaGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.settings = mock.Mock()
        self.settings.value.return_value = False
        self.settings.status.return_value = denoise_gui.SETTINGS_NO_ERROR
        self.settings_patch = mock.patch.object(denoise_gui, "QSettings", return_value=self.settings)
        self.release_patch = mock.patch.object(cuda_installer, "release_tag", return_value="v1")
        self.settings_patch.start()
        self.release_patch.start()
        self.addCleanup(self.settings_patch.stop)
        self.addCleanup(self.release_patch.stop)
        self.window = denoise_gui.DenoiseApp()
        self.addCleanup(self.window.close)
        self.release = cuda_installer.Release(
            "v1", "bundle", (cuda_installer.Asset("bundle", "https://github.com/x", 1024),),
            cuda_installer.Asset("SHA256SUMS", "https://github.com/y", 10),
        )

    def wait_for_event(self):
        deadline = time.monotonic() + 5
        while self.window.events.empty() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(self.window.events.empty())
        self.window.poll()

    def test_offer_explains_extension_download_time(self):
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as question:
            self.window.offer_cuda(False, self.release)
        message = question.call_args.args[2]
        self.assertIn("may take a few minutes", message)
        self.assertIn("large size", message)

    def test_installed_extension_hides_button_at_startup(self):
        self.window.close()
        with mock.patch.object(cuda_installer, "extension_missing", return_value=False):
            window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        self.assertIsNone(window.cuda_button)

    def test_declined_offer_is_persisted(self):
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            self.window.offer_cuda(False, self.release)
        self.settings.setValue.assert_called_with("cuda/automatic_offer", False)
        self.assertIsNone(self.window.cuda_operation)

    def test_declined_offer_is_saved_across_settings_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "settings.ini")
            self.window.settings = QSettings(path, QSettings.Format.IniFormat)
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                self.window.offer_cuda(False, self.release)
            self.window.settings.sync()
            settings = QSettings(path, QSettings.Format.IniFormat)
            self.assertFalse(settings.value("cuda/automatic_offer", True, type=bool))

    def test_preference_write_failure_is_reported(self):
        self.settings.status.return_value = QSettings.Status.AccessError
        with mock.patch.object(QMessageBox, "warning") as warning, self.assertLogs(level="ERROR"):
            self.window.set_cuda_automatic_offer(False)
        warning.assert_called_once()

    def test_manual_check_reenables_offers_and_reports_unavailable(self):
        with mock.patch.object(cuda_installer, "eligible", return_value=None), \
             mock.patch.object(QMessageBox, "information") as message:
            self.window.check_cuda_manually()
            self.wait_for_event()
        self.settings.setValue.assert_called_with("cuda/automatic_offer", True)
        message.assert_called_once()

    def test_install_progress_and_activation(self):
        target = cuda_installer.Installation("--user", "a" * 64, "x86_64", "stable")

        def install(release, cancel, progress, status):
            self.assertEqual(release, self.release)
            status("Downloading")
            progress(10, 20)
            return target

        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
             mock.patch.object(QMessageBox, "information") as message, \
             mock.patch.object(cuda_installer, "install", side_effect=install):
            self.window.offer_cuda(False, self.release)
            deadline = time.monotonic() + 5
            while self.window.cuda_operation and time.monotonic() < deadline:
                self.window.poll()
                time.sleep(0.01)
            self.assertIsNone(self.window.cuda_operation)
        self.assertEqual(self.window.cuda_target, target)
        self.assertTrue(self.window.cuda_button.isHidden())
        message.assert_called_once()

    def test_install_failure_is_shown(self):
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
             mock.patch.object(QMessageBox, "critical") as message, \
             mock.patch.object(cuda_installer, "install", side_effect=RuntimeError("disk full")), \
             self.assertLogs(level="ERROR"):
            self.window.offer_cuda(False, self.release)
            self.wait_for_event()
        self.assertIn("disk full", message.call_args.args[-1])
        self.assertIsNone(self.window.cuda_target)

    def test_fresh_worker_command_uses_scope_and_pinned_commit(self):
        target = cuda_installer.Installation("--system", "a" * 64, "x86_64", "stable")
        process = mock.Mock()
        process.stdin = io.StringIO()
        process.stdout = iter([denoise_gui.DEVICE_PREFIX + "cuda:0\n",
                               denoise_gui.RESULT_PREFIX + '{"error": null}\n'])
        process.poll.return_value = None
        events = []
        with mock.patch.dict(os.environ, {"CUDA_VISIBLE_DEVICES": ""}), \
             mock.patch.object(denoise_gui, "Popen", return_value=process) as launch, \
             mock.patch.object(cuda_installer, "worker_permissions",
                               return_value=["--filesystem=/tmp/images", "--nodevice=dri"]):
            worker = denoise_gui.DenoiseWorker(denoise_gui.Cancellation(), target)
            worker.run(Path("/tmp/input"), Path("/tmp/output"), lambda *event: events.append(event))
        command = launch.call_args.args[0]
        self.assertEqual(command[:6], ["flatpak-spawn", "--host", "--watch-bus",
                                       "--directory=/", "flatpak", "run"])
        self.assertIn("--system", command)
        self.assertIn("--commit=" + target.commit, command)
        self.assertIn("--env=CUDA_VISIBLE_DEVICES=", command)
        self.assertIn("--filesystem=/tmp/images", command)
        self.assertIn("--nodevice=dri", command)
        self.assertTrue(any("denoise_worker_launcher.py" in arg for arg in command))
        self.assertIn(("device", "Device: cuda:0"), events)

    def test_running_batch_keeps_its_original_device_after_install(self):
        threads = []

        class DeferredThread:
            def __init__(self, target, daemon):
                self.target = target
                threads.append(self)

            def start(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "photo.jpg"
            Image.new("RGB", (10, 10)).save(source)
            self.window.select([source])
            with mock.patch.object(denoise_gui.threading, "Thread", DeferredThread), \
                 mock.patch.object(denoise_gui, "process_batch", return_value=[]) as batch:
                self.window.start()
                self.window.cuda_target = cuda_installer.Installation("--user", "a" * 64, "x86_64", "stable")
                threads[0].target()
                self.window.poll()
            self.assertEqual(len(batch.call_args.args), 3)


if __name__ == "__main__":
    unittest.main()
