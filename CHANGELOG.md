# Photo Noise Cleaner - Changelog
All notable changes to Photo Noise Cleaner are documented in this file.

## [0.0.4 - 2026-12-25]

### Features

* Add a Windows installer with the application runtime, denoising model, and ExifTool. The Windows build uses CPU-only PyTorch.
* Build and publish the Windows installer through the release workflow.

### Enhancements

* Consolidate Flatpak and Windows installer files under the packaging directory.
* Clarify the introduction and source installation documentation.

## [0.0.3 - 2026-12-21]

### Features

* Add optional NVIDIA/CUDA acceleration for compatible GPUs through an installable Flatpak extension.
* Publish separate CPU and CUDA Flatpak bundles for x86_64 Linux.
* Show the application icon and software version in the desktop interface.

### Enhancements

* Save denoised JPEG output at quality 94.
* Improve documentation with before-and-after photo examples and Docker build environment instructions.

### Fixes

* Improve Flatpak builds on headless runners.
* Improve Flatpak sandbox preflight checks.
* Improve automated release asset generation and upload handling.
