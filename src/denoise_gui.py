"""Drag-and-drop interface for the bundled NIND denoiser."""

import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import queue
import re
import shutil
import signal
import stat
import subprocess
from subprocess import Popen
import sys
import tempfile
import threading

import numpy as np
from PIL import Image, ImageOps
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar,
    QProgressDialog, QPushButton, QVBoxLayout, QWidget,
)

import cuda_installer
from flatpak_runtime import configure_worker_environment


APP_ROOT = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
           else Path(__file__).resolve().parent.parent)
SCRIPT_DIR = APP_ROOT if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
REPO_ROOT = APP_ROOT
NIND_DENOISE_ROOT = REPO_ROOT / "nind-denoise"


def model_path(root, windows_bundle):
    models = root / "models/nind_denoise"
    if windows_bundle:
        return models / "generator_280.pt"
    return (
        models
        / (
            "2019-08-03T16:14_nn_train.py_--g_network_UNet_--weight_SSIM_1"
            "_--batch_size_65_--test_reserve_ursulines-red_stefantiek"
            "_ursulines-building_MuseeL-Bobo_CourtineDeVillersDebris_MuseeL-Bobo-C500D"
            "_--train_data_datasets-train-NIND_128_96_--g_model_path_models-20"
        )
        / "generator_280.pt"
    )


MODEL = model_path(NIND_DENOISE_ROOT, sys.platform == "win32" and getattr(sys, "frozen", False))
TILE_PROGRESS = re.compile(r"^(\d+)/(\d+)$")
RESULT_PREFIX = "NIND_WORKER_RESULT "
DEVICE_PREFIX = "NIND_WORKER_DEVICE "
NOTE_PREFIX = "NIND_WORKER_NOTE "
SETTINGS_NO_ERROR = QSettings.Status.NoError
APP_ID = "io.github.tobias_klein.PhotoNoiseCleaner"


def is_windows_bundle():
    return sys.platform == "win32" and getattr(sys, "frozen", False)


def application_release_tag():
    if is_windows_bundle():
        return cuda_installer.read_release_tag(APP_ROOT / "release-tag")
    return cuda_installer.release_tag()


def application_icon():
    if is_windows_bundle():
        return QIcon(str(APP_ROOT / "PhotoNoiseCleaner.svg"))
    icon = QIcon.fromTheme(APP_ID)
    if not icon.isNull():
        return icon
    candidates = (
        REPO_ROOT / "packaging" / "flatpak" / f"{APP_ID}.svg",
        REPO_ROOT / f"{APP_ID}.svg",
        Path(f"/app/share/icons/hicolor/scalable/apps/{APP_ID}.svg"),
        Path(f"/usr/share/icons/hicolor/scalable/apps/{APP_ID}.svg"),
    )
    for candidate in candidates:
        if candidate.is_file():
            icon = QIcon(str(candidate))
            if not icon.isNull():
                return icon
    return icon


class DenoisingCancelled(Exception):
    pass


class Cancellation:
    def __init__(self):
        self.event = threading.Event()
        self.lock = threading.Lock()
        self.process = None

    def check(self):
        if self.event.is_set():
            raise DenoisingCancelled()

    def register(self, process):
        with self.lock:
            self.process = process
            if self.event.is_set():
                process.terminate()

    def unregister(self):
        with self.lock:
            self.process = None

    def cancel(self):
        with self.lock:
            self.event.set()
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()

    def kill(self):
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                self.process.kill()


