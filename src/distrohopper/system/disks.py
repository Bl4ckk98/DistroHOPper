"""Mounted disks: where a copy can go, and what kind of file system it has."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from distrohopper.core.runner import Runner

# File systems that keep Linux permissions, links and owners: a browsable
# mirror works there. Everything else gets a restic repository.
POSIX_FS = {
    "ext2",
    "ext3",
    "ext4",
    "btrfs",
    "xfs",
    "f2fs",
    "bcachefs",
    "zfs",
    "jfs",
    "reiserfs",
    "nilfs2",
    "nfs",
    "nfs4",
    "tmpfs",
    "overlay",
    "fuse.sshfs",
}
FAT_FS = {"vfat", "msdos", "fat"}

_SKIP_TARGETS = (
    "/boot",
    "/efi",
    "/sysroot",
    "/run/credentials",
    "/var/lib/",
    "/snap/",
    "/proc",
    "/sys",
    "/dev",
    "/run/user",
    "/var/lib/containers",
    "/usr",
    "/etc",
)


@dataclass
class Disk:
    mountpoint: str
    fstype: str
    source: str
    label: str
    free: int
    size: int
    removable: bool
    same_disk_as_home: bool

    @property
    def posix(self) -> bool:
        return self.fstype in POSIX_FS

    @property
    def fat(self) -> bool:
        return self.fstype in FAT_FS


def free_space(path: str | Path) -> tuple[int, int]:
    """(free, total) bytes of the file system holding ``path``."""
    try:
        st = os.statvfs(path)
    except OSError:
        return 0, 0
    return st.f_bavail * st.f_frsize, st.f_blocks * st.f_frsize


def fs_type(runner: Runner, path: str | Path) -> str:
    res = runner.query(["findmnt", "-no", "FSTYPE", "-T", str(path)], timeout=10)
    return res.out.strip().splitlines()[0] if res.ok and res.out.strip() else ""


def mount_of(runner: Runner, path: str | Path) -> str:
    res = runner.query(["findmnt", "-no", "TARGET", "-T", str(path)], timeout=10)
    return res.out.strip().splitlines()[0] if res.ok and res.out.strip() else ""


def _parent_disk(runner: Runner, source: str) -> str:
    source = source.split("[")[0]
    if not source.startswith("/dev/"):
        return ""
    res = runner.query(["lsblk", "-nrso", "NAME,TYPE", source], timeout=10)
    for line in res.lines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == "disk":
            return parts[0]
    return ""


def disk_of(runner: Runner, path: str | Path) -> str:
    res = runner.query(["findmnt", "-no", "SOURCE", "-T", str(path)], timeout=10)
    return _parent_disk(runner, res.out.strip()) if res.ok else ""


def list_disks(runner: Runner, home: str) -> list[Disk]:
    """Mounted file systems other than the system and the home: candidate destinations."""
    res = runner.query(["findmnt", "-J", "-l", "-o", "TARGET,FSTYPE,SOURCE,LABEL"], timeout=15)
    try:
        rows = json.loads(res.out).get("filesystems", [])
    except ValueError:
        return []
    root_src = next((r["source"].split("[")[0] for r in rows if r.get("target") == "/"), "")
    home_src = ""
    home_mount = mount_of(runner, home)
    for r in rows:
        if r.get("target") == home_mount:
            home_src = (r.get("source") or "").split("[")[0]
    home_disk = _parent_disk(runner, home_src)
    lsblk = runner.query(["lsblk", "-J", "-o", "NAME,PATH,RM,HOTPLUG,TRAN"], timeout=10)
    removable: set[str] = set()
    try:
        for dev in _walk(json.loads(lsblk.out).get("blockdevices", [])):
            if dev.get("rm") in (True, "1") or dev.get("hotplug") in (True, "1") or dev.get("tran") == "usb":
                removable.add(dev.get("path", ""))
    except ValueError:
        pass
    seen: set[str] = set()
    disks = []
    for r in rows:
        target, src = r.get("target") or "", (r.get("source") or "").split("[")[0]
        if not src.startswith("/dev/") or src in (root_src, home_src) or src in seen:
            continue
        if target == "/" or any(target == s or target.startswith(s.rstrip("/") + "/") for s in _SKIP_TARGETS):
            continue
        if not os.access(target, os.W_OK):
            continue
        seen.add(src)
        free, size = free_space(target)
        parent = _parent_disk(runner, src)
        disks.append(
            Disk(
                mountpoint=target,
                fstype=r.get("fstype") or "",
                source=src,
                label=r.get("label") or os.path.basename(target) or target,
                free=free,
                size=size,
                removable=src in removable or any(src.startswith(d) for d in removable if d),
                same_disk_as_home=bool(home_disk) and parent == home_disk,
            )
        )
    return disks


def _walk(devices: list[dict]) -> list[dict]:
    out = []
    for d in devices:
        out.append(d)
        out.extend(_walk(d.get("children") or []))
    return out
