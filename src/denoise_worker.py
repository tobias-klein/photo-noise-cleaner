"""Persistent subprocess used by the desktop GUI."""

import json
import sys
import traceback
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NIND_DENOISE_SRC = PROJECT_ROOT / "nind-denoise" / "src"
sys.path.insert(0, str(NIND_DENOISE_SRC))
sys.path.insert(0, str(NIND_DENOISE_SRC / "nind_denoise"))
import denoise_image


RESULT_PREFIX = "NIND_WORKER_RESULT "


def main():
    args = denoise_image.parse_args()
    model, device = denoise_image.load_model(args)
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
