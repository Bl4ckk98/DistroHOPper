"""Adding DistroHOPper to the applications menu of the user (no administrator rights needed).

Useful above all with the portable executable on image-based systems: the
menu entry and the icon go in ~/.local/share, and start this very copy of
the program.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path

from distrohopper import APP_ID
from distrohopper.core import frozen
from distrohopper.core.files import write_atomic

_ENTRY = """[Desktop Entry]
Type=Application
Name=DistroHOPper
GenericName=System migration
GenericName[it]=Migrazione del sistema
Comment=Change Linux distribution without starting from scratch: back up, move and restore apps, settings and files
Comment[it]=Cambia distribuzione Linux senza ricominciare da zero: salva, sposta e ripristina app, impostazioni e file
Exec={exec} gui
Icon={icon}
Terminal=false
Categories=System;Utility;Archiving;
Keywords=backup;restore;migration;distro;hop;restic;migrazione;ripristino;copia;
StartupNotify=true
StartupWMClass={app_id}
"""


def _data_home() -> Path:
    value = os.environ.get("XDG_DATA_HOME", "")
    return Path(value) if value.startswith("/") else Path.home() / ".local/share"


def entry_path() -> Path:
    return _data_home() / "applications" / f"{APP_ID}.desktop"


def icon_path() -> Path:
    return _data_home() / "icons/hicolor/scalable/apps" / f"{APP_ID}.svg"


def _quote(arg: str) -> str:
    """Quote one argument for the Exec key of a desktop entry."""
    if all(c.isalnum() or c in "/._-+" for c in arg):
        return arg
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$")
    return f'"{escaped}"'


def exec_command() -> str:
    """How the menu starts this copy of the program."""
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return _quote(frozen.executable())
    src = str(Path(__file__).resolve().parents[2])
    return " ".join(["env", _quote(f"PYTHONPATH={src}"), _quote(sys.executable), "-m", "distrohopper"])


def installed() -> bool:
    return entry_path().is_file()


def install() -> Path:
    icon = icon_path()
    write_atomic(icon, (resources.files("distrohopper.data") / "distrohopper.svg").read_bytes(), mode=0o644)
    entry = entry_path()
    write_atomic(entry, _ENTRY.format(exec=exec_command(), icon=APP_ID, app_id=APP_ID), mode=0o644)
    _refresh()
    return entry


def uninstall() -> None:
    entry_path().unlink(missing_ok=True)
    icon_path().unlink(missing_ok=True)
    _refresh()


def _refresh() -> None:
    for cmd in (
        ["update-desktop-database", str(entry_path().parent)],
        ["gtk-update-icon-cache", "-q", "-t", str(_data_home() / "icons/hicolor")],
    ):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, capture_output=True)
