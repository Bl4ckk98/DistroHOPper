"""AppImages: programs kept as single files in the home, outside any package manager.

They come back with the folder that holds them, like any other file; their
settings live in ~/.config and their menu entries in ~/.local/share/applications,
which come back with the settings. What the new system may lack is the FUSE 2
library that most AppImages need to start.
"""

from __future__ import annotations

import glob
import os
import stat
from dataclasses import dataclass
from pathlib import Path

# Bytes 8-10 of an AppImage: "AI" and the type (1 or 2).
_MAGIC_OFFSET = 8
_MAGIC = (b"AI\x01", b"AI\x02")
_SKIP = {
    ".cache",
    ".var",
    ".local/share/Steam",
    ".steam",
    ".wine",
    "node_modules",
    ".git",
    "snap",
    ".npm",
    ".cargo",
    ".rustup",
    ".m2",
    ".gradle",
    ".local/share/containers",
    ".local/share/flatpak",
    ".Trash",
}
_MIN_SIZE = 512 * 1024

FUSE2 = "libfuse.so.2"


@dataclass
class AppImage:
    path: str  # relative to the home
    name: str
    size: int


def is_appimage(path: Path) -> bool:
    try:
        st = path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size < _MIN_SIZE:
            return False
        with open(path, "rb") as fh:
            head = fh.read(_MAGIC_OFFSET + 3)
    except OSError:
        return False
    if not head.startswith(b"\x7fELF"):
        return False
    return head[_MAGIC_OFFSET : _MAGIC_OFFSET + 3] in _MAGIC or path.name.lower().endswith(".appimage")


def find(home: Path, max_depth: int = 4) -> list[AppImage]:
    """AppImages in the home, wherever the user keeps them (Applications, AppImages, Downloads, ~/.local/bin...)."""
    found: list[AppImage] = []
    home = Path(home)
    for dirpath, dirnames, filenames in os.walk(home):
        rel_dir = os.path.relpath(dirpath, home)
        depth = 0 if rel_dir == "." else rel_dir.count("/") + 1
        keep = []
        for d in dirnames:
            rel = d if rel_dir == "." else f"{rel_dir}/{d}"
            hidden_ok = rel in (".local", ".local/bin", ".local/opt") or rel.startswith(".local/bin/")
            if rel in _SKIP or d in _SKIP or (d.startswith(".") and not hidden_ok and rel_dir == "."):
                continue
            if rel_dir == ".local" and d not in ("bin", "opt"):
                continue
            if depth < max_depth and not os.path.islink(os.path.join(dirpath, d)):
                keep.append(d)
        dirnames[:] = keep
        for name in filenames:
            p = Path(dirpath) / name
            if is_appimage(p):
                rel = str(p.relative_to(home))
                found.append(AppImage(rel, name.removesuffix(".AppImage").removesuffix(".appimage"), p.stat().st_size))
    return sorted(found, key=lambda a: a.path)


def has_library(soname: str, roots: tuple[str, ...] = ("/usr/lib64", "/usr/lib", "/lib64", "/lib")) -> bool:
    return any(glob.glob(f"{root}/{soname}*") or glob.glob(f"{root}/*-linux-gnu/{soname}*") for root in roots)
