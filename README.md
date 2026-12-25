# Photo Noise Cleaner

High ISO settings make it possible to photograph in low light, but they also
introduce visible grain and color noise. Commercial photo editors that remove
this noise can be expensive and are often not available for Linux.

Photo Noise Cleaner is a free, open-source desktop GUI for batch-denoising JPEG
photos on Linux and Windows. The denoising implementation and models come from
the upstream
[nind-denoise](https://github.com/trougnouf/nind-denoise) project, included as
the `nind-denoise/` Git submodule. This repository contains the GUI, its
worker, GUI-specific integration, and tests; it does not fork the upstream
denoising code.

## Screenshot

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

## What it does

- Accepts multiple JPEGs by drag-and-drop or file selection.
- Loads the model once per batch and processes images sequentially.
- Writes denoised JPEGs at quality 94 with a configurable filename postfix, or
  can replace the originals after confirmation.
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
```

The integration patch makes the upstream image-denoising command importable
and lets the worker reuse a loaded model. It is tracked here rather than
committed to the upstream submodule.

## Requirements

- **Windows:** Download and run the `PhotoNoiseCleaner-VERSION-Setup.exe`
  installer from the [GitHub Releases](https://github.com/tobias-klein/photo_noise_cleaner/releases).
  It includes the application runtime, dependencies, model, and ExifTool.
  Windows builds target 64-bit Windows 10 and 11. The installer currently uses
  CPU-only PyTorch; Windows CUDA acceleration is not included.
  Published Windows and Flatpak releases show their release tag in the
  application; source and local development builds show `development build`.
  The Windows release build generates its executable and installer icons from
  the same SVG artwork used by the application window.
- **Linux from source:** Install Python and pip dependencies from
  `requirements.txt`, plus ExifTool (`exiftool`) on `PATH`. The Python
  dependencies include those listed in the upstream [README](nind-denoise/README.md)
  and those needed by the GUI.

For GPU acceleration, see the [PyTorch installation instructions](https://pytorch.org/get-started/locally/)
for a CUDA-enabled build compatible with your system. CPU inference is also supported.

## Flatpak on Linux

The x86_64 Flatpak release contains the application, the model, ExifTool, and
all application-specific dependencies. It runs on the CPU without the optional
NVIDIA extension. Flatpak installs the shared Freedesktop runtime separately;
internet access may be required for that runtime and its graphics drivers.
The application does not download the model at runtime.

On a compatible NVIDIA system, a published Flatpak release can offer to
download and install its matching optional CUDA extension after startup. The
offer appears only if the extension is missing and the matching GitHub Release
contains the required download. Downloading and installing the large NVIDIA
extension may take a few minutes. Accepting it downloads several GiB, verifies
the release checksums, and installs the extension into the same Flatpak
installation. Allow additional disk space for the downloaded bundle and the
installed extension. System installations may require a graphical
administrator authentication agent. A progress window reports the download
and any errors.

An in-progress batch continues on its current device; the next batch can use
the installed extension without restarting the application. CUDA still
requires a compatible GPU and driver. Declining the offer disables automatic
offers until you select **NVIDIA extension...** in the application, which also
retries a failed or unavailable check. Offline checks are logged and do not
interrupt startup. Local source runs and ordinary local Flatpak builds do not
perform this release check.

The Flatpak requires network access to check GitHub and download the optional
extension. It also has permission to run host commands to install the bundle
and launch a new sandboxed inference worker. **This host-command permission
provides broad access to the host and weakens Flatpak sandbox isolation.**
The checksums are downloaded from the same GitHub Release as the bundles, so
they detect transfer corruption but are not an independent publisher signature.

To install manually, download the CPU bundle, `SHA256SUMS`, and, if desired, the CUDA extension
bundle from the same [GitHub Release](https://github.com/tobias-klein/photo_noise_cleaner/releases).
Large bundles are provided as numbered `.flatpak.part000`, `.part001`, ...
assets instead of a single file. Download every part for a bundle and, in the
download directory, reassemble it in order:

```bash
cat PhotoNoiseCleaner-VERSION-CUDA-x86_64.flatpak.part??? > PhotoNoiseCleaner-VERSION-CUDA-x86_64.flatpak
```

Replace `VERSION` and `CUDA` as appropriate; repeat for the CPU bundle if it
was split. Verify each downloaded part and each complete or reconstructed
bundle against its corresponding line in `SHA256SUMS`. For example:

```bash
grep -F '  PhotoNoiseCleaner-VERSION-CPU-x86_64.flatpak' SHA256SUMS | sha256sum --check
```

The first install requires Flatpak and a Flathub remote:

```bash
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user --bundle PhotoNoiseCleaner-VERSION-CPU-x86_64.flatpak
# Optional: install the extension from the same release into the same installation.
flatpak install --user --bundle PhotoNoiseCleaner-VERSION-CUDA-x86_64.flatpak
flatpak run io.github.tobias_klein.PhotoNoiseCleaner
```

The CUDA extension requires a compatible NVIDIA GPU, host driver, and matching
Flatpak NVIDIA driver extension. Flatpak normally installs the matching driver
from Flathub; `flatpak --gl-drivers` lists the active driver names. Without the
optional extension or a usable NVIDIA driver/GPU, the CPU build is used.
The status in the application identifies the device actually used. AMD and
Intel GPU acceleration are not included.

The app can read and write files in your home directory so the existing file
picker, drag-and-drop, adjacent output, and overwrite mode work. It also
requires GPU device access for optional NVIDIA acceleration. Flatpak bundles
do not provide automatic repository updates: download and install matching
CPU and CUDA bundles from a newer release to update, using `--or-update` with
`flatpak install` if already installed. Remove them with:

```bash
flatpak uninstall --user io.github.tobias_klein.PhotoNoiseCleaner.Cuda//1
flatpak uninstall --user io.github.tobias_klein.PhotoNoiseCleaner
```

### Build Flatpak bundles

Install `flatpak`, `flatpak-builder`, Git, the D-Bus command-line tools
(`dbus-run-session` and `dbus-update-activation-environment`), and the Flatpak
Builder host dependencies, then run:

```bash
sh packaging/flatpak/build.sh /path/to/empty-build-directory
```

The build downloads the pinned runtime and sources and needs at least 60 GiB
of free disk space for the CUDA dependencies, build cache, and bundles. It
uses a separate Flatpak user installation inside the build directory and does not change the
developer's installed application or modify the `nind-denoise` checkout. It
checks the pinned upstream archive against the Git submodule revision, applies
the integration patch to the build copy, builds both bundles, and runs
offscreen inference smoke tests before and after installing the CUDA
extension. It also checks that a running GUI process can start a fresh worker
with the extension installed after startup. The build disables Flatpak
Builder's rofiles-fuse cache optimization so `/dev/fuse` is not required;
this may use more disk space and time. Flatpak
sandboxing must still work in the runner: bubblewrap must be able to create
user and network namespaces, configure loopback, and mount `/proc`. After
installing the runtimes, the build checks this using a Flatpak build sandbox
before downloading application sources. A `loopback: Failed
RTM_NEWADDR: Operation not permitted` error indicates that the runner's
container or host security policy prevented loopback setup in the network
namespace. Configure the runner to permit Flatpak sandboxing, or set
`FLATPAK_RELEASE_RUNNER` to a compatible runner. Do not disable sandboxing or
grant broad privileges solely to bypass this check. On Ubuntu hosts with
restricted unprivileged user namespaces, check the host's AppArmor policy for
Flatpak; a privileged container can still be subject to that policy. Set
`PHOTO_NOISE_REQUIRE_CUDA=1` to require actual GPU inference
when building on a suitably configured NVIDIA machine. A published GitHub
Release triggers the same build and uploads checksums plus split assets when
necessary. The release workflow runs the build with a private D-Bus for both
session and system bus connections so app installation works in headless
containers without a system bus. This CI-only bus does not enforce the host's
parental controls; normal local builds use the host's buses and policies. The
release workflow checks for 60 GiB of free space before
building; configure the `FLATPAK_RELEASE_RUNNER` repository variable to the
label of a Linux x86_64 GitHub Actions runner with sufficient disk space if
the default hosted runner is too small. That runner must support Flatpak
sandboxing and passwordless `sudo` for installing Flatpak, D-Bus, and the
GitHub CLI from its configured APT repositories. A rerun
does not replace existing release assets; remove any assets from an incomplete
run before retrying.

## Docker build environment

For a Docker-based GitHub Actions self-hosted runner, use the
[docker build environment instructions](docker_build_env/howto_create_docker_build_env.md).
The [Dockerfile](docker_build_env/Dockerfile) defines the runner image and
[entrypoint.sh](docker_build_env/entrypoint.sh) handles runner registration and
startup.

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