class DenoiseWorker:
    def __init__(self, cancellation, target=None):
        self.cancellation = cancellation
        self.target = target
        self.process = None
        self.device_note = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self.process is not None:
            try:
                self.process.stdin.close()
                self.process.wait()
            finally:
                self.cancellation.unregister()
                self.process.stdout.close()
                self.process = None

    def run(self, source, destination, report):
        self.cancellation.check()
        if self.process is None:
            worker_args = [
                "--network", "UNet", "--model_path", str(MODEL),
                "--device", "0", "--exif_method", "noexif",
            ]
            command = ([sys.executable, "--worker", *worker_args]
                       if getattr(sys, "frozen", False)
                       else [sys.executable, "-u", str(SCRIPT_DIR / "denoise_worker.py"), *worker_args])
            env = os.environ.copy()
            env["TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"] = "1"
            env["PYTHONUTF8"] = "1"
            python_paths = [
                NIND_DENOISE_ROOT / "src/nind_denoise",
                NIND_DENOISE_ROOT / "src",
            ]
            if env.get("PYTHONPATH"):
                python_paths.append(Path(env["PYTHONPATH"]))
            env["PYTHONPATH"] = os.pathsep.join(map(str, python_paths))
            if self.target is None:
                self.device_note = configure_worker_environment(env)
            else:
                target = self.target
                env["PYTHONPATH"] = os.pathsep.join((str(SCRIPT_DIR), env["PYTHONPATH"]))
                command = [
                    "flatpak-spawn", "--host", "--watch-bus", "--directory=/", "flatpak", "run", target.option,
                    f"--arch={target.arch}", f"--commit={target.commit}",
                    f"--cwd={NIND_DENOISE_ROOT / 'src/nind_denoise'}",
                    *cuda_installer.worker_permissions(),
                    f"--env=PYTHONPATH={env['PYTHONPATH']}",
                    "--env=TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1",
                    *([f"--env=CUDA_VISIBLE_DEVICES={env['CUDA_VISIBLE_DEVICES']}"]
                      if "CUDA_VISIBLE_DEVICES" in env else []),
                    "--command=python3",
                    f"{cuda_installer.FLATPAK_ID}/{target.arch}/{target.branch}",
                    str(SCRIPT_DIR / "denoise_worker_launcher.py"), *command[2:],
                ]
            self.process = Popen(
                command, cwd=NIND_DENOISE_ROOT / "src/nind_denoise", env=env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
            )
            self.cancellation.register(self.process)
        process = self.process
        self.cancellation.check()
        if process.poll() is not None:
            raise RuntimeError(f"Denoising worker exited unexpectedly (exit {process.returncode}).")
        try:
            process.stdin.write(json.dumps({"input": str(source), "output": str(destination)}) + "\n")
            process.stdin.flush()
        except BrokenPipeError as exc:
            self.cancellation.check()
            raise RuntimeError("Denoising worker stopped unexpectedly.") from exc
        lines = []
        for line in process.stdout:
            line = line.rstrip()
            if line.startswith(NOTE_PREFIX):
                self.device_note = line[len(NOTE_PREFIX):]
                continue
            if line.startswith(DEVICE_PREFIX):
                device = line[len(DEVICE_PREFIX):]
                report("device", self.device_note if device == "cpu" and self.device_note else f"Device: {device}")
                continue
            if line.startswith(RESULT_PREFIX):
                result = json.loads(line[len(RESULT_PREFIX):])
                if result["error"]:
                    raise RuntimeError("Denoising failed:\n" + result["error"])
                return
            lines.append(line)
            lines = lines[-30:]
            match = TILE_PROGRESS.fullmatch(line)
            if match:
                current, total = map(int, match.groups())
                if total:
                    report("progress", min(99, 100 * current / total))
                    report("status", f"Denoising tile {current + 1} of {total}...")
            elif "cuda not available" in line.lower():
                report("device", "CUDA unavailable; using CPU (this can be slow).")
        self.cancellation.check()
        raise RuntimeError("Denoising worker stopped unexpectedly:\n" + "\n".join(lines))


def batch_outputs(sources, postfix):
    destinations = [output_path(source, postfix) for source in sources]
    source_paths = {source.resolve() for source in sources}
    seen = set()
    for destination in destinations:
        resolved = destination.resolve()
        if resolved in source_paths or any(
            destination.exists() and os.path.samefile(destination, source)
            for source in sources
        ):
            raise ValueError(f"Output would overwrite a selected input: {destination}")
        if resolved in seen:
            raise ValueError(f"Multiple images would use the same output: {destination}")
        seen.add(resolved)
    return destinations


