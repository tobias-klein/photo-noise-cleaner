#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
    echo "Usage: sh packaging/flatpak/build.sh OUTPUT_DIRECTORY" >&2
    exit 2
fi

root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
mkdir -p "$1"
work=$(CDPATH= cd -- "$1" && pwd)
app=io.github.tobias_klein.PhotoNoiseCleaner
sdk=org.freedesktop.Sdk//25.08
platform=org.freedesktop.Platform//25.08
manifest="$root/packaging/flatpak/$app.json"
release_tag=${PHOTO_NOISE_RELEASE_TAG:-}
if [ -n "$release_tag" ]; then
    case "$release_tag" in
        [!A-Za-z0-9]*|*[!A-Za-z0-9._-]*) echo "Invalid release version: $release_tag" >&2; exit 2 ;;
    esac
fi

if [ -e "$work/app-build" ] || [ -e "$work/cuda-build" ] || [ -e "$work/sandbox-check" ]; then
    echo "Output directory already contains a build; choose an empty directory: $work" >&2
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

flatpak build-init "$work/sandbox-check" "$app.SandboxCheck" \
    org.freedesktop.Sdk org.freedesktop.Platform 25.08
if ! flatpak build --unshare=network "$work/sandbox-check" /usr/bin/true; then
    echo "Flatpak builds require a working sandbox." >&2
    echo "Ensure the runner permits user and network namespaces, loopback configuration," >&2
    echo "and mounting /proc, or select a runner that supports Flatpak sandboxing." >&2
    exit 1
fi

flatpak-builder --user --disable-rofiles-fuse --jobs="${FLATPAK_BUILD_JOBS:-4}" \
    --state-dir="$work/builder-state" --repo="$work/repo" \
    "$work/app-build" "$manifest"
if [ -n "$release_tag" ]; then
    printf '%s\n' "$release_tag" > "$work/app-build/files/share/photo-noise-cleaner/release-tag"
    flatpak build-export "$work/repo" "$work/app-build" stable
fi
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
    "$work/cuda-build" "$root/packaging/flatpak/$app.Cuda.json"
flatpak build-bundle --runtime --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    "$work/repo" "$work/$app.Cuda.flatpak" "$app.Cuda" 1
dbus-run-session -- sh "$root/packaging/flatpak/transition-smoke.sh" "$work" "$app"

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
