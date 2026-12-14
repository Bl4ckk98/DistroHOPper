"""The portable executable and the programs it starts.

PyInstaller starts the program with LD_LIBRARY_PATH pointing at the libraries
inside the executable, and its PySide6 hook points QT_PLUGIN_PATH at the
bundled Qt plugins. Programs started by DistroHOPper (findmnt, lsblk, rsync,
ssh, gpg, plasmashell...) would inherit both and load libraries of another
distribution: findmnt fails with "version MOUNT_2_41 not found", and Qt
programs can crash. These helpers give the system's own environment back to
every program we start. The program itself is not affected: the dynamic
loader reads LD_LIBRARY_PATH once, at start, and Qt keeps the plugin folders
it has found.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

TOOLS = (
    ("findmnt", "--version"),
    ("lsblk", "--version"),
    ("rsync", "--version"),
    ("ssh", "-V"),
    ("gpg", "--version"),
    ("openssl", "version"),
    ("systemctl", "--version"),
    ("flatpak", "--version"),
    ("restic", "version"),
)


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def executable() -> str:
    """The persistent executable, outside an AppImage's temporary mount if packaged."""
    binary = os.path.realpath(sys.executable)
    appimage = os.environ.get("APPIMAGE", "") if is_frozen() else ""
    appdir = os.path.realpath(os.environ.get("APPDIR", ""))
    if appimage and os.environ.get("APPDIR") and os.path.commonpath((binary, appdir)) == appdir:
        if os.path.isfile(appimage):
            return os.path.realpath(appimage)
    return binary


def _bundle() -> str:
    return str(getattr(sys, "_MEIPASS", "") or "")


def restore_environment(environ: dict[str, str] | None = None) -> None:
    """Make programs started from now on use the system's libraries, not the bundled ones."""
    env = os.environ if environ is None else environ
    if environ is None and not is_frozen():
        return
    bundle = _bundle()
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is not None:
        env["LD_LIBRARY_PATH"] = original
    elif bundle and env.get("LD_LIBRARY_PATH", "").startswith(bundle):
        env.pop("LD_LIBRARY_PATH", None)
    for key in [k for k in env if k.startswith("_PYI_")]:
        env.pop(key, None)
    # Another copy of the executable started by this one (askpass, helper) is an independent instance.
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"


def drop_qt_paths(environ: dict[str, str] | None = None) -> None:
    """After QApplication exists: keep the bundled Qt plugins for us, not for the programs we start."""
    env = os.environ if environ is None else environ
    bundle = _bundle()
    if environ is None:
        if not is_frozen():
            return
        from PySide6.QtCore import QCoreApplication

        QCoreApplication.setLibraryPaths(QCoreApplication.libraryPaths())
    for var in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
        if bundle and bundle in env.get(var, ""):
            env.pop(var, None)


def check_tools() -> int:
    """Start the usual system tools and report any that fail to load (used by the bundle check)."""
    failed = 0
    for tool, arg in TOOLS:
        path = shutil.which(tool)
        if not path:
            print(f"{tool}: not installed")
            continue
        res = subprocess.run([path, arg], capture_output=True, text=True, errors="replace", timeout=30)
        text = (res.stderr + res.stdout).strip()
        if ("version `" in text and "not found" in text) or "error while loading shared libraries" in text:
            failed += 1
            print(f"{tool}: FAILED {text.splitlines()[0]}")
        else:
            print(f"{tool}: ok")
    leaked = os.environ.get("LD_LIBRARY_PATH", "")
    if _bundle() and _bundle() in leaked:
        failed += 1
        print("LD_LIBRARY_PATH still points into the executable")
    return 1 if failed else 0