def output_path(source, postfix="_"):
    if not postfix or any(char in postfix for char in ("/", "\\", "\0", "\n", "\r")):
        raise ValueError("Enter a non-empty postfix without path separators or line breaks.")
    destination = source.with_name(f"{source.stem}{postfix}.jpg")
    if destination.exists() and os.path.samefile(source, destination):
        raise ValueError("The output must not overwrite the original image.")
    return destination


def prepare_input(source, destination):
    with Image.open(source) as image:
        if image.format != "JPEG":
            raise ValueError("The selected file is not a JPEG image.")
        orientation_applied = image.getexif().get(274) in range(2, 9)
        image = ImageOps.exif_transpose(image)
        width, height = image.size
        icc_profile = image.info.get("icc_profile")
        image = image.convert("RGB")
        if width < 440 or height < 440:
            pixels = np.asarray(image)
            pixels = np.pad(
                pixels,
                ((0, max(0, 440 - height)), (0, max(0, 440 - width)), (0, 0)),
                mode="edge",
            )
            image = Image.fromarray(pixels)
        image.save(destination, format="PNG")
    return (width, height), icc_profile, orientation_applied


def run_exiftool(*arguments):
    executable = exiftool_executable()
    if executable is None:
        raise RuntimeError("ExifTool is required to copy image metadata; install it and try again.")
    try:
        result = subprocess.run(
            [executable, *map(str, arguments)], capture_output=True, text=True, check=True
        )
    except FileNotFoundError as exc:
        raise RuntimeError("ExifTool is required to copy image metadata; install it and try again.") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"ExifTool could not copy image metadata: {exc.stderr.strip()}") from exc
    if result.stderr.strip():
        logging.warning("ExifTool: %s", result.stderr.strip())
    return result.stdout


def exiftool_executable():
    executable = shutil.which("exiftool")
    if executable:
        return executable
    bundled = APP_ROOT / "exiftool.exe"
    return str(bundled) if bundled.is_file() else None


def copy_metadata(source, destination, size, orientation_applied):
    dimensions = {
        "IFD0:ImageWidth": size[0],
        "IFD0:ImageHeight": size[1],
        "ExifIFD:ExifImageWidth": size[0],
        "ExifIFD:ExifImageHeight": size[1],
        "XMP-tiff:ImageWidth": size[0],
        "XMP-tiff:ImageHeight": size[1],
        "XMP-exif:ExifImageWidth": size[0],
        "XMP-exif:ExifImageHeight": size[1],
    }
    source_tags = json.loads(run_exiftool(
        "-json", "-G1", "-n", *(f"-{tag}" for tag in dimensions), source
    ))[0]
    corrected = [f"-{tag}={value}" for tag, value in dimensions.items() if tag in source_tags]
    orientation = []
    if orientation_applied:
        orientation.extend(("-EXIF:Orientation=", "-XMP-tiff:Orientation="))
    run_exiftool(
        "-overwrite_original", "-TagsFromFile", source, "-all:all",
        *corrected, *orientation, destination
    )


@dataclass
class PreparedImage:
    source: Path
    destination: Path
    overwrite: bool
    temp: tempfile.TemporaryDirectory
    size: tuple
    icc_profile: bytes | None
    orientation_applied: bool

    @property
    def directory(self):
        return Path(self.temp.name)


def prepare_job(source, destination, overwrite, cancellation):
    cancellation.check()
    if not MODEL.is_file():
        raise FileNotFoundError(f"Bundled model not found: {MODEL}")
    if not source.is_file():
        raise FileNotFoundError(f"Input image not found: {source}")
    if exiftool_executable() is None:
        raise RuntimeError("ExifTool is required to copy image metadata; install it and try again.")
    temp = tempfile.TemporaryDirectory(prefix=".nind-denoise-", dir=destination.parent)
    try:
        size, icc_profile, orientation_applied = prepare_input(source, Path(temp.name) / "input.png")
        cancellation.check()
        return PreparedImage(source, destination, overwrite, temp, size, icc_profile, orientation_applied)
    except BaseException:
        temp.cleanup()
        raise


