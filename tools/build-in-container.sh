#!/bin/sh
# Runs inside the build container started by tools/build-portable.sh (AlmaLinux 9, glibc 2.34).
set -eu
dnf -y -q --setopt=install_weak_deps=False --setopt=strict=0 --setopt=keepcache=1 install \
    python3.12 python3.12-pip binutils findutils util-linux shadow-utils fontconfig freetype dbus-libs glib2 \
    libX11 libX11-xcb libxcb \
    libxkbcommon libxkbcommon-x11 xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil \
    xcb-util-cursor libwayland-client libwayland-cursor openssl gnupg2 \
    mesa-libGL mesa-libEGL >/dev/null  # OpenGL comes from the target system: here only for the startup check
python3.12 -m venv /tmp/venv
/tmp/venv/bin/python -m pip install -q --upgrade pip
/tmp/venv/bin/python -m pip install -q 'pyinstaller>=6.16' 'PySide6-Essentials>=6.6'
PYTHONPATH=/src/src /tmp/venv/bin/python -m PyInstaller --clean --noconfirm \
    --distpath /src/dist --workpath /src/build/pyinstaller /src/packaging/distrohopper.spec
# The program refuses to run as root: the check runs as an ordinary user.
id builder >/dev/null 2>&1 || useradd -m builder
runuser -u builder -- /tmp/venv/bin/python /src/tools/smoke_bundle.py /src/dist/distrohopper
chown -R "${HOST_UID:-0}:${HOST_GID:-0}" /src/dist /src/build 2>/dev/null || true
