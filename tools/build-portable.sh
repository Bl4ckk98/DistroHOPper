#!/bin/sh
# Build the portable executable dist/distrohopper (one file, Python and Qt included).
#
#   tools/build-portable.sh            in a container with podman (or docker): the result runs on
#                                      every distribution with glibc 2.34 or newer. Works on
#                                      image-based systems (Bazzite, Silverblue, Aurora, Kinoite).
#   tools/build-portable.sh --native   with the Python of this system, in .venv-build-<version>:
#                                      quicker, but the result needs a glibc as new as this one.
#
# Optional: DISTROHOPPER_RESTIC=/path/to/restic puts restic inside the executable.
set -eu
cd "$(dirname "$0")/.."
root=$(pwd)
restic=${DISTROHOPPER_RESTIC:-}

if [ "${1:-}" = "--native" ]; then
    py=${DISTROHOPPER_PYTHON:-python3}
    version=$("$py" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
    venv=".venv-build-$version"
    # One environment per Python version: an environment made by another Python
    # (for example inside a Flatpak editor) cannot see its own packages here.
    if [ ! -x "$venv/bin/python" ]; then
        "$py" -m venv "$venv"
    fi
    "$venv/bin/python" -m pip install -q --upgrade pip
    "$venv/bin/python" -m pip install -q '.[bundle]'
    PYTHONPATH="$root/src" DISTROHOPPER_RESTIC="$restic" "$venv/bin/python" -m PyInstaller --clean --noconfirm \
        --distpath dist --workpath build/pyinstaller packaging/distrohopper.spec
    "$venv/bin/python" tools/smoke_bundle.py dist/distrohopper
    echo "Built: $root/dist/distrohopper"
    exit 0
fi

engine=$(command -v podman || command -v docker || true)
if [ -z "$engine" ]; then
    echo "podman or docker is needed for the portable build; or run: tools/build-portable.sh --native" >&2
    exit 1
fi
image=${DISTROHOPPER_BUILD_IMAGE:-quay.io/almalinuxorg/almalinux:9}
cache="${XDG_CACHE_HOME:-$HOME/.cache}/distrohopper-build"
mkdir -p "$cache/pip" "$cache/dnf"
owner_uid=$(id -u)
owner_gid=$(id -g)
if [ "$(basename "$engine")" = podman ] && [ "$("$engine" info --format '{{.Host.Security.Rootless}}')" = true ]; then
    # In podman's default rootless namespace, container root maps to the host user.
    owner_uid=0
    owner_gid=0
fi
set -- --rm --security-opt label=disable -v "$root:/src" -w /src -v "$cache/pip:/root/.cache/pip" \
    -v "$cache/dnf:/var/cache/dnf" -e "HOST_UID=$owner_uid" -e "HOST_GID=$owner_gid"
if [ -n "$restic" ]; then
    set -- "$@" -v "$(realpath "$restic"):/opt/restic:ro" -e DISTROHOPPER_RESTIC=/opt/restic
fi
echo "Building in $image with $(basename "$engine"): the first time it downloads about 400 MB."
"$engine" run "$@" "$image" sh /src/tools/build-in-container.sh
echo "Built: $root/dist/distrohopper"
