"""Finding restic, or fetching the official build when the distribution has none.

Search order: the path in the settings, the system PATH, the copy fetched
earlier (~/.local/share/distrohopper/bin), and the restic stored inside
a copy (so a restore works offline). The download comes from the restic
project's GitHub releases and is checked against their SHA256SUMS file.
"""

from __future__ import annotations

import bz2
import hashlib
import json
import os
import platform
import re
import urllib.request
from collections.abc import Callable
from importlib import resources
from pathlib import Path

from distrohopper.core.files import write_atomic
from distrohopper.core.paths import AppPaths
from distrohopper.core.runner import Runner

MIN_VERSION = (0, 16, 0)
RELEASES = "https://api.github.com/repos/restic/restic/releases/latest"
_ARCH = {
    "x86_64": "amd64",
    "aarch64": "arm64",
    "armv7l": "arm",
    "i686": "386",
    "riscv64": "riscv64",
    "ppc64le": "ppc64le",
    "s390x": "s390x",
}


def version(runner: Runner, binary: str) -> tuple[int, int, int] | None:
    res = runner.query([binary, "version"], timeout=20)
    m = re.search(r"restic (\d+)\.(\d+)\.(\d+)", res.out)
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def find(runner: Runner, paths: AppPaths, configured: str = "", extra: list[Path] | None = None) -> str | None:
    candidates = [configured] if configured else []
    found = runner.which("restic")
    if found:
        candidates.append(found)
    candidates.append(str(paths.bin / "restic"))
    candidates.append(str(resources.files("distrohopper.data") / "bin" / "restic"))
    candidates += [str(p) for p in extra or []]
    for c in candidates:
        if c and os.access(c, os.X_OK):
            v = version(runner, c)
            if v and v >= MIN_VERSION:
                return c
    return None


def download(paths: AppPaths, on_progress: Callable[[int, int], None] | None = None, timeout: float = 60) -> Path:
    """Fetch the latest official restic for this architecture. Raises OSError on failure."""
    arch = _ARCH.get(platform.machine())
    if not arch:
        raise OSError(f"no restic build for {platform.machine()}")
    with urllib.request.urlopen(RELEASES, timeout=timeout) as resp:
        release = json.load(resp)
    tag = release["tag_name"].lstrip("v")
    asset_name = f"restic_{tag}_linux_{arch}.bz2"
    assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
    if asset_name not in assets or "SHA256SUMS" not in assets:
        raise OSError(f"{asset_name} not found in the release")
    with urllib.request.urlopen(assets["SHA256SUMS"], timeout=timeout) as resp:
        sums = resp.read().decode()
    expected = next((line.split()[0] for line in sums.splitlines() if line.strip().endswith(asset_name)), "")
    if not expected:
        raise OSError("checksum missing")
    data = bytearray()
    with urllib.request.urlopen(assets[asset_name], timeout=timeout) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        while chunk := resp.read(1 << 16):
            data.extend(chunk)
            if on_progress:
                on_progress(len(data), total)
    if hashlib.sha256(data).hexdigest() != expected:
        raise OSError("checksum mismatch: the download is damaged or was altered")
    dest = paths.bin / "restic"
    write_atomic(dest, bz2.decompress(bytes(data)), mode=0o755)
    return dest
