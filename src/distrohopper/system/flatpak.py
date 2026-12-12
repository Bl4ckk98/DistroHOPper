"""Flatpak apps, runtimes and remotes, read in a few calls."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from distrohopper.core.runner import Runner, read_text

FLATHUB_URL = "https://dl.flathub.org/repo/flathub.flatpakrepo"


@dataclass
class FlatpakApp:
    id: str
    origin: str
    installation: str  # system or user
    branch: str
    name: str


def apps(runner: Runner) -> list[FlatpakApp]:
    if not runner.which("flatpak"):
        return []
    res = runner.query(["flatpak", "list", "--app", "--columns=application,origin,installation,branch,name"])
    out = []
    for line in res.lines():
        cols = line.split("\t")
        if len(cols) >= 4:
            out.append(FlatpakApp(cols[0], cols[1], cols[2], cols[3], cols[4] if len(cols) > 4 else cols[0]))
    return out


def installed_refs(runner: Runner) -> set[tuple[str, str]]:
    """{(application-or-runtime id, installation)} for everything installed."""
    if not runner.which("flatpak"):
        return set()
    res = runner.query(["flatpak", "list", "--columns=application,installation"])
    return {(c[0], c[1]) for c in (line.split("\t") for line in res.lines()) if len(c) >= 2}


def remotes(runner: Runner) -> list[dict[str, str]]:
    if not runner.which("flatpak"):
        return []
    res = runner.query(["flatpak", "remotes", "--columns=name,url,options"])
    out = []
    for line in res.lines():
        c = line.split("\t")
        if len(c) >= 2:
            out.append({"name": c[0], "url": c[1], "options": c[2] if len(c) > 2 else ""})
    return out


def pinned_runtimes(runner: Runner) -> list[dict[str, str]]:
    """Runtimes and extensions installed on purpose (themes, plugins, Vulkan layers)."""
    if not runner.which("flatpak"):
        return []
    out = []
    for inst in ("system", "user"):
        for line in runner.query(["flatpak", "pin", f"--{inst}"]).lines():
            ref = line.split()[0]
            if ref.startswith("runtime/") and ".GL." not in ref and ".GL32." not in ref:
                out.append({"ref": ref, "installation": inst})
    return out


def running(runner: Runner) -> set[str]:
    if not runner.which("flatpak"):
        return set()
    return set(runner.query(["flatpak", "ps", "--columns=application"]).lines())


def app_name(app_id: str, home: Path, lang: str = "") -> str:
    """Localized name from the exported .desktop file."""
    lang = lang or os.environ.get("LANG", "").split("_")[0]
    candidates = [
        Path("/var/lib/flatpak/exports/share/applications") / f"{app_id}.desktop",
        home / ".local/share/flatpak/exports/share/applications" / f"{app_id}.desktop",
    ]
    for f in candidates:
        text = read_text(f)
        if not text:
            continue
        base = local = ""
        inside = False
        for line in text.splitlines():
            if line.startswith("["):
                inside = line.strip() == "[Desktop Entry]"
                continue
            if not inside:
                continue
            if lang and line.startswith(f"Name[{lang}]="):
                local = line.split("=", 1)[1]
            elif line.startswith("Name=") and not base:
                base = line[5:]
        if local or base:
            return local or base
    return app_id
