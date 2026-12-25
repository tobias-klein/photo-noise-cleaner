from pathlib import Path
import sys
import time

from PIL import Image
from PySide6.QtWidgets import QApplication

sys.path.insert(0, "/app/share/photo-noise-cleaner/src")
import denoise_gui
import cuda_installer


root = Path(sys.argv[1])
require_cuda = "--require-cuda" in sys.argv[2:]
require_cpu = "--require-cpu" in sys.argv[2:]
transition = "--transition" in sys.argv[2:]
source = root / "flatpak-smoke-input.jpg"
output = denoise_gui.output_path(source)
if source.exists() or output.exists():
    raise SystemExit("Smoke test files already exist")

app = QApplication([])
if transition:
    cuda_installer.release_tag = lambda: None
window = denoise_gui.DenoiseApp()
assert window.windowTitle() == "Photo Noise Cleaner"
exif = Image.Exif()
exif[271] = "Flatpak smoke test"
Image.new("RGB", (40, 30), "blue").save(source, exif=exif)
events = []
try:
    if transition:
        assert not (cuda_installer.CUDA_EXTENSION / "abi-1").is_file()
        (root / "transition-ready").touch()
        deadline = time.monotonic() + 600
        while not (root / "transition-go").is_file():
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for extension installation")
            time.sleep(0.1)
        assert not (cuda_installer.CUDA_EXTENSION / "abi-1").is_file()
        target = cuda_installer.installation()
        with denoise_gui.DenoiseWorker(denoise_gui.Cancellation(), target) as worker:
            denoise_gui.denoise(source, output, False,
                                lambda kind, value: events.append((kind, value)), worker=worker)
    else:
        denoise_gui.denoise(source, output, False, lambda kind, value: events.append((kind, value)))
    with Image.open(output) as image:
        assert image.size == (40, 30)
        assert image.getexif().get(271) == "Flatpak smoke test"
    devices = [value for kind, value in events if kind == "device"]
    assert devices, "Inference worker did not report its device"
    if require_cuda:
        assert devices[-1].startswith("Device: cuda"), devices
    if require_cpu:
        assert devices[-1].lower().startswith("device: cpu"), devices
    print("Flatpak smoke test passed:", devices[-1], flush=True)
finally:
    source.unlink(missing_ok=True)
    output.unlink(missing_ok=True)
