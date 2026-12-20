#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
    echo "Usage: sh flatpak/build.sh OUTPUT_DIRECTORY" >&2
    exit 2
fi

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
mkdir -p "$1"
work=$(CDPATH= cd -- "$1" && pwd)
app=io.github.tobias_klein.PhotoNoiseCleaner
sdk=org.freedesktop.Sdk//25.08
platform=org.freedesktop.Platform//25.08
manifest="$root/flatpak/$app.json"

if [ -e "$work/app-build" ] || [ -e "$work/cuda-build" ]; then
    echo "Output directory already contains a build; choose an empty directory: $work" >&2
    exit 1
fi
if ! command -v bwrap >/dev/null 2>&1; then
    echo "Flatpak builds require bubblewrap (bwrap), but it was not found on PATH." >&2
    exit 1
fi
if ! bwrap --unshare-all --ro-bind /usr /usr --dev /dev --proc /proc /usr/bin/true; then
    echo "Flatpak builds require bubblewrap to create a sandbox and mount /proc." >&2
    echo "Enable unprivileged user namespaces and mount operations on the runner host," >&2
    echo "or select a runner that supports Flatpak Builder sandboxing." >&2
    exit 1
fi
commit=$(git -C "$root" rev-parse HEAD:nind-denoise)
if ! grep -Fq "/$commit\"" "$manifest"; then
    echo "Flatpak upstream archive does not match the recorded nind-denoise submodule revision: $commit" >&2
    exit 1
fi

export FLATPAK_USER_DIR="$work/flatpak-user"
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user --noninteractive flathub "$sdk" "$platform"

flatpak-builder --user --disable-rofiles-fuse --jobs="${FLATPAK_BUILD_JOBS:-4}" \
    --state-dir="$work/builder-state" --repo="$work/repo" \
    "$work/app-build" "$manifest"
flatpak build-bundle --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    "$work/repo" "$work/$app.flatpak" "$app" stable
flatpak install --user --noninteractive --no-deps --no-related --bundle "$work/$app.flatpak"

mkdir -p "$work/smoke"
flatpak run --env=QT_QPA_PLATFORM=offscreen \
    --env=PYTHONPATH=/app/lib/python3.13/site-packages \
    --filesystem="$work/smoke" --command=python3 "$app" \
    /app/share/photo-noise-cleaner/smoke-test.py "$work/smoke" --require-cpu

flatpak-builder --user --disable-rofiles-fuse --jobs="${FLATPAK_BUILD_JOBS:-4}" \
    --state-dir="$work/builder-state" --repo="$work/repo" \
    "$work/cuda-build" "$root/flatpak/$app.Cuda.json"
flatpak build-bundle --runtime --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    "$work/repo" "$work/$app.Cuda.flatpak" "$app.Cuda" 1
flatpak install --user --noninteractive --no-deps --no-related --bundle "$work/$app.Cuda.flatpak"

flatpak run --command=sh "$app" -c 'test -f /app/cuda/abi-1 && test -d /app/cuda/python'
flatpak run --env=PYTHONPATH=/app/cuda/python:/app/lib/python3.13/site-packages \
    --command=python3 "$app" -c 'import torch, torchvision; assert torch.version.cuda == "12.8"; print(torch.__version__, torchvision.__version__)'
flatpak run --env=QT_QPA_PLATFORM=offscreen --env=CUDA_VISIBLE_DEVICES= \
    --env=PYTHONPATH=/app/lib/python3.13/site-packages \
    --filesystem="$work/smoke" --command=python3 "$app" \
    /app/share/photo-noise-cleaner/smoke-test.py "$work/smoke" --require-cpu
if [ "${PHOTO_NOISE_REQUIRE_CUDA:-0}" = 1 ]; then
    flatpak run --env=QT_QPA_PLATFORM=offscreen \
        --env=PYTHONPATH=/app/lib/python3.13/site-packages \
        --filesystem="$work/smoke" --command=python3 "$app" \
        /app/share/photo-noise-cleaner/smoke-test.py "$work/smoke" --require-cuda
else
    flatpak run --env=QT_QPA_PLATFORM=offscreen \
        --env=PYTHONPATH=/app/lib/python3.13/site-packages \
        --filesystem="$work/smoke" --command=python3 "$app" \
        /app/share/photo-noise-cleaner/smoke-test.py "$work/smoke"
fi
echo "Validated bundles: $work/$app.flatpak and $work/$app.Cuda.flatpak"
