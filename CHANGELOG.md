# Photo Noise Cleaner - Changelog
All notable changes to Photo Noise Cleaner are documented in this file.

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
