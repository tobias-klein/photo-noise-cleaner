#!/bin/sh
set -eu

if [ "$#" -ne 3 ]; then
    echo "Usage: sh packaging/flatpak/prepare-release.sh VERSION BUILD_DIRECTORY ASSET_DIRECTORY" >&2
    exit 2
fi
version=$1
case "$version" in
    ""|[!A-Za-z0-9]*|*[!A-Za-z0-9._-]*) echo "Invalid release version: $version" >&2; exit 2 ;;
esac
build=$(CDPATH= cd -- "$2" && pwd)
mkdir -p "$3"
assets=$(CDPATH= cd -- "$3" && pwd)
if [ -n "$(ls -A "$assets")" ]; then
    echo "Asset directory must be empty: $assets" >&2
    exit 1
fi
part_bytes=${FLATPAK_PART_BYTES:-1900000000}
case "$part_bytes" in
    ""|*[!0-9]*|0) echo "FLATPAK_PART_BYTES must be a positive integer" >&2; exit 2 ;;
esac
if [ "$part_bytes" -gt 1900000000 ]; then
    echo "FLATPAK_PART_BYTES must not exceed 1900000000" >&2
    exit 2
fi

app=io.github.tobias_klein.PhotoNoiseCleaner
checksums="$assets/SHA256SUMS"
for input in "$build/$app.flatpak" "$build/$app.Cuda.flatpak"; do
    if [ ! -s "$input" ]; then
        echo "Missing or empty Flatpak bundle: $input" >&2
        exit 1
    fi
done
for kind in CPU CUDA; do
    if [ "$kind" = CPU ]; then
        input="$build/$app.flatpak"
    else
        input="$build/$app.Cuda.flatpak"
    fi
    name="PhotoNoiseCleaner-$version-$kind-x86_64.flatpak"
    size=$(wc -c < "$input")
    if [ "$size" -gt "$part_bytes" ]; then
        split -b "$part_bytes" -d -a 3 "$input" "$assets/$name.part"
        for part in "$assets/$name".part???; do
            (cd "$assets" && sha256sum "$(basename "$part")") >> "$checksums"
        done
        hash=$(sha256sum "$input")
        printf '%s  %s\n' "${hash%% *}" "$name" >> "$checksums"
    else
        cp "$input" "$assets/$name"
        (cd "$assets" && sha256sum "$name") >> "$checksums"
    fi
done
echo "Prepared release assets in $assets"