def infer_job(job, worker, report, cancellation):
    cancellation.check()
    report("status", "Loading model and starting denoising..." if worker.process is None else "Starting denoising...")
    output_tif = job.directory / "output.tif"
    worker.run(job.directory / "input.png", output_tif, report)
    cancellation.check()
    if not output_tif.is_file():
        raise RuntimeError("Denoising finished without producing an image.")


def save_job(job, cancellation):
    try:
        cancellation.check()
        output_jpg = job.directory / "output.jpg"
        with Image.open(job.directory / "output.tif") as image:
            if image.width < job.size[0] or image.height < job.size[1]:
                raise RuntimeError("Denoised image is smaller than the input.")
            image = image.crop((0, 0, *job.size)).convert("RGB")
            options = {"quality": 94}
            if job.icc_profile:
                options["icc_profile"] = job.icc_profile
            image.save(output_jpg, format="JPEG", **options)
        cancellation.check()
        copy_metadata(job.source, output_jpg, job.size, job.orientation_applied)
        cancellation.check()
        with cancellation.lock:
            cancellation.check()
            if job.overwrite:
                if job.destination.exists() and os.path.samefile(job.source, job.destination):
                    os.chmod(output_jpg, stat.S_IMODE(job.destination.stat().st_mode))
                os.replace(output_jpg, job.destination)
            else:
                os.link(output_jpg, job.destination)
    finally:
        job.temp.cleanup()


def denoise(source, destination, overwrite, report, cancellation=None, worker=None):
    if cancellation is None:
        cancellation = Cancellation()
    report("status", "Preparing image...")
    job = prepare_job(source, destination, overwrite, cancellation)
    try:
        if worker is None:
            with DenoiseWorker(cancellation) as worker:
                infer_job(job, worker, report, cancellation)
        else:
            infer_job(job, worker, report, cancellation)
        report("status", "Saving JPEG...")
        save_job(job, cancellation)
    finally:
        job.temp.cleanup()
    report("progress", 100)


def process_batch(jobs, cancellation, emit, target=None):
    failures = []
    completed = 0
    total = len(jobs)
    pending_prepare = None
    pending_save = None
    prepared = None

    def progress(index, kind, value):
        if kind == "progress":
            emit("progress", (completed + value / 100) * 100 / total)
        elif kind == "status":
            prefix = f"Image {index + 1}/{total} ({jobs[index][0].name}): " if total > 1 else ""
            emit("status", prefix + value)
        else:
            emit(kind, value)

    def collect_save(future, index):
        nonlocal completed
        try:
            future.result()
        except DenoisingCancelled:
            raise
        except Exception as exc:
            failures.append(f"{jobs[index][0]}: {exc}")
        completed += 1
        emit("progress", completed * 100 / total)

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="prepare") as preparing, \
         ThreadPoolExecutor(max_workers=1, thread_name_prefix="save") as saving, \
         DenoiseWorker(cancellation, target) as worker:
        try:
            pending_prepare = preparing.submit(prepare_job, *jobs[0], cancellation)
            for index, (source, _, _) in enumerate(jobs):
                cancellation.check()
                try:
                    prepared = pending_prepare.result()
                except DenoisingCancelled:
                    raise
                except Exception as exc:
                    failures.append(f"{source}: {exc}")
                    if pending_save:
                        collect_save(*pending_save)
                        pending_save = None
                    completed += 1
                    emit("progress", completed * 100 / total)
                    prepared = None
                pending_prepare = (
                    preparing.submit(prepare_job, *jobs[index + 1], cancellation)
                    if index + 1 < total else None
                )
                if prepared is None:
                    continue
                try:
                    infer_job(prepared, worker, lambda kind, value: progress(index, kind, value), cancellation)
                except DenoisingCancelled:
                    raise
                except Exception as exc:
                    failures.append(f"{source}: {exc}")
                    prepared.temp.cleanup()
                    prepared = None
                    if pending_save:
                        collect_save(*pending_save)
                        pending_save = None
                    completed += 1
                    emit("progress", completed * 100 / total)
                    continue
                if pending_save:
                    collect_save(*pending_save)
                    pending_save = None
                cancellation.check()
                emit("status", f"Saving {source.name}...")
                pending_save = (saving.submit(save_job, prepared, cancellation), index)
                prepared = None
            if pending_save:
                collect_save(*pending_save)
                pending_save = None
        finally:
            if prepared is not None:
                prepared.temp.cleanup()
            if pending_prepare is not None:
                try:
                    unused = pending_prepare.result()
                except Exception:
                    pass
                else:
                    unused.temp.cleanup()
    return failures


