"""Helpers shared by the modules."""

from __future__ import annotations

import fnmatch
import os
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from distrohopper.core.files import dir_size
from distrohopper.engine.context import RunContext

CACHE_DIR_NAMES = frozenset(
    {
        "Cache",
        "cache",
        "Caches",
        "CacheStorage",
        "Code Cache",
        "GPUCache",
        "GrShaderCache",
        "ShaderCache",
        "CachedData",
        "__pycache__",
        "Crash Reports",
        "Crashpad",
        ".cache",
    }
)

LARGE_ITEM = 256 * 1000 * 1000


def sizes(paths: Iterable[Path], exclude_names: frozenset[str] = CACHE_DIR_NAMES) -> dict[Path, int]:
    """Sizes of many trees at once: the walks run in parallel (they wait on the disk, not the CPU)."""
    items = list(paths)
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(items)))) as pool:
        return dict(zip(items, pool.map(lambda p: dir_size(p, exclude_names), items)))


def progress(ctx: RunContext) -> Callable[[float | None, int, int, float], None]:
    def report(fraction: float | None, done: int, total: int, rate: float) -> None:
        ctx.events.progress(fraction, done, total, rate)

    return report


def matches_any(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def exists(path: Path) -> bool:
    return os.path.lexists(path)


STEAM_BASES = (".local/share/Steam", ".steam/debian-installation")


def steam_dirs(home: Path) -> list[str]:
    """Native Steam installations in the home (not the links that point to them)."""
    out = []
    for d in STEAM_BASES:
        p = home / d
        if p.is_dir() and not p.is_symlink():
            out.append(d)
    return out
