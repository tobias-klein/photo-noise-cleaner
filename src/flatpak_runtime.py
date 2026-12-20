"""Select the optional Flatpak CUDA stack for the inference worker."""

import ctypes
import os
from pathlib import Path
import sys


FLATPAK_ID = "io.github.tobias_klein.PhotoNoiseCleaner"
CUDA_EXTENSION = Path("/app/cuda")


def has_nvidia_device():
    try:
        driver = ctypes.CDLL("libcuda.so.1")
    except OSError:
        return False
    count = ctypes.c_int()
    return driver.cuInit(0) == 0 and driver.cuDeviceGetCount(ctypes.byref(count)) == 0 and count.value > 0


def configure_worker_environment(env):
    if env.get("FLATPAK_ID") != FLATPAK_ID:
        return None
    env.pop("PHOTO_NOISE_FLATPAK_CUDA", None)
    env.pop("PHOTO_NOISE_FLATPAK_CUDA_FALLBACK", None)
    marker = CUDA_EXTENSION / "abi-1"
    python_dir = CUDA_EXTENSION / "python"
    if not marker.is_file():
        if python_dir.exists():
            raise RuntimeError("The installed NVIDIA extension is incompatible with this version of Photo Noise Cleaner.")
        return "Device: CPU (optional NVIDIA extension not installed)."
    if not all((python_dir / package / "__init__.py").is_file() for package in ("torch", "torchvision")):
        raise RuntimeError("The installed NVIDIA extension is incomplete; reinstall it.")
    if not has_nvidia_device():
        return "Device: CPU (no compatible NVIDIA driver or GPU available)."
    env["PYTHONPATH"] = os.pathsep.join((str(python_dir), env.get("PYTHONPATH", "")))
    env["PHOTO_NOISE_FLATPAK_CUDA"] = "1"
    return None


def validate_worker_cuda():
    if os.environ.get("FLATPAK_ID") != FLATPAK_ID or os.environ.get("PHOTO_NOISE_FLATPAK_CUDA") != "1":
        return
    import torch
    import torchvision

    python_dir = (CUDA_EXTENSION / "python").resolve()
    if torch.__version__ != "2.8.0+cu128" or torchvision.__version__ != "0.23.0+cu128" or not all(
        Path(module.__file__).resolve().is_relative_to(python_dir)
        for module in (torch, torchvision)
    ):
        raise RuntimeError("The NVIDIA extension contains an incompatible PyTorch installation; reinstall it.")


def prepare_worker_cuda():
    if os.environ.get("FLATPAK_ID") != FLATPAK_ID or os.environ.get("PHOTO_NOISE_FLATPAK_CUDA") != "1":
        return
    validate_worker_cuda()
    import torch

    if not torch.cuda.is_available():
        env = os.environ.copy()
        env.pop("PHOTO_NOISE_FLATPAK_CUDA")
        env["PHOTO_NOISE_FLATPAK_CUDA_FALLBACK"] = "1"
        cuda_path = str(CUDA_EXTENSION / "python")
        env["PYTHONPATH"] = os.pathsep.join(
            path for path in env.get("PYTHONPATH", "").split(os.pathsep) if path != cuda_path
        )
        os.execve(sys.executable, [sys.executable, "-u", *sys.argv], env)
