"""Choosing a backend, and finding copies on disks and servers."""

from __future__ import annotations

import glob
import json
import os
from dataclasses import dataclass
from pathlib import Path

from distrohopper.core.files import parse_env_file, read_json
from distrohopper.core.runner import Runner, read_text
from distrohopper.storage.base import COPY_PREFIXES, CopyReader
from distrohopper.storage.mirror import MirrorReader
from distrohopper.storage.restic import ResticReader, read_public_info
from distrohopper.storage.target import Target
from distrohopper.system.disks import POSIX_FS, fs_type


def choose_backend(requested: str, target: Target, runner: Runner, restic_found: bool) -> str:
    """ "mirror" on Linux file systems, "restic" elsewhere and when asked."""
    if requested in ("mirror", "restic"):
        return requested
    if target.remote:
        return "restic" if restic_found else "mirror"
    return "mirror" if fs_type(runner, target.path) in POSIX_FS else "restic"


@dataclass
class FoundCopy:
    target: Target  # the folder that contains the copy
    copy_dir: str  # distrohopper-<host>
    backend: str  # mirror, restic, legacy
    host: str
    distro: str
    updated: float
    encrypted: bool
    program: str = ""

    @property
    def location(self) -> str:
        suffix = ".restic" if self.backend == "restic" else ""
        return f"{self.target.display.rstrip('/')}/{self.copy_dir}{suffix}"

    @property
    def key(self) -> str:
        return f"{self.target}|{self.copy_dir}"


def _from_mirror(folder: Path, target: Target) -> FoundCopy | None:
    m = read_json(folder / "manifest.json")
    if not isinstance(m, dict) or "format" not in m:
        return None
    src = m.get("source") or {}
    secure = m.get("secure") or {}
    return FoundCopy(
        target,
        folder.name,
        "mirror",
        src.get("host", "?"),
        src.get("distro_name", ""),
        float(m.get("updated") or 0),
        any(v.get("encrypted") for v in secure.values() if isinstance(v, dict)),
        m.get("program", ""),
    )


def _from_legacy(folder: Path, target: Target) -> FoundCopy | None:
    env = parse_env_file(read_text(folder / "manifest.env"))  # parsed, never executed
    if not env:
        return None
    try:
        mtime = (folder / "manifest.env").stat().st_mtime
    except OSError:
        mtime = 0.0
    encrypted = (folder / "segreti.tar.gpg").exists() or (folder / "rete.tar.gpg").exists()
    return FoundCopy(
        target,
        folder.name,
        "legacy",
        env.get("SRC_HOST", "?"),
        env.get("SRC_NOME", ""),
        mtime,
        encrypted,
        env.get("VERSIONE_PROGRAMMA", "2"),
    )


def scan_folder(folder: Path) -> list[FoundCopy]:
    """Copies inside ``folder`` (or ``folder`` itself, if it is a copy)."""
    out: list[FoundCopy] = []
    target = Target(str(folder))
    if folder.name.startswith(COPY_PREFIXES) and (folder / "manifest.json").is_file():
        c = _from_mirror(folder, Target(str(folder.parent)))
        return [c] if c else []
    if folder.name.startswith(COPY_PREFIXES) and folder.name.endswith(".restic"):
        folder = folder.parent
        target = Target(str(folder))
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except OSError:
        return out
    for e in entries:
        if not e.name.startswith(COPY_PREFIXES):
            continue
        p = Path(e.path)
        if e.is_dir(follow_symlinks=False):
            if (p / "manifest.json").is_file():
                c = _from_mirror(p, target)
            elif (p / "manifest.env").is_file():
                c = _from_legacy(p, target)
            else:
                c = None
            if c:
                out.append(c)
        elif e.name.endswith(".json") and (folder / (e.name[:-5] + ".restic")).is_dir():
            info = read_json(p)
            if isinstance(info, dict):
                out.append(
                    FoundCopy(
                        target,
                        e.name[:-5],
                        "restic",
                        info.get("host", "?"),
                        info.get("distro", ""),
                        float(info.get("updated") or 0),
                        True,
                        info.get("program", ""),
                    )
                )
    return out


def default_places(user: str, home: Path, received: Path) -> list[Path]:
    patterns = [f"/run/media/{user}/*", f"/media/{user}/*", "/media/*", "/var/mnt/*", "/mnt/*"]
    places: list[Path] = []
    for pattern in patterns:
        for p in sorted(glob.glob(pattern)):
            places.append(Path(p))
            # A copy is also found one level down, in a folder with an obvious name.
            places.extend(
                Path(x)
                for x in sorted(glob.glob(f"{p}/*/"))
                if Path(x).name.lower() in ("backup", "backups", "copie", "copia", "distrohopper")
            )
    places.append(home)
    if received.is_dir():
        places.append(received)
    seen, out = set(), []
    for p in places:
        key = os.path.realpath(p)
        if key not in seen and os.path.isdir(p):
            seen.add(key)
            out.append(p)
    return out


def discover(places: list[Path]) -> list[FoundCopy]:
    found: dict[str, FoundCopy] = {}
    for place in places:
        for c in scan_folder(place):
            found.setdefault(os.path.realpath(c.location), c)
    return sorted(found.values(), key=lambda c: c.updated, reverse=True)


def discover_remote(target: Target, runner: Runner) -> list[FoundCopy]:
    """Copies in a folder over SSH."""
    script = (
        'cd "$1" 2>/dev/null || exit 0; for d in ' + " ".join(f"{p}*" for p in COPY_PREFIXES) + "; do "
        'if [ -f "$d/manifest.json" ]; then printf "M\\t%s\\t" "$d"; tr -d "\\n" < "$d/manifest.json"; echo; '
        'elif [ -d "$d" ] && [ "${d%.restic}" != "$d" ] && [ -f "${d%.restic}.json" ]; then '
        'printf "R\\t%s\\t" "${d%.restic}"; tr -d "\\n" < "${d%.restic}.json"; echo; fi; done'
    )
    res = target.ssh(runner, ["sh", "-c", script, "sh", target.path])
    out = []
    for line in res.lines():
        kind, _, rest = line.partition("\t")
        name, _, body = rest.partition("\t")
        try:
            data = json.loads(body)
        except ValueError:
            continue
        if kind == "M":
            src = data.get("source") or {}
            enc = any(v.get("encrypted") for v in (data.get("secure") or {}).values() if isinstance(v, dict))
            out.append(
                FoundCopy(
                    target,
                    name,
                    "mirror",
                    src.get("host", "?"),
                    src.get("distro_name", ""),
                    float(data.get("updated") or 0),
                    enc,
                    data.get("program", ""),
                )
            )
        elif kind == "R":
            out.append(
                FoundCopy(
                    target,
                    name,
                    "restic",
                    data.get("host", "?"),
                    data.get("distro", ""),
                    float(data.get("updated") or 0),
                    True,
                    data.get("program", ""),
                )
            )
    return out


def open_reader(found: FoundCopy, runner: Runner, restic_binary: str | None, staging: Path) -> CopyReader:
    if found.backend == "mirror":
        return MirrorReader(found.target.join(found.copy_dir), runner)
    if found.backend == "restic":
        if not restic_binary:
            raise FileNotFoundError("restic")
        return ResticReader(found.target, found.copy_dir, runner, restic_binary, staging)
    raise ValueError("copies made by version 2 of the program (a single script) cannot be restored by this version")


__all__ = [
    "FoundCopy",
    "choose_backend",
    "discover",
    "discover_remote",
    "open_reader",
    "read_public_info",
    "scan_folder",
]
