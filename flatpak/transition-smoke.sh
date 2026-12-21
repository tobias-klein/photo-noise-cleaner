#!/bin/sh
set -eu

work=$1
app=$2
export PHOTO_NOISE_SMOKE_DIR="$work/smoke"
dbus-update-activation-environment FLATPAK_USER_DIR
if [ -e "$PHOTO_NOISE_SMOKE_DIR/transition-ready" ] || [ -e "$PHOTO_NOISE_SMOKE_DIR/transition-go" ]; then
    echo "Transition smoke test files already exist" >&2
    exit 1
fi

set -- "$PHOTO_NOISE_SMOKE_DIR" --transition
if [ "${PHOTO_NOISE_REQUIRE_CUDA:-0}" = 1 ]; then
    set -- "$@" --require-cuda
fi
flatpak run --user --env=QT_QPA_PLATFORM=offscreen \
    --env=PYTHONPATH=/app/lib/python3.13/site-packages \
    --filesystem="$PHOTO_NOISE_SMOKE_DIR" --command=python3 "$app" \
    /app/share/photo-noise-cleaner/smoke-test.py "$@" &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
count=0
while [ ! -e "$PHOTO_NOISE_SMOKE_DIR/transition-ready" ]; do
    if ! kill -0 "$pid" 2>/dev/null; then wait "$pid"; exit 1; fi
    count=$((count + 1))
    if [ "$count" -gt 1800 ]; then
        echo "Timed out waiting for transition smoke test" >&2
        exit 1
    fi
    sleep 0.1
done
flatpak install --user --noninteractive --no-deps --no-related --bundle "$work/$app.Cuda.flatpak"
: > "$PHOTO_NOISE_SMOKE_DIR/transition-go"
wait "$pid"
trap - EXIT
