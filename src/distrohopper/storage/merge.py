"""Putting a saved tree back into the home, keeping what it replaces.

Used when rsync is not installed, and always for restic (restic restores into
a staging folder on the same file system as the home, then files are moved
into place: no second copy of the data).
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
from collections.abc import Callable
from pathlib import Path

from distrohopper.core.patterns import Matcher
from distrohopper.storage.base import TreeResult

Progress = Callable[[int, int], None]


def _same(a: os.stat_result, b: os.stat_result) -> bool:
    return (
        stat.S_ISREG(a.st_mode)
        and stat.S_ISREG(b.st_mode)
        and a.st_size == b.st_size
        and int(a.st_mtime) == int(b.st_mtime)
    )


def _copy_xattrs(src: str, dst: str) -> None:
    try:
        for name in os.listxattr(src, follow_symlinks=False):
            if name.startswith("user."):
                os.setxattr(dst, name, os.getxattr(src, name, follow_symlinks=False), follow_symlinks=False)
    except OSError:
        pass


def _move_aside(path: Path, rel: str, backup_dir: Path) -> None:
    dest = backup_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() or dest.is_symlink():
        if dest.is_dir() and not dest.is_symlink():
            shutil.rmtree(dest)
        else:
            dest.unlink()
    try:
        os.rename(path, dest)
    except OSError:
        if path.is_dir() and not path.is_symlink():
            shutil.copytree(path, dest, symlinks=True)
            shutil.rmtree(path)
        else:
            shutil.copy2(path, dest, follow_symlinks=False)
            path.unlink()


def merge_tree(
    src_root: Path,
    dst_root: Path,
    roots: list[str] | None,
    *,
    backup_dir: Path,
    excludes: Matcher | None = None,
    move: bool = False,
    dry_run: bool = False,
    on_progress: Progress | None = None,
) -> TreeResult:
    """Merge ``src_root/<root>`` into ``dst_root/<root>`` for each root (or the whole tree)."""
    result = TreeResult()
    starts = [r.strip("/") for r in roots] if roots else [""]
    dir_times: list[tuple[str, os.stat_result]] = []

    def handle(rel: str) -> None:
        src = src_root / rel if rel else src_root
        dst = dst_root / rel if rel else dst_root
        try:
            s = src.lstat()
        except FileNotFoundError:
            return
        if rel and excludes and excludes.excluded(rel, stat.S_ISDIR(s.st_mode)):
            return
        try:
            d = dst.lstat()
        except FileNotFoundError:
            d = None
        if stat.S_ISDIR(s.st_mode):
            if d is not None and stat.S_ISLNK(d.st_mode) and dst.is_dir():
                d = dst.stat()  # a link to a folder elsewhere (another disk): merge into it
            if d is not None and not stat.S_ISDIR(d.st_mode):
                result.replaced += 1
                if not dry_run:
                    _move_aside(dst, rel, backup_dir)
                d = None
            if d is None and not dry_run:
                dst.mkdir(parents=True, exist_ok=True)
                os.chmod(dst, stat.S_IMODE(s.st_mode) | stat.S_IRWXU)
            with os.scandir(src) as it:
                names = sorted(e.name for e in it)
            for name in names:
                handle(f"{rel}/{name}" if rel else name)
            dir_times.append((rel, s))
            return
        if d is not None:
            if _same(s, d):
                return
            result.replaced += 1
            if not dry_run:
                _move_aside(dst, rel, backup_dir)
        result.files += 1
        result.bytes += s.st_size if stat.S_ISREG(s.st_mode) else 0
        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                if move:
                    try:
                        os.rename(src, dst)
                    except OSError as exc:
                        if exc.errno != errno.EXDEV:
                            raise
                        shutil.copy2(src, dst, follow_symlinks=False)
                        _copy_xattrs(str(src), str(dst))
                elif stat.S_ISLNK(s.st_mode):
                    os.symlink(os.readlink(src), dst)
                else:
                    shutil.copy2(src, dst, follow_symlinks=False)
                    _copy_xattrs(str(src), str(dst))
            except OSError as exc:
                result.partial = True
                result.message = str(exc)
        if on_progress:
            on_progress(result.files, result.bytes)

    for start in starts:
        if not start or (src_root / start).exists() or (src_root / start).is_symlink():
            parent_rel = start.rsplit("/", 1)[0] if "/" in start else ""
            if parent_rel and not dry_run:
                (dst_root / parent_rel).mkdir(parents=True, exist_ok=True)
            handle(start)
    if not dry_run:
        for rel, s in reversed(dir_times):
            target = dst_root / rel if rel else dst_root
            try:
                os.utime(target, ns=(s.st_atime_ns, s.st_mtime_ns))
            except OSError:
                pass
    return result
