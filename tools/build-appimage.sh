#!/bin/sh
# Package the portable executable as an x86_64 AppImage, with a SHA256 checksum.
# Usage: tools/build-appimage.sh [--native|--skip-build]
set -eu
cd "$(dirname "$0")/.."
root=$(pwd)

if [ "$#" -gt 1 ]; then
    echo "Usage: $0 [--native|--skip-build]" >&2
    exit 2
fi
case "${1:-}" in
    ''|--native|--skip-build) ;;
    *) echo "Usage: $0 [--native|--skip-build]" >&2; exit 2 ;;
esac
if [ "$(uname -m)" != x86_64 ]; then
    echo "This AppImage build currently supports x86_64 only." >&2
    exit 1
fi
if [ "${1:-}" != --skip-build ]; then
    tools/build-portable.sh "$@"
fi
if [ ! -x dist/distrohopper ]; then
    echo "Missing dist/distrohopper: run tools/build-portable.sh first." >&2
    exit 1
fi

cache="${XDG_CACHE_HOME:-$HOME/.cache}/distrohopper-build/appimage"
mkdir -p "$cache"
# Pin both the packager and runtime: appimagetool otherwise downloads a moving runtime.
fetch() {
    url=$1
    checksum=$2
    destination=$3
    if [ -f "$destination" ] && printf '%s  %s\n' "$checksum" "$destination" | sha256sum --check --status; then
        return
    fi
    curl --fail --location --retry 3 --output "$destination" "$url"
    printf '%s  %s\n' "$checksum" "$destination" | sha256sum --check
}
tool="$cache/appimagetool-1.9.1-x86_64.AppImage"
runtime="$cache/runtime-20251108-x86_64"
fetch https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage \
    ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0 "$tool"
fetch https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64 \
    2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d "$runtime"
chmod +x "$tool"

appdir="$root/build/DistroHOPper.AppDir"
mkdir -p "$appdir/usr/bin"
cp dist/distrohopper "$appdir/usr/bin/distrohopper"
cp packaging/distrohopper.desktop "$appdir/distrohopper.desktop"
cp src/distrohopper/data/distrohopper.svg "$appdir/distrohopper.svg"
ln -sfn usr/bin/distrohopper "$appdir/AppRun"
ln -sfn distrohopper.svg "$appdir/.DirIcon"
APPIMAGE_EXTRACT_AND_RUN=1 ARCH=x86_64 "$tool" \
    --runtime-file "$runtime" --mksquashfs-opt -processors --mksquashfs-opt 2 \
    "$appdir" "$root/dist/DistroHOPper-x86_64.AppImage"
(
    cd dist
    sha256sum DistroHOPper-x86_64.AppImage > SHA256SUMS
)
echo "Built: $root/dist/DistroHOPper-x86_64.AppImage (checksum: dist/SHA256SUMS)"
