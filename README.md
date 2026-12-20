# Photo Noise Cleaner

Photo Noise Cleaner is a Python desktop GUI for batch-denoising JPEG photos.
The denoising implementation and models come from the upstream
[nind-denoise](https://github.com/trougnouf/nind-denoise) project, included as
the `nind-denoise/` Git submodule. This repository contains the GUI, its
worker, GUI-specific integration, and tests; it does not fork the upstream
denoising code.

## Screenshot

![Photo Noise Cleaner GUI](gui-screenshot.png)

## What it does

- Accepts multiple JPEGs by drag-and-drop or file selection.
- Loads the model once per batch and processes images sequentially.
- Writes denoised JPEGs with a configurable filename postfix, or can replace
  the originals after confirmation.
- Preserves image metadata and ICC profiles, including captions, and handles
  EXIF/XMP orientation.
- Continues after per-image failures and reports them when the batch ends.

## Repository layout

```text
nind-denoise/                         Upstream denoiser and bundled model
patches/denoise-image-gui-api.patch   GUI-required reusable inference API
src/
  denoise_gui.py                      Desktop interface and batch orchestration
  denoise_worker.py                   Persistent inference worker
tests/test_denoise_gui.py             GUI and batch behavior tests
requirements.txt                      Python dependencies for the application
requirements-gui.txt                  GUI-only Python dependency
```

The integration patch makes the upstream image-denoising command importable
and lets the worker reuse a loaded model. It is tracked here rather than
committed to the upstream submodule.

## Requirements

- Python and pip, with the dependencies in `requirements.txt`. These include
  the dependencies listed in the upstream [README](nind-denoise/README.md)
  and the GUI's dependencies.
- ExifTool (`exiftool`) installed separately and available on `PATH`.

For GPU acceleration, see the [PyTorch installation instructions](https://pytorch.org/get-started/locally/)
for a build appropriate for your system.

## Set up and run

Clone this repository with its submodule, or initialize the submodule in an
existing checkout:

```bash
git clone --recurse-submodules <photo-noise-cleaner-repository-url>
# or, from an existing checkout:
git submodule update --init --recursive
```

Create a virtual environment and install the Python dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Alternatively, install the requirements into an existing Python environment,
such as the `torch` pipx environment, using its Python executable.

Apply the GUI integration patch once after initializing the submodule:

```bash
git -C nind-denoise apply ../patches/denoise-image-gui-api.patch
```

The patch appears as a local modification inside the submodule. Keep the patch
file tracked in this repository; do not commit the modified denoiser file to
the upstream submodule. If you update the submodule revision, verify that this
patch still applies.

Run the GUI from the activated environment:

```bash
python src/denoise_gui.py
```

The default output postfix is `_`, so `photo.jpg` becomes `photo_.jpg`.
Existing outputs require confirmation before replacement. The alternative
**Overwrite original images** mode replaces files in place and does not keep a
backup. If an image cannot be processed or its metadata cannot be copied, no
partial output is published for it.

The bundled legacy model uses unrestricted PyTorch checkpoint loading. Only
use a model from a source you trust.

## Tests

The tests use Qt's offscreen platform. ExifTool must be installed for tests
that verify metadata copying:

```bash
QT_QPA_PLATFORM=offscreen \
  python -m unittest discover -s tests
```

## License

This project is distributed under the GNU General Public License, version 3.
See [LICENSE](LICENSE). The upstream submodule is separately covered by its
own license file.