class DropLabel(QLabel):
    def __init__(self, app):
        super().__init__("Drop JPG images here\nor use Browse")
        self.app = app
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumHeight(120)
        self.setStyleSheet("border: 2px dashed #888; border-radius: 6px; padding: 15px;")

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if not urls or any(not url.isLocalFile() for url in urls):
            QMessageBox.critical(self, "Invalid selection", "Drop local JPEG images only.")
            return
        self.app.select([url.toLocalFile() for url in urls])


class DenoiseApp(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Photo Noise Cleaner")
        icon = application_icon()
        self.setWindowIcon(icon)
        app = QApplication.instance()
        if app is not None:
            app.setWindowIcon(icon)
        self.setMinimumSize(480, 450)
        self.resize(520, 500)
        self.events = queue.Queue()
        self.sources = []
        self.busy = False
        self.cancellation = Cancellation()
        self.interrupted = False
        self.cuda_target = None
        self.cuda_operation = None
        self.cuda_cancel = threading.Event()
        self.cuda_dialog = None
        self.settings = QSettings("PhotoNoiseCleaner", "PhotoNoiseCleaner")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        title = QLabel("Denoise JPEG images")
        title.setStyleSheet("font-size: 20px; font-weight: bold;")
        layout.addWidget(title)
        self.drop = DropLabel(self)
        layout.addWidget(self.drop, 1)
        postfix_row = QHBoxLayout()
        postfix_row.addWidget(QLabel("Filename postfix:"))
        self.postfix = QLineEdit("_")
        self.postfix.textChanged.connect(self.update_output_preview)
        postfix_row.addWidget(self.postfix)
        layout.addLayout(postfix_row)
        self.overwrite_originals = QCheckBox("Overwrite original images")
        self.overwrite_originals.toggled.connect(self.output_mode_changed)
        layout.addWidget(self.overwrite_originals)
        buttons = QHBoxLayout()
        self.browse_button = QPushButton("Browse...")
        self.browse_button.clicked.connect(self.browse)
        buttons.addWidget(self.browse_button)
        self.clear_button = QPushButton("Clear")
        self.clear_button.clicked.connect(self.clear)
        self.clear_button.setEnabled(False)
        buttons.addWidget(self.clear_button)
        buttons.addStretch()
        self.start_button = QPushButton("Start denoising")
        self.start_button.setEnabled(False)
        self.start_button.clicked.connect(self.start)
        buttons.addWidget(self.start_button)
        layout.addLayout(buttons)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        layout.addWidget(self.progress)
        self.status = QLabel("Select images to begin.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.device = QLabel("Device: determined when denoising starts")
        self.device.setWordWrap(True)
        layout.addWidget(self.device)
        try:
            release_tag = application_release_tag()
        except (OSError, ValueError):
            logging.exception("Invalid release configuration")
            release_tag = None
        is_release = release_tag is not None and not is_windows_bundle()
        self.cuda_button = None
        if is_release:
            try:
                extension_installed = not cuda_installer.extension_missing()
            except RuntimeError:
                logging.exception("Could not verify the installed NVIDIA extension")
                extension_installed = False
            if not extension_installed:
                self.cuda_button = QPushButton("NVIDIA extension...")
                self.cuda_button.clicked.connect(self.check_cuda_manually)
                layout.addWidget(self.cuda_button)
            if not extension_installed and self.settings.value("cuda/automatic_offer", True, type=bool):
                QTimer.singleShot(0, self.check_cuda_automatically)

        footer = QHBoxLayout()
        footer.addStretch()
        self.version_label = QLabel(f"Version: {release_tag or 'development build'}")
        self.version_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.version_label.setStyleSheet("color: palette(mid); font-size: 11px;")
        self.version = self.version_label
        footer.addWidget(self.version_label)
        layout.addLayout(footer)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(100)
        self.browse_button.setFocus()

    def hide_cuda_button(self):
        if self.cuda_button is not None:
            self.cuda_button.hide()

    def check_cuda_automatically(self):
        self.check_cuda(manual=False)

    def set_cuda_automatic_offer(self, enabled):
        self.settings.setValue("cuda/automatic_offer", enabled)
        self.settings.sync()
        if self.settings.status() != SETTINGS_NO_ERROR:
            logging.error("Could not save NVIDIA extension preference")
            QMessageBox.warning(
                self, "NVIDIA extension preference",
                "Could not save the NVIDIA extension preference. Check your settings directory permissions.",
            )

    def check_cuda_manually(self):
        self.set_cuda_automatic_offer(True)
        if self.cuda_target is not None:
            QMessageBox.information(self, "NVIDIA extension", "The NVIDIA extension is already installed.")
            return
        self.check_cuda(manual=True)

    def check_cuda(self, manual):
        if self.cuda_operation is not None:
            return
        self.cuda_operation = "checking"

        def work():
            try:
                tag = cuda_installer.eligible()
                release = cuda_installer.discover(tag) if tag else None
            except Exception as exc:
                logging.exception("Could not check for the NVIDIA extension")
                self.events.put(("cuda_check_error", (manual, str(exc))))
            else:
                self.events.put(("cuda_checked", (manual, release)))

        threading.Thread(target=work, daemon=True).start()

    def offer_cuda(self, manual, release):
        self.cuda_operation = None
        if release is None:
            if manual:
                QMessageBox.information(
                    self, "NVIDIA extension", "No compatible NVIDIA extension download is currently available."
                )
            return
        if QMessageBox.question(
            self, "Install NVIDIA extension?",
            "A compatible NVIDIA GPU was detected. Download and install the optional NVIDIA extension "
            f"({sum(part.size for part in release.parts) / 1024**3:.1f} GiB) for GPU acceleration?\n\n"
            "Downloading and installing it may take a few minutes because of its large size.\n"
            "System-wide installations may require administrator authentication.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            self.set_cuda_automatic_offer(False)
            return
        self.cuda_cancel = threading.Event()
        self.cuda_operation = "installing"
        self.cuda_dialog = QProgressDialog("Preparing installation...", "Cancel", 0, 100, self)
        self.cuda_dialog.setWindowTitle("Installing NVIDIA extension")
        self.cuda_dialog.setAutoClose(False)
        self.cuda_dialog.setAutoReset(False)
        self.cuda_dialog.canceled.connect(self.cuda_cancel.set)
        self.cuda_dialog.show()

        def work():
            try:
                target = cuda_installer.install(
                    release, self.cuda_cancel,
                    lambda done, total: self.events.put(("cuda_progress", (done, total))),
                    lambda text: self.events.put(("cuda_status", text)),
                )
            except cuda_installer.Cancelled:
                self.events.put(("cuda_cancelled", None))
            except Exception as exc:
                logging.exception("Could not install the NVIDIA extension")
                self.events.put(("cuda_install_error", str(exc)))
            else:
                self.events.put(("cuda_installed", target))

        threading.Thread(target=work, daemon=True).start()

    def select(self, paths):
        if self.busy:
            return
        if isinstance(paths, (str, Path)):
            paths = [paths]
        paths = [Path(path).absolute() for path in paths]
        invalid = [path for path in paths if path.suffix.lower() not in (".jpg", ".jpeg") or not path.is_file()]
        if invalid:
            QMessageBox.critical(self, "Invalid image", f"Choose existing .jpg or .jpeg files:\n{invalid[0]}")
            return
        existing = {path.resolve() for path in self.sources}
        for path in paths:
            resolved = path.resolve()
            if resolved not in existing:
                self.sources.append(path)
                existing.add(resolved)
        self.update_selection()
        self.progress.setValue(0)
        self.update_output_preview()

    def update_selection(self):
        if not self.sources:
            self.drop.setText("Drop JPG images here\nor use Browse")
        elif len(self.sources) == 1:
            self.drop.setText(str(self.sources[0]))
        else:
            names = "\n".join(path.name for path in self.sources[:6])
            extra = f"\n... and {len(self.sources) - 6} more" if len(self.sources) > 6 else ""
            self.drop.setText(f"{len(self.sources)} images selected:\n{names}{extra}")
        self.clear_button.setEnabled(bool(self.sources))

    def clear(self):
        if self.busy:
            return
        self.sources.clear()
        self.update_selection()
        self.start_button.setEnabled(False)
        self.progress.setValue(0)
        self.status.setText("Select images to begin.")

    def update_output_preview(self):
        if not self.sources or self.busy:
            return
        if self.overwrite_originals.isChecked():
            self.status.setText(f"Ready to overwrite {len(self.sources)} original image(s).")
            self.start_button.setEnabled(True)
            return
        try:
            destinations = batch_outputs(self.sources, self.postfix.text())
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))
            self.start_button.setEnabled(False)
        else:
            if len(destinations) == 1:
                self.status.setText(f"Output: {destinations[0].name}")
            else:
                self.status.setText(f"Ready to denoise {len(destinations)} images.")
            self.start_button.setEnabled(True)

    def output_mode_changed(self):
        self.postfix.setEnabled(not self.overwrite_originals.isChecked() and not self.busy)
        self.update_output_preview()

    def browse(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Select JPEG images", "", "JPEG images (*.jpg *.jpeg *.JPG *.JPEG)")
        if paths:
            self.select(paths)

    def start(self):
        if self.busy or not self.sources:
            return
        jobs = []
        if self.overwrite_originals.isChecked():
            if QMessageBox.question(
                self, "Overwrite original images?",
                f"Replace {len(self.sources)} original image(s) with denoised JPEGs? "
                "The originals cannot be recovered through this application.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
            jobs = [(source, source.resolve(), True) for source in self.sources]
        else:
            try:
                destinations = batch_outputs(self.sources, self.postfix.text())
            except (ValueError, OSError) as exc:
                self.status.setText(str(exc))
                self.start_button.setEnabled(False)
                return
            for source, destination in zip(self.sources, destinations):
                overwrite = destination.exists()
                if overwrite and QMessageBox.question(
                    self, "Replace existing file?", f"{destination} already exists. Replace it?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                ) != QMessageBox.StandardButton.Yes:
                    continue
                jobs.append((source, destination, overwrite))
        if not jobs:
            self.status.setText("No images to process.")
            return
        skipped = len(self.sources) - len(jobs)
        self.cancellation = Cancellation()
        self.busy = True
        self.progress.setValue(0)
        self.start_button.setEnabled(False)
        self.browse_button.setEnabled(False)
        self.clear_button.setEnabled(False)
        self.postfix.setEnabled(False)
        self.overwrite_originals.setEnabled(False)
        self.device.setText("Device: detecting...")

        target = self.cuda_target

        def work():
            try:
                emit = lambda kind, value: self.events.put((kind, value))
                failures = (process_batch(jobs, self.cancellation, emit, target)
                            if target else process_batch(jobs, self.cancellation, emit))
            except DenoisingCancelled:
                failures = []
            except Exception as exc:
                failures = [f"Batch processing failed: {exc}"]
            self.events.put(("done", (jobs, failures, skipped)))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        if self.interrupted:
            if self.cuda_operation == "installing":
                self.cuda_cancel.set()
                if self.cuda_dialog:
                    self.cuda_dialog.setLabelText("Stopping installation...")
            if self.busy:
                if not self.cancellation.event.is_set():
                    self.cancellation.cancel()
                    self.status.setText("Stopping denoising...")
                    QTimer.singleShot(5000, self.cancellation.kill)
            elif self.cuda_operation != "installing":
                QApplication.quit()
                return
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                self.progress.setValue(int(value))
            elif kind == "cuda_checked":
                if not self.interrupted:
                    self.offer_cuda(*value)
            elif kind == "cuda_check_error":
                self.cuda_operation = None
                manual, error = value
                if manual and not self.interrupted:
                    QMessageBox.critical(self, "NVIDIA extension check failed", error)
            elif kind == "cuda_progress" and self.cuda_dialog:
                done, total = value
                self.cuda_dialog.setRange(0, 100)
                self.cuda_dialog.setValue(int(100 * done / total))
            elif kind == "cuda_status" and self.cuda_dialog:
                self.cuda_dialog.setLabelText(value)
                self.cuda_dialog.setRange(0, 0)
            elif kind in ("cuda_cancelled", "cuda_install_error", "cuda_installed"):
                self.cuda_operation = None
                if self.cuda_dialog:
                    self.cuda_dialog.close()
                    self.cuda_dialog = None
                if kind == "cuda_installed" and not self.interrupted:
                    self.cuda_target = value
                    self.hide_cuda_button()
                    QMessageBox.information(
                        self, "NVIDIA extension installed",
                        "The extension is installed. It will be used for the next batch when CUDA is available.",
                    )
                elif kind == "cuda_install_error" and not self.interrupted:
                    QMessageBox.critical(self, "NVIDIA extension installation failed", value)
            elif kind == "status":
                self.status.setText(value)
            elif kind == "device":
                self.device.setText(value)
            elif kind == "done":
                self.busy = False
                if self.interrupted:
                    QApplication.quit()
                    return
                self.browse_button.setEnabled(True)
                self.sources.clear()
                self.update_selection()
                self.start_button.setEnabled(False)
                self.overwrite_originals.setEnabled(True)
                self.postfix.setEnabled(not self.overwrite_originals.isChecked())
                jobs, failures, skipped = value
                skipped_text = f" {skipped} skipped." if skipped else ""
                if failures:
                    self.status.setText(
                        f"Finished: {len(jobs) - len(failures)} saved, {len(failures)} failed."
                        + skipped_text
                    )
                    QMessageBox.critical(self, "Denoising failed", "\n\n".join(failures))
                elif len(jobs) == 1:
                    self.status.setText(f"Denoising complete. Saved: {jobs[0][1]}" + skipped_text)
                else:
                    self.status.setText(f"Denoising complete. Saved {len(jobs)} images." + skipped_text)

    def closeEvent(self, event):
        if self.cuda_operation == "installing":
            QMessageBox.information(self, "Installation in progress", "Cancel or wait for the installation to finish.")
            event.ignore()
        elif self.busy:
            QMessageBox.information(self, "Denoising in progress", "Please wait for denoising to finish.")
            event.ignore()
        else:
            event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Photo Noise Cleaner")
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(application_icon())
    window = DenoiseApp()
    previous_handler = signal.signal(signal.SIGINT, lambda signum, frame: setattr(window, "interrupted", True))
    window.show()
    try:
        return app.exec()
    finally:
        signal.signal(signal.SIGINT, previous_handler)


if __name__ == "__main__":
    sys.exit(main())
