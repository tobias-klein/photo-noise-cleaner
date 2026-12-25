"""Persistent subprocess used by the desktop GUI."""

import json
import os
import sys
import traceback
from pathlib import Path

from flatpak_runtime import FLATPAK_ID, prepare_worker_cuda

PROJECT_ROOT = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                else Path(__file__).resolve().parents[1])
NIND_DENOISE_SRC = PROJECT_ROOT / "nind-denoise" / "src"
sys.path.insert(0, str(NIND_DENOISE_SRC))
sys.path.insert(0, str(NIND_DENOISE_SRC / "nind_denoise"))
import denoise_image


RESULT_PREFIX = "NIND_WORKER_RESULT "
DEVICE_PREFIX = "NIND_WORKER_DEVICE "


def main():
    args = denoise_image.parse_args()
    prepare_worker_cuda()
    model, device = denoise_image.load_model(args)
    device_name = str(device)
    if device_name == "cpu" and os.environ.get("FLATPAK_ID") == FLATPAK_ID \
            and os.environ.get("PHOTO_NOISE_FLATPAK_CUDA_FALLBACK") == "1":
        device_name += " (NVIDIA CUDA unavailable)"
    print(DEVICE_PREFIX + device_name, flush=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            args.input = request["input"]
            args.output = request["output"]
            denoise_image.denoise_image(args, model, device)
        except Exception:
            result = {"error": traceback.format_exc()}
        else:
            result = {"error": None}
        print(RESULT_PREFIX + json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
