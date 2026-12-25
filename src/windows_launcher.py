"""Entrypoint used by the Windows application bundle."""

import os
import sys


def connect_standard_streams():
    if sys.stdin is None:
        sys.stdin = os.fdopen(0, "r", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = os.fdopen(1, "w", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = os.fdopen(2, "w", encoding="utf-8", buffering=1)


def verify_release_version(expected):
    from denoise_gui import application_release_tag

    actual = application_release_tag()
    if not actual or (expected and actual != expected):
        raise RuntimeError(f"Windows package release version mismatch: expected {expected!r}, got {actual!r}.")
    return actual


def main():
    if "--worker" in sys.argv[1:]:
        sys.argv.remove("--worker")
        connect_standard_streams()
        sys.stdout.reconfigure(line_buffering=True, write_through=True)
        from denoise_worker import main as worker_main
        worker_main()
        return 0

    if "--self-test" in sys.argv[1:]:
        connect_standard_streams()
        import subprocess
        import cv2
        import numpy
        import PySide6
        import torch
        import torchvision
        import denoise_worker

        from PySide6.QtWidgets import QApplication
        from denoise_gui import APP_ROOT, MODEL, application_icon, exiftool_executable

        executable = exiftool_executable()
        required = (
            MODEL,
            APP_ROOT / "nind-denoise" / "src" / "nind_denoise" / "configs" / "common_conf_default.yaml",
            APP_ROOT / "nind-denoise" / "src" / "common",
            APP_ROOT / "PhotoNoiseCleaner.svg",
            APP_ROOT / "PhotoNoiseCleaner.ico",
        )
        missing = [str(path) for path in required if not path.exists()]
        if executable is None:
            missing.append("exiftool.exe")
        if missing:
            raise RuntimeError("Windows package is missing required files: " + ", ".join(missing))
        app = QApplication.instance() or QApplication([])
        if application_icon().pixmap(32, 32).isNull():
            raise RuntimeError("Windows package application icon could not be rendered.")
        version = verify_release_version(os.environ.get("PHOTO_NOISE_RELEASE_TAG"))
        subprocess.run([executable, "-ver"], capture_output=True, text=True, check=True)
        print(
            f"Windows bundle {version} OK: torch {torch.__version__}, torchvision {torchvision.__version__}, "
            f"NumPy {numpy.__version__}, OpenCV {cv2.__version__}, Qt {PySide6.__version__}, "
            f"worker {denoise_worker.__name__}"
        )
        return 0

    from denoise_gui import main as gui_main
    return gui_main()


if __name__ == "__main__":
    try:
        exit_code = main()
    except Exception:
        if "--self-test" not in sys.argv[1:]:
            raise
        import traceback
        traceback.print_exc()
        exit_code = 1
    sys.exit(exit_code)
