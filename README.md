# Photo Noise Cleaner

High ISO settings make it possible to photograph in low light, but they also
introduce visible grain and color noise. Commercial photo editors that remove
this noise can be expensive and are often not available for Linux.

Photo Noise Cleaner is a free, open-source desktop application for batch-denoising
JPEG photos on **Linux and Windows**. It uses a neural network from
[nind-denoise](https://github.com/trougnouf/nind-denoise), preserves image metadata
and ICC profiles, and processes images locally without uploading them.

![Photo Noise Cleaner GUI](gui-screenshot.png)

## Before and after

<table>
<tr>
<td align="center"><strong>With noise</strong></td>
<td align="center"><strong>Denoised</strong></td>
</tr>
<tr>
<td><img src="sample_photos/new_york_example_with_noise.jpg" alt="New York photo with noise" width="100%"></td>
<td><img src="sample_photos/new_york_example_denoised.jpg" alt="New York photo denoised by Photo Noise Cleaner" width="100%"></td>
</tr>
</table>

## Features

- Select multiple JPEGs or drag and drop them into the window.
- Process a whole batch with the model loaded once.
- Save denoised JPEGs at quality 94 with a configurable filename postfix.
- Optionally replace original files after confirmation.
- Preserve captions and other metadata, ICC profiles, and EXIF/XMP orientation.
- Continue after per-image failures and report them when the batch finishes.
- Use CPU on all supported systems, or NVIDIA CUDA where supported by the distribution.

## Install

Download release assets from the [GitHub Releases](https://github.com/tobias-klein/photo_noise_cleaner/releases) page.

| Platform | Installation | Acceleration |
| --- | --- | --- |
| Windows 10/11 (64-bit) | Run `PhotoNoiseCleaner-VERSION-Setup.exe` | CPU only |
| Linux x86_64 | Install the CPU or CUDA Flatpak bundle | CPU, or NVIDIA CUDA with the optional extension |

Windows and Flatpak release builds include the application, denoising model, and ExifTool. They do not require a separate Python installation.

### Windows

1. Download the Windows installer ending in `-Setup.exe`.
2. Run the installer.
3. Start **Photo Noise Cleaner** from the Start menu or desktop shortcut.

The Windows build currently includes CPU-only PyTorch and targets 64-bit Windows 10 and 11.

### Linux Flatpak

The Flatpak build provides the easiest Linux installation:

```bash
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo

# Download both assets from the same GitHub Release, then install:
flatpak install --user --bundle PhotoNoiseCleaner-VERSION-CPU-x86_64.flatpak
flatpak run io.github.tobias-klein.PhotoNoiseCleaner
```

For NVIDIA acceleration, download and install the matching CUDA bundle from the same release:

```bash
flatpak install --user --or-update --bundle PhotoNoiseCleaner-VERSION-CUDA-x86_64.flatpak
flatpak run io.github.tobias-klein.PhotoNoiseCleaner
```

CUDA acceleration requires a compatible NVIDIA GPU and driver, plus the matching Flatpak NVIDIA driver extension. AMD and Intel GPU acceleration are not included. The application status shows the device actually used.

A published release may offer to download and install the matching CUDA extension after startup. Automatic CUDA offers can be disabled without affecting the CPU build. Large bundles are not downloaded automatically; use **NVIDIA extension...** in the application to retry or change the installation when needed.

#### Split release bundles

Release bundles larger than the GitHub asset limit are uploaded as numbered `.flatpak.part000`, `.part001`, and later parts. Download every part for the bundle, plus `SHA256SUMS`, and reassemble it in order:

```bash
cat PhotoNoiseCleaner-VERSION-CPU-x86_64.flatpak.part??? > PhotoNoiseCleaner-VERSION-CPU-x86_64.flatpak
cat PhotoNoiseCleaner-VERSION-CUDA-x86_64.flatpak.part??? > PhotoNoiseCleaner-VERSION-CUDA-x86_64.flatpak
```

Verify the reconstructed files against `SHA256SUMS` before installing:

```bash
sha256sum --check SHA256SUMS
```

#### Updates and removal

Flatpak bundles do not provide automatic repository updates. Download matching CPU/CUDA bundles from a newer release and install them with `--or-update`.

```bash
flatpak uninstall --user io.github.tobias_klein.PhotoNoiseCleaner.Cuda//1
flatpak uninstall --user io.github.tobias_klein.PhotoNoiseCleaner
```

## Run from source

A source checkout requires Python, ExifTool, and the dependencies in `requirements.txt`.

### Linux

Install Python 3.12, Python virtual environment support, and ExifTool using your distribution's package manager. Ensure `python3` and `exiftool` are available on `PATH`, then:

```bash
git clone --recurse-submodules https://github.com/tobias-klein/photo_noise_cleaner.git
cd photo_noise_cleaner

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

git -C nind-denoise apply ../patches/denoise-image-gui-api.patch
python src/denoise_gui.py
```

If the repository was already cloned without submodules:

```bash
git submodule update --init --recursive
```

For NVIDIA GPU inference, install a CUDA-enabled PyTorch build compatible with the GPU and driver, following the [PyTorch installation instructions](https://pytorch.org/get-started/locally/). CPU inference remains available.

### Windows

Use Python 3.12 and PowerShell:

```powershell
git clone --recurse-submodules https://github.com/tobias-klein/photo_noise_cleaner.git
cd photo_noise_cleaner

py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-windows.txt

git -C nind-denoise apply --no-index ../patches/denoise-image-gui-api.patch
python src/denoise_gui.py
```

Install ExifTool and make `exiftool.exe` available on `PATH`. The Windows source and release setup currently use CPU-only PyTorch.

The patch appears as a local modification in the `nind-denoise` submodule. Keep the patch file in this repository and do not commit it to the upstream submodule. If the submodule revision changes, verify that the patch still applies.

## Usage

The default output postfix is `_`, so `photo.jpg` becomes `photo_.jpg`. Existing outputs require confirmation before replacement.

**Overwrite original images** replaces files in place and does not keep a backup. If an image cannot be processed or its metadata cannot be copied, no partial output is published for that image.

Published Windows and Flatpak releases show their release tag in the application. Source and local development builds show `development build`.

## Build and package

### Build the Windows installer

Windows release builds use Python 3.12, PyInstaller, and Inno Setup. The release workflow in `.github/workflows/release.yml`:

1. Restores the pinned submodule source and model.
2. Applies the GUI integration patch.
3. Installs `requirements-windows.txt` and PyInstaller.
4. Bundles ExifTool and CPU-only PyTorch.
5. Generates the application icon from the shared SVG artwork.
6. Smoke-tests the executable and builds `PhotoNoiseCleaner-VERSION-Setup.exe`.

### Build Flatpak bundles

Install `flatpak`, `flatpak-builder`, Git, and the D-Bus command-line tools (`dbus-run-session` and `dbus-update-activation-environment`). Then run:

```bash
sh packaging/flatpak/build.sh /path/to/empty-build-directory
```

The build downloads the pinned runtime and sources, applies the integration patch to a build copy, and creates CPU and optional CUDA Flatpak bundles. It requires at least 60 GiB of free disk space for the CUDA dependencies, build cache, and bundles. It also runs offscreen inference smoke tests and verifies that a running GUI can start a fresh worker after a CUDA extension is installed.

Flatpak sandboxing must work, including user/network namespaces, loopback setup, and `/proc` mounts. Do not disable sandboxing or grant broad privileges solely to bypass sandbox checks. A `loopback: Failed RTM_NEWADDR: Operation not permitted` error indicates that the runner or host security policy prevented the Flatpak sandbox from configuring loopback.

Set `PHOTO_NOISE_REQUIRE_CUDA=1` to require actual GPU inference when building on a suitably configured NVIDIA machine.

For a Docker-based GitHub Actions self-hosted runner, follow [docker_build_env/howto_create_docker_build_env.md](docker_build_env/howto_create_docker_build_env.md). The Dockerfile defines the runner image and `entrypoint.sh` handles runner registration and startup.

## Tests

The test suite uses Qt's offscreen platform. ExifTool must be installed for tests that verify metadata copying:

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests
```

## Security notes

The Flatpak has network access and can talk to the host Flatpak service to install optional bundles and start a fresh worker. This host-command permission provides broader host access than a standard app sandbox and weakens Flatpak isolation. Keep the application and its optional extensions up to date.

Release checksums are published with the bundles, so they detect transfer corruption but are not an independent publisher signature.

The bundled legacy denoising model uses unrestricted PyTorch checkpoint loading. Only use model files from a source you trust.

## Repository layout

```text
nind-denoise/                         Upstream denoiser and bundled model
patches/denoise-image-gui-api.patch   GUI inference API patch
src/
  denoise_gui.py                      Desktop interface and batch orchestration
  denoise_worker.py                   Persistent inference worker
  windows_launcher.py                 Windows PyInstaller entry point
packaging/
  flatpak/                            Flatpak manifests and build scripts
  installer/windows/                  Windows PyInstaller and installer files
tests/                                GUI, platform, and packaging tests
requirements.txt                      Linux/source dependencies
requirements-windows.txt              Windows CPU dependency set
```

The integration patch keeps the upstream denoising code importable and lets the worker reuse a loaded model. It is tracked outside the upstream submodule.

## License

This project is distributed under the GNU General Public License, version 3. See [LICENSE](LICENSE). The upstream submodule is covered separately by its own license.
