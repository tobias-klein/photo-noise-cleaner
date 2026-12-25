import io
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from PIL import Image

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_SRC = PROJECT_ROOT / "src"
NIND_DENOISE_SRC = PROJECT_ROOT / "nind-denoise/src"
sys.path.insert(0, str(APP_SRC))
sys.path.insert(0, str(NIND_DENOISE_SRC))
sys.path.insert(0, str(NIND_DENOISE_SRC / "nind_denoise"))
import denoise_gui


class FakeProcess:
    last_instance = None

    def __init__(self, command, **kwargs):
        FakeProcess.last_instance = self
        self.command = command
        self.stdin = io.StringIO()
        self.stdout = self.output()
        self.env = kwargs["env"]
        self.returncode = None

    def output(self):
        while True:
            request = json.loads(self.stdin.getvalue().splitlines()[-1])
            Image.new("RGB", (440, 440), "blue").save(request["output"])
            yield "0/2\n"
            yield "1/2\n"
            yield denoise_gui.RESULT_PREFIX + '{"error": null}\n'

    def wait(self):
        self.returncode = 0
        return 0

    def poll(self):
        return self.returncode


def fake_batch(denoise):
    def run(jobs, cancellation, emit):
        failures = []
        for index, (source, destination, overwrite) in enumerate(jobs):
            def report(kind, value):
                emit(kind, (index * 100 + value) / len(jobs) if kind == "progress" else value)
            try:
                denoise(source, destination, overwrite, report, cancellation, None)
            except Exception as exc:
                failures.append(f"{source}: {exc}")
            emit("progress", (index + 1) * 100 / len(jobs))
        return failures
    return run


class DenoiseGuiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "example photo.JPG"
        Image.new("RGB", (30, 20), "red").save(self.source)

    def run_denoise(self, overwrite=False):
        events = []
        with mock.patch.object(denoise_gui, "Popen", FakeProcess):
            denoise_gui.denoise(
                self.source, denoise_gui.output_path(self.source), overwrite,
                lambda kind, value: events.append((kind, value)),
            )
        return events

    def test_jpeg_quality_dimensions_progress_and_environment(self):
        events = self.run_denoise()
        destination = self.root / "example photo_.jpg"
        self.assertTrue(destination.is_file())
        with Image.open(destination) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (30, 20))
            actual_quantization = image.quantization
        sample = io.BytesIO()
        Image.new("RGB", (30, 20), "blue").save(sample, "JPEG", quality=94)
        sample.seek(0)
        with Image.open(sample) as expected:
            self.assertEqual(actual_quantization, expected.quantization)
        self.assertEqual([v for k, v in events if k == "progress"], [0, 50, 100])
        self.assertEqual(FakeProcess.last_instance.env["TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"], "1")
        self.assertEqual(FakeProcess.last_instance.command[
            FakeProcess.last_instance.command.index("--device") + 1
        ], "0")

    def test_frozen_windows_worker_uses_application_executable(self):
        events = []
        with mock.patch.object(denoise_gui.sys, "frozen", True, create=True), \
             mock.patch.object(denoise_gui, "Popen", FakeProcess):
            worker = denoise_gui.DenoiseWorker(denoise_gui.Cancellation())
            worker.run(self.source, self.root / "output.tif", lambda *event: events.append(event))
        command = FakeProcess.last_instance.command
        self.assertEqual(command[:2], [sys.executable, "--worker"])
        self.assertIn("--model_path", command)

    def test_windows_bundle_uses_short_model_path(self):
        windows_model = denoise_gui.model_path(self.root, True)
        source_model = denoise_gui.model_path(PROJECT_ROOT / "nind-denoise", False)
        self.assertEqual(windows_model, self.root / "models/nind_denoise/generator_280.pt")
        self.assertTrue(source_model.is_file())
        self.assertEqual(source_model, denoise_gui.MODEL)
        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(sys, "frozen", True, create=True):
            frozen = runpy.run_path(str(APP_SRC / "denoise_gui.py"))
        self.assertEqual(frozen["MODEL"], frozen["NIND_DENOISE_ROOT"] / "models/nind_denoise/generator_280.pt")

    def test_bundled_exiftool_is_used_when_not_on_path(self):
        bundled = self.root / "exiftool.exe"
        bundled.touch()
        with mock.patch.object(denoise_gui, "APP_ROOT", self.root), \
             mock.patch.object(denoise_gui.shutil, "which", return_value=None):
            self.assertEqual(denoise_gui.exiftool_executable(), str(bundled))

    def test_batch_worker_is_started_once_for_multiple_images(self):
        second = self.root / "second.jpg"
        Image.new("RGB", (30, 20), "green").save(second)
        cancellation = denoise_gui.Cancellation()
        with mock.patch.object(denoise_gui, "Popen", side_effect=FakeProcess) as launch:
            with denoise_gui.DenoiseWorker(cancellation) as worker:
                for source in (self.source, second):
                    denoise_gui.denoise(
                        source, denoise_gui.output_path(source), False,
                        lambda *_: None, cancellation, worker,
                    )
        self.assertEqual(launch.call_count, 1)
        self.assertTrue(denoise_gui.output_path(self.source).is_file())
        self.assertTrue(denoise_gui.output_path(second).is_file())
        self.assertIsNone(cancellation.process)

    def test_worker_loads_model_once_and_handles_multiple_requests(self):
        import denoise_worker
        requests = io.StringIO(
            '{"input": "a.png", "output": "a.tif"}\n'
            '{"input": "b.png", "output": "b.tif"}\n'
        )
        output = io.StringIO()
        args = mock.Mock()
        with mock.patch.object(denoise_worker.denoise_image, "parse_args", return_value=args), \
             mock.patch.object(denoise_worker.denoise_image, "load_model", return_value=("model", "device")) as load, \
             mock.patch.object(denoise_worker.denoise_image, "denoise_image") as inference, \
             mock.patch.object(sys, "stdin", requests), mock.patch.object(sys, "stdout", output):
            denoise_worker.main()
        load.assert_called_once_with(args)
        self.assertEqual(inference.call_count, 2)
        self.assertEqual(args.input, "b.png")
        self.assertEqual(args.output, "b.tif")
        self.assertEqual(output.getvalue().count(denoise_gui.RESULT_PREFIX), 2)
        self.assertIn(denoise_gui.DEVICE_PREFIX + "device", output.getvalue())

    def test_worker_reports_actual_device(self):
        class DeviceProcess(FakeProcess):
            def output(self):
                yield denoise_gui.DEVICE_PREFIX + "cuda:0\n"
                yield from super().output()

        events = []
        with mock.patch.object(denoise_gui, "Popen", DeviceProcess):
            denoise_gui.denoise(
                self.source, denoise_gui.output_path(self.source), False,
                lambda kind, value: events.append((kind, value)),
            )
        self.assertIn(("device", "Device: cuda:0"), events)

    def test_worker_error_does_not_prevent_later_images(self):
        class FailFirstProcess(FakeProcess):
            def output(self):
                yield denoise_gui.RESULT_PREFIX + json.dumps({"error": "inference failed"}) + "\n"
                yield from super().output()

        second = self.root / "second.jpg"
        Image.new("RGB", (30, 20), "green").save(second)
        cancellation = denoise_gui.Cancellation()
        with mock.patch.object(denoise_gui, "Popen", side_effect=FailFirstProcess):
            with denoise_gui.DenoiseWorker(cancellation) as worker:
                with self.assertRaisesRegex(RuntimeError, "inference failed"):
                    denoise_gui.denoise(
                        self.source, denoise_gui.output_path(self.source), False,
                        lambda *_: None, cancellation, worker,
                    )
                denoise_gui.denoise(
                    second, denoise_gui.output_path(second), False,
                    lambda *_: None, cancellation, worker,
                )
        self.assertFalse(denoise_gui.output_path(self.source).exists())
        self.assertTrue(denoise_gui.output_path(second).exists())

    def test_does_not_replace_unconfirmed_existing_file(self):
        destination = denoise_gui.output_path(self.source)
        destination.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            self.run_denoise()
        self.assertEqual(destination.read_bytes(), b"existing")

    def test_can_replace_confirmed_existing_file(self):
        destination = denoise_gui.output_path(self.source)
        destination.write_bytes(b"existing")
        self.run_denoise(overwrite=True)
        with Image.open(destination) as image:
            self.assertEqual(image.format, "JPEG")

    def test_in_place_overwrite_preserves_metadata_and_original_on_failure(self):
        exif = Image.Exif()
        exif[271] = "Example camera"
        Image.new("RGB", (30, 20), "red").save(self.source, exif=exif)
        self.source.chmod(0o600)
        original = self.source.read_bytes()
        with mock.patch.object(denoise_gui, "Popen", side_effect=OSError("cannot start")):
            with self.assertRaisesRegex(OSError, "cannot start"):
                denoise_gui.denoise(self.source, self.source, True, lambda *_: None)
        self.assertEqual(self.source.read_bytes(), original)
        with mock.patch.object(denoise_gui, "Popen", FakeProcess):
            denoise_gui.denoise(self.source, self.source, True, lambda *_: None)
        with Image.open(self.source) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (30, 20))
            self.assertEqual(image.getexif()[271], "Example camera")
            self.assertGreater(image.getpixel((0, 0))[2], 200)
        self.assertEqual(self.source.stat().st_mode & 0o777, 0o600)

    def test_ctrl_c_stops_running_child_and_preserves_original(self):
        worker = self.root / "denoise_worker.py"
        marker = self.root / "worker.pid"
        second = self.root / "second.jpg"
        Image.new("RGB", (30, 20), "green").save(second)
        second_original = second.read_bytes()
        worker.write_text(
            "import os, time\n"
            f"open({str(marker)!r}, 'w').write(str(os.getpid()))\n"
            "time.sleep(60)\n"
        )
        original = self.source.read_bytes()
        code = (
            "import sys\n"
            "from pathlib import Path\n"
            "from PySide6.QtCore import QTimer\n"
            f"sys.path.insert(0, {str(Path(denoise_gui.__file__).parent)!r})\n"
            "import denoise_gui\n"
            f"denoise_gui.SCRIPT_DIR = Path({str(self.root)!r})\n"
            "class AutoStart(denoise_gui.DenoiseApp):\n"
            " def __init__(self):\n"
            "  super().__init__()\n"
            f"  self.select([{str(self.source)!r}, {str(second)!r}])\n"
            "  self.overwrite_originals.setChecked(True)\n"
            "  denoise_gui.QMessageBox.question = lambda *a: denoise_gui.QMessageBox.StandardButton.Yes\n"
            "  QTimer.singleShot(0, self.start)\n"
            "denoise_gui.DenoiseApp = AutoStart\n"
            "sys.exit(denoise_gui.main())\n"
        )
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        process = subprocess.Popen([sys.executable, "-c", code], env=env, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 30
            while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(marker.exists(), "GUI did not start its denoising child")
            child_pid = int(marker.read_text())
            process.send_signal(signal.SIGINT)
            _, stderr = process.communicate(timeout=15)
            self.assertEqual(process.returncode, 0, stderr.decode(errors="replace"))
            with self.assertRaises(ProcessLookupError):
                os.kill(child_pid, 0)
            self.assertEqual(self.source.read_bytes(), original)
            self.assertEqual(second.read_bytes(), second_original)
            self.assertFalse(list(self.root.glob(".nind-denoise-*")))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            if process.stderr:
                process.stderr.close()

    def test_applies_orientation_and_small_image_padding(self):
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (40, 20), "red").save(self.source, exif=exif)
        dimensions, _, _ = denoise_gui.prepare_input(self.source, self.root / "input.png")
        self.assertEqual(dimensions, (20, 40))
        with Image.open(self.root / "input.png") as image:
            self.assertEqual(image.size, (440, 440))

    def test_exif_and_icc_preserved_with_orientation_and_dimensions_corrected(self):
        exif = Image.Exif()
        exif[274] = 6
        exif[271] = "Example camera"
        exif[256] = 40
        exif[257] = 20
        exif[34665] = {36867: "2025:01:02 03:04:05", 40962: 40, 40963: 20}
        exif[34853] = {1: "N", 2: (1.0, 2.0, 3.0)}
        icc_profile = b"example ICC profile"
        Image.new("RGB", (40, 20), "red").save(
            self.source, exif=exif, icc_profile=icc_profile
        )
        self.run_denoise()
        with Image.open(denoise_gui.output_path(self.source)) as image:
            self.assertEqual(image.size, (20, 40))
            self.assertEqual(image.info["icc_profile"], icc_profile)
            output_exif = image.getexif()
            self.assertEqual(output_exif[271], "Example camera")
            self.assertNotIn(274, output_exif)
            self.assertEqual((output_exif[256], output_exif[257]), (20, 40))
            details = output_exif.get_ifd(34665)
            self.assertEqual(details[36867], "2025:01:02 03:04:05")
            self.assertEqual((details[40962], details[40963]), (20, 40))
            self.assertEqual(output_exif.get_ifd(34853)[1], "N")

    def test_caption_metadata_and_xmp_dimensions_are_preserved(self):
        subprocess.run([
            "exiftool", "-overwrite_original",
            "-EXIF:ImageDescription=EXIF caption",
            "-EXIF:UserComment=EXIF comment",
            "-IPTC:Caption-Abstract=IPTC caption",
            "-XMP-dc:Description=XMP caption",
            "-XMP-tiff:Orientation#=6",
            "-XMP-tiff:ImageWidth=30",
            "-XMP-tiff:ImageHeight=20",
            "-XMP-exif:ExifImageWidth=30",
            "-XMP-exif:ExifImageHeight=20",
            str(self.source),
        ], check=True, capture_output=True, text=True)
        subprocess.run([
            "exiftool", "-overwrite_original", "-EXIF:Orientation#=6", str(self.source)
        ], check=True, capture_output=True, text=True)
        self.run_denoise()
        result = subprocess.run([
            "exiftool", "-json", "-G1", "-n", "-a",
            "-ImageDescription", "-UserComment", "-Caption-Abstract", "-Description",
            "-Orientation", "-ImageWidth", "-ImageHeight",
            "-ExifImageWidth", "-ExifImageHeight",
            str(denoise_gui.output_path(self.source)),
        ], check=True, capture_output=True, text=True)
        tags = json.loads(result.stdout)[0]
        self.assertEqual(tags["IFD0:ImageDescription"], "EXIF caption")
        self.assertEqual(tags["ExifIFD:UserComment"], "EXIF comment")
        self.assertEqual(tags["IPTC:Caption-Abstract"], "IPTC caption")
        self.assertEqual(tags["XMP-dc:Description"], "XMP caption")
        self.assertNotIn("IFD0:Orientation", tags)
        self.assertNotIn("XMP-tiff:Orientation", tags)
        self.assertEqual((tags["XMP-tiff:ImageWidth"], tags["XMP-tiff:ImageHeight"]), (20, 30))
        self.assertEqual((tags["XMP-exif:ExifImageWidth"], tags["XMP-exif:ExifImageHeight"]), (20, 30))

    def test_metadata_copy_failure_keeps_original_and_does_not_publish_output(self):
        original = self.source.read_bytes()
        with mock.patch.object(denoise_gui, "run_exiftool", side_effect=RuntimeError("metadata failed")):
            with self.assertRaisesRegex(RuntimeError, "metadata failed"):
                self.run_denoise()
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(denoise_gui.output_path(self.source).exists())
        self.assertFalse(list(self.root.glob(".nind-denoise-*")))

    def test_xmp_only_orientation_is_applied_and_removed(self):
        subprocess.run([
            "exiftool", "-overwrite_original", "-XMP-tiff:Orientation#=6", str(self.source)
        ], check=True, capture_output=True, text=True)
        self.run_denoise()
        result = subprocess.run([
            "exiftool", "-json", "-G1", "-n", "-Orientation",
            str(denoise_gui.output_path(self.source)),
        ], check=True, capture_output=True, text=True)
        self.assertNotIn("XMP-tiff:Orientation", json.loads(result.stdout)[0])
        with Image.open(denoise_gui.output_path(self.source)) as image:
            self.assertEqual(image.size, (20, 30))

    def test_missing_exiftool_is_reported_before_inference(self):
        with mock.patch.object(denoise_gui.shutil, "which", return_value=None), \
             mock.patch.object(denoise_gui, "Popen") as launch:
            with self.assertRaisesRegex(RuntimeError, "ExifTool is required"):
                denoise_gui.denoise(
                    self.source, denoise_gui.output_path(self.source), False, lambda *_: None
                )
        launch.assert_not_called()
        self.assertFalse(denoise_gui.output_path(self.source).exists())

    def test_metadata_copy_failure_does_not_replace_original(self):
        original = self.source.read_bytes()
        with mock.patch.object(denoise_gui, "Popen", FakeProcess), \
             mock.patch.object(denoise_gui, "run_exiftool", side_effect=RuntimeError("metadata failed")):
            with self.assertRaisesRegex(RuntimeError, "metadata failed"):
                denoise_gui.denoise(self.source, self.source, True, lambda *_: None)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(list(self.root.glob(".nind-denoise-*")))

    def test_invalid_jpeg_is_reported(self):
        self.source.write_bytes(b"not an image")
        with self.assertRaises(OSError):
            self.run_denoise()
        self.assertFalse(denoise_gui.output_path(self.source).exists())

    def test_drag_and_drop_selects_image(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.source))])
        event = QDropEvent(
            QPointF(5, 5), Qt.DropAction.CopyAction, mime,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        )
        window.drop.dropEvent(event)
        self.assertEqual(window.sources, [self.source])
        self.assertTrue(window.start_button.isEnabled())
        self.assertIn("example photo_.jpg", window.status.text())
        self.assertIsNotNone(app)

    def test_completion_message_keeps_controls_spaced(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        window.show()
        app.processEvents()
        self.assertGreaterEqual(window.height(), 450)
        window.status.setText(
            "Denoising complete. Saved: /home/tobi/Pictures/"
            + "a-long-image-name-" * 7 + "_.jpg"
        )
        app.processEvents()
        self.assertGreaterEqual(window.drop.height(), 160)
        self.assertGreaterEqual(
            window.status.height(), window.status.heightForWidth(window.status.width())
        )
        self.assertGreater(window.postfix.height(), 0)
        self.assertGreater(window.start_button.height(), 0)

    def test_multiple_drops_append_and_clear(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        second = self.root / "second.jpeg"
        Image.new("RGB", (30, 20)).save(second)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.source)), QUrl.fromLocalFile(str(second))])
        event = QDropEvent(
            QPointF(5, 5), Qt.DropAction.CopyAction, mime,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        )
        window.drop.dropEvent(event)
        window.select([self.source])
        self.assertEqual(window.sources, [self.source, second])
        self.assertIn("2 images selected", window.drop.text())
        self.assertTrue(window.start_button.isEnabled())
        window.clear()
        self.assertEqual(window.sources, [])
        self.assertFalse(window.start_button.isEnabled())
        self.assertIsNotNone(app)

    def test_batch_processes_all_images_and_combines_progress(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        second = self.root / "second.jpg"
        Image.new("RGB", (30, 20)).save(second)
        window.select([self.source, second])
        received = []
        progress = []
        complete = threading.Event()

        def fake_denoise(source, destination, overwrite, report, cancellation, worker):
            received.append((source, destination, overwrite))
            report("progress", 50)
            report("progress", 100)
            if source == second:
                complete.set()

        with mock.patch.object(denoise_gui, "process_batch", fake_batch(fake_denoise)), \
             mock.patch.object(window.progress, "setValue", side_effect=lambda n: progress.append(n)):
            window.start()
            self.assertTrue(complete.wait(5))
            for _ in range(100):
                window.poll()
                if not window.busy:
                    break
                threading.Event().wait(0.01)
        self.assertFalse(window.busy)
        self.assertEqual(received, [
            (self.source, self.root / "example photo_.jpg", False),
            (second, self.root / "second_.jpg", False),
        ])
        self.assertIn(25, progress)
        self.assertIn(75, progress)
        self.assertEqual(progress[-1], 100)
        self.assertIn("Saved 2 images", window.status.text())
        self.assertEqual(window.sources, [])
        self.assertEqual(window.drop.text(), "Drop JPG images here\nor use Browse")
        self.assertFalse(window.clear_button.isEnabled())
        self.assertFalse(window.start_button.isEnabled())
        window.select(second)
        self.assertEqual(window.sources, [second])
        self.assertTrue(window.start_button.isEnabled())
        self.assertIsNotNone(app)

    def test_overwrite_mode_requires_confirmation_and_preserves_extension(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        second = self.root / "second.jpeg"
        Image.new("RGB", (30, 20)).save(second)
        window.select([self.source, second])
        self.assertFalse(window.overwrite_originals.isChecked())
        window.postfix.setText("")
        self.assertFalse(window.start_button.isEnabled())
        window.overwrite_originals.setChecked(True)
        self.assertFalse(window.postfix.isEnabled())
        self.assertTrue(window.start_button.isEnabled())
        self.assertIn("overwrite 2", window.status.text())
        with mock.patch.object(denoise_gui.QMessageBox, "question", return_value=denoise_gui.QMessageBox.StandardButton.No), \
             mock.patch.object(denoise_gui, "process_batch") as denoise:
            window.start()
            denoise.assert_not_called()
        self.assertFalse(window.busy)
        received = []
        complete = threading.Event()

        def fake_denoise(source, destination, overwrite, report, cancellation, worker):
            received.append((source, destination, overwrite))
            if source == second:
                complete.set()

        with mock.patch.object(denoise_gui.QMessageBox, "question", return_value=denoise_gui.QMessageBox.StandardButton.Yes) as confirm, \
             mock.patch.object(denoise_gui, "process_batch", fake_batch(fake_denoise)):
            window.start()
            self.assertFalse(window.overwrite_originals.isEnabled())
            self.assertTrue(complete.wait(5))
            for _ in range(100):
                window.poll()
                if not window.busy:
                    break
                threading.Event().wait(0.01)
            confirm.assert_called_once()
        self.assertEqual(received, [(self.source, self.source, True), (second, second, True)])
        self.assertTrue(window.overwrite_originals.isEnabled())
        self.assertFalse(window.postfix.isEnabled())
        window.overwrite_originals.setChecked(False)
        self.assertTrue(window.postfix.isEnabled())
        self.assertFalse(window.start_button.isEnabled())
        self.assertIsNotNone(app)

    def test_batch_rejects_output_matching_another_selected_input(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        second = self.root / "example photo_.jpg"
        Image.new("RGB", (30, 20)).save(second)
        window.select([self.source, second])
        self.assertFalse(window.start_button.isEnabled())
        self.assertIn("selected input", window.status.text())
        self.assertIsNotNone(app)

    def test_batch_rejects_duplicate_destination(self):
        second = self.root / "example photo.jpeg"
        Image.new("RGB", (30, 20)).save(second)
        with self.assertRaisesRegex(ValueError, "same output"):
            denoise_gui.batch_outputs([self.source, second], "_")

    def test_batch_continues_after_failure_and_reports_it(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        second = self.root / "second.jpg"
        Image.new("RGB", (30, 20)).save(second)
        window.select([self.source, second])
        processed = []
        complete = threading.Event()

        def fake_denoise(source, destination, overwrite, report, cancellation, worker):
            processed.append(source)
            if source == self.source:
                raise RuntimeError("bad image")
            complete.set()

        with mock.patch.object(denoise_gui, "process_batch", fake_batch(fake_denoise)), \
             mock.patch.object(denoise_gui.QMessageBox, "critical") as alert:
            window.start()
            self.assertTrue(complete.wait(5))
            for _ in range(100):
                window.poll()
                if not window.busy:
                    break
                threading.Event().wait(0.01)
            alert.assert_called_once()
            self.assertIn("bad image", alert.call_args.args[2])
        self.assertEqual(processed, [self.source, second])
        self.assertIn("1 saved, 1 failed", window.status.text())
        self.assertEqual(window.sources, [])
        self.assertEqual(window.drop.text(), "Drop JPG images here\nor use Browse")
        self.assertFalse(window.clear_button.isEnabled())
        self.assertFalse(window.start_button.isEnabled())
        self.assertIsNotNone(app)

    def test_batch_skips_declined_overwrite(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        second = self.root / "second.jpg"
        Image.new("RGB", (30, 20)).save(second)
        existing = denoise_gui.output_path(self.source)
        existing.write_bytes(b"keep")
        window.select([self.source, second])
        processed = []
        complete = threading.Event()

        def fake_denoise(source, destination, overwrite, report, cancellation, worker):
            processed.append(source)
            complete.set()

        with mock.patch.object(denoise_gui.QMessageBox, "question", return_value=denoise_gui.QMessageBox.StandardButton.No), \
             mock.patch.object(denoise_gui, "process_batch", fake_batch(fake_denoise)):
            window.start()
            self.assertTrue(complete.wait(5))
            for _ in range(100):
                window.poll()
                if not window.busy:
                    break
                threading.Event().wait(0.01)
        self.assertEqual(processed, [second])
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertIn("1 skipped", window.status.text())
        self.assertEqual(window.sources, [])
        self.assertEqual(window.drop.text(), "Drop JPG images here\nor use Browse")
        self.assertFalse(window.clear_button.isEnabled())
        self.assertFalse(window.start_button.isEnabled())
        self.assertIsNotNone(app)

    def test_window_has_application_icon(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        self.assertFalse(window.windowIcon().isNull())
        self.assertFalse(app.windowIcon().isNull())

    def test_windows_bundle_loads_the_staged_icon(self):
        app = QApplication.instance() or QApplication([])
        source = PROJECT_ROOT / "packaging/flatpak" / f"{denoise_gui.APP_ID}.svg"
        (self.root / "PhotoNoiseCleaner.svg").write_bytes(source.read_bytes())
        with mock.patch.object(denoise_gui, "REPO_ROOT", self.root), \
             mock.patch.object(denoise_gui, "APP_ROOT", self.root), \
             mock.patch.object(denoise_gui.sys, "platform", "win32"), \
             mock.patch.object(denoise_gui.sys, "frozen", True, create=True), \
             mock.patch.object(denoise_gui.QIcon, "fromTheme", return_value=denoise_gui.QIcon()):
            icon = denoise_gui.application_icon()
        self.assertFalse(icon.isNull())
        self.assertFalse(icon.pixmap(32, 32).isNull())

    def test_window_shows_release_version_in_bottom_right(self):
        app = QApplication.instance() or QApplication([])
        with mock.patch.object(denoise_gui.cuda_installer, "release_tag", return_value="v1.2.3"):
            window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        self.assertEqual(window.version_label.text(), "Version: v1.2.3")
        self.assertEqual(window.version_label.alignment(), Qt.AlignRight | Qt.AlignVCenter)

    def test_windows_release_version_does_not_enable_flatpak_cuda_installer(self):
        app = QApplication.instance() or QApplication([])
        (self.root / "release-tag").write_text("v0.0.4\n", encoding="utf-8")
        with mock.patch.object(denoise_gui, "APP_ROOT", self.root), \
             mock.patch.object(denoise_gui.sys, "platform", "win32"), \
             mock.patch.object(denoise_gui.sys, "frozen", True, create=True), \
             mock.patch.object(denoise_gui.cuda_installer, "release_tag", return_value=None), \
             mock.patch.object(denoise_gui.cuda_installer, "extension_missing") as extension_missing:
            window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        self.assertEqual(window.version_label.text(), "Version: v0.0.4")
        self.assertIsNone(window.cuda_button)
        extension_missing.assert_not_called()

    def test_windows_release_version_validates_marker_and_allows_development_builds(self):
        with mock.patch.object(denoise_gui, "APP_ROOT", self.root), \
             mock.patch.object(denoise_gui.sys, "platform", "win32"), \
             mock.patch.object(denoise_gui.sys, "frozen", True, create=True):
            self.assertIsNone(denoise_gui.application_release_tag())
            (self.root / "release-tag").write_text("invalid tag\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid embedded release version"):
                denoise_gui.application_release_tag()

    def test_initial_focus_is_on_browse_and_postfix_remains_editable(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        window.show()
        window.activateWindow()
        app.processEvents()
        self.assertTrue(window.browse_button.hasFocus())
        self.assertFalse(window.postfix.hasFocus())
        window.postfix.setFocus()
        app.processEvents()
        self.assertTrue(window.postfix.hasFocus())

    def test_postfix_updates_preview_and_selected_output(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        window.select(self.source)
        self.assertEqual(window.postfix.text(), "_")
        window.postfix.setText("_clean")
        self.assertEqual(window.status.text(), "Output: example photo_clean.jpg")
        called = threading.Event()
        received = []

        def fake_denoise(source, destination, overwrite, report, cancellation, worker):
            received.append(destination)
            called.set()

        with mock.patch.object(denoise_gui, "process_batch", fake_batch(fake_denoise)), \
             mock.patch.object(denoise_gui.QMessageBox, "information"):
            window.start()
            self.assertTrue(called.wait(5))
            for _ in range(100):
                window.poll()
                if not window.busy:
                    break
                threading.Event().wait(0.01)
        self.assertEqual(received, [self.root / "example photo_clean.jpg"])
        self.assertTrue(window.postfix.isEnabled())
        self.assertIsNotNone(app)

    def test_invalid_postfix_is_reported_and_cannot_start(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        window.select(self.source)
        for postfix in ("", "../outside", r"\outside"):
            with self.subTest(postfix=postfix):
                window.postfix.setText(postfix)
                self.assertFalse(window.start_button.isEnabled())
                self.assertIn("postfix", window.status.text())
                with mock.patch.object(denoise_gui, "process_batch") as denoise:
                    window.start()
                    denoise.assert_not_called()
        window.postfix.setText("_valid")
        self.assertTrue(window.start_button.isEnabled())
        self.assertIsNotNone(app)

    def test_output_path_rejects_source_alias(self):
        alias = self.root / "example photo_.jpg"
        alias.symlink_to(self.source)
        with self.assertRaisesRegex(ValueError, "original image"):
            denoise_gui.output_path(self.source)

    def test_start_updates_progress_and_shows_completion_in_window(self):
        app = QApplication.instance() or QApplication([])
        window = denoise_gui.DenoiseApp()
        self.addCleanup(window.close)
        window.select(self.source)
        called = threading.Event()

        def fake_denoise(source, destination, overwrite, report, cancellation, worker):
            report("progress", 50)
            report("progress", 100)
            called.set()

        with mock.patch.object(denoise_gui, "process_batch", fake_batch(fake_denoise)), \
             mock.patch.object(denoise_gui.QMessageBox, "information") as notify:
            window.start()
            self.assertTrue(called.wait(5))
            # The worker posts the completion event immediately after returning.
            for _ in range(100):
                window.poll()
                if not window.busy:
                    break
                threading.Event().wait(0.01)
            self.assertFalse(window.busy)
            self.assertEqual(window.progress.value(), 100)
            self.assertFalse(window.start_button.isEnabled())
            self.assertEqual(window.sources, [])
            self.assertEqual(window.drop.text(), "Drop JPG images here\nor use Browse")
            self.assertEqual(
                window.status.text(),
                f"Denoising complete. Saved: {denoise_gui.output_path(self.source)}",
            )
            notify.assert_not_called()
        self.assertIsNotNone(app)


if __name__ == "__main__":
    unittest.main()
