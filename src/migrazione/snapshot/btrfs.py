"""Read-only btrfs snapshot of the home, so a copy reads one frozen moment.

Without it, a browser or a database that writes while the copy runs can end
up saved half old and half new. With it, apps can stay open.

The snapshot always has the same path (``<subvolume>/.migrazione-linux-snapshot``):
restic recognises unchanged files by their path, so a stable path keeps
later copies fast. A leftover snapshot from an interrupted run is removed
before a new one is made.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from migrazione.core.runner import Runner
from migrazione.system.disks import fs_type

SNAPSHOT_NAME = ".migrazione-linux-snapshot"
BTRFS_SUBVOLUME_INODE = 256


def subvolume_root(path: Path) -> Path | None:
    """The root of the btrfs subvolume that contains ``path`` (its inode number is 256)."""
    p = path.resolve()
    try:
        dev = p.stat().st_dev
    except OSError:
        return None
    while True:
        try:
            st = p.stat()
        except OSError:
            return None
        if st.st_dev != dev:
            return None
        if st.st_ino == BTRFS_SUBVOLUME_INODE:
            return p
        if p.parent == p:
            return None
        p = p.parent


@dataclass
class SnapshotPlan:
    subvolume: Path  # subvolume holding the home
    snapshot: Path  # where the snapshot goes
    home_inside: Path  # the home as seen inside the snapshot
    unprivileged: bool  # the user owns the subvolume and can snapshot it alone


def plan(runner: Runner, home: Path) -> SnapshotPlan | None:
    """How to snapshot ``home``, or None if it is not on btrfs."""
    if fs_type(runner, home) != "btrfs":
        return None
    sub = subvolume_root(home)
    if sub is None:
        return None
    rel = home.resolve().relative_to(sub)
    snap = sub / SNAPSHOT_NAME
    try:
        owner = sub.stat().st_uid
    except OSError:
        return None
    unpriv = owner == os.getuid() and os.access(sub, os.W_OK) and bool(runner.which("btrfs"))
    return SnapshotPlan(sub, snap, snap / rel, unpriv)


def create_unprivileged(runner: Runner, p: SnapshotPlan) -> bool:
    if p.snapshot.exists():
        delete_unprivileged(runner, p)
    res = runner.query(["btrfs", "subvolume", "snapshot", "-r", str(p.subvolume), str(p.snapshot)], timeout=120)
    return res.ok and p.home_inside.is_dir()


def delete_unprivileged(runner: Runner, p: SnapshotPlan) -> bool:
    if not p.snapshot.exists():
        return True
    res = runner.query(["btrfs", "subvolume", "delete", str(p.snapshot)], timeout=120)
    return res.ok
