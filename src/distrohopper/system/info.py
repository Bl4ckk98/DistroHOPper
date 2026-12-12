"""What system we are on: distribution, package manager, desktop, user."""

from __future__ import annotations

import os
import platform
import pwd
import socket
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from distrohopper.core.files import parse_env_file
from distrohopper.core.runner import Runner, read_text

# Families share package names closely enough to use one column of the
# knowledge base. Order matters: the first match wins.
_FAMILIES = (
    ("arch", ("arch", "cachyos", "manjaro", "endeavouros", "garuda", "artix", "steamos")),
    ("fedora", ("fedora", "rhel", "centos", "rocky", "almalinux", "nobara", "bazzite", "ultramarine")),
    ("suse", ("suse", "opensuse", "opensuse-tumbleweed", "opensuse-leap", "sles")),
    ("debian", ("debian", "ubuntu", "linuxmint", "pop", "elementary", "zorin", "kali", "neon", "pureos")),
    ("void", ("void",)),
    ("alpine", ("alpine", "postmarketos")),
    ("gentoo", ("gentoo", "funtoo")),
    ("nixos", ("nixos",)),
    ("solus", ("solus",)),
)

FAMILIES = tuple(f for f, _ in _FAMILIES)


def family_of(distro_id: str, id_like: str) -> str:
    words = {w.strip().lower() for w in f"{distro_id} {id_like}".split()}
    for family, members in _FAMILIES:
        if words & set(members):
            return family
    return "other"


@dataclass
class SystemInfo:
    distro_id: str = "linux"
    distro_name: str = "Linux"
    distro_version: str = ""
    id_like: str = ""
    family: str = "other"
    package_manager: str = "none"  # pacman, dnf, rpm-ostree, apt, zypper, xbps, apk, emerge, eopkg, nix, none
    atomic: bool = False  # image-based system: rpm-ostree, bootc, transactional-update, SteamOS...
    layering: bool = True  # on atomic systems: can packages be added to the image?
    aur_helper: str = ""
    user: str = ""
    uid: int = 0
    host: str = ""
    home: str = ""
    home_real: str = ""
    login_shell: str = ""
    desktop: str = ""
    desktop_version: str = ""
    session_type: str = ""
    kernel: str = ""
    arch: str = ""
    python: str = ""
    nvidia: bool = False
    tools: dict[str, bool] = field(default_factory=dict)

    @property
    def is_kde(self) -> bool:
        return "KDE" in self.desktop.upper()

    @property
    def is_gnome(self) -> bool:
        return "GNOME" in self.desktop.upper()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SystemInfo:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def _package_manager(runner: Runner, root: Path) -> tuple[str, bool, bool]:
    """(manager, atomic, layering)."""
    if (root / "run/ostree-booted").exists():
        if runner.which("rpm-ostree"):
            return "rpm-ostree", True, True
        return ("dnf" if runner.which("dnf5") or runner.which("dnf") else "none"), True, False
    if runner.which("pacman"):
        steamos = "steamos" in read_text(root / "etc/os-release").lower()
        return "pacman", steamos, not steamos
    for manager, commands in (
        ("dnf", ("dnf5", "dnf")),
        ("apt", ("apt-get",)),
        ("zypper", ("zypper",)),
        ("xbps", ("xbps-install",)),
        ("apk", ("apk",)),
        ("emerge", ("emerge",)),
        ("eopkg", ("eopkg",)),
        ("nix", ("nixos-rebuild",)),
    ):
        if any(runner.which(c) for c in commands):
            if manager == "zypper" and runner.which("transactional-update"):
                return manager, True, True
            return manager, False, True
    return "none", False, False


_DESKTOPS = {
    "KDE": "KDE Plasma",
    "GNOME": "GNOME",
    "X-CINNAMON": "Cinnamon",
    "CINNAMON": "Cinnamon",
    "XFCE": "Xfce",
    "MATE": "MATE",
    "LXQT": "LXQt",
    "LXDE": "LXDE",
    "BUDGIE": "Budgie",
    "HYPRLAND": "Hyprland",
    "SWAY": "Sway",
    "COSMIC": "COSMIC",
    "PANTHEON": "Pantheon",
    "DEEPIN": "Deepin",
    "ENLIGHTENMENT": "Enlightenment",
    "UNITY": "Unity",
    "NIRI": "niri",
    "I3": "i3",
}


def desktop_name(raw: str) -> str:
    """A readable desktop name from XDG_CURRENT_DESKTOP ("ubuntu:GNOME" is GNOME, "X-Cinnamon" is Cinnamon)."""
    parts = [p for p in raw.replace(";", ":").split(":") if p]
    for part in reversed(parts):
        if part.upper() in _DESKTOPS:
            return _DESKTOPS[part.upper()]
    return parts[-1] if parts else ""


def desktop_version(runner: Runner, desktop: str) -> str:
    d = desktop.upper()
    if "KDE" in d and runner.which("plasmashell"):
        res = runner.query(["plasmashell", "--version"], timeout=10)
        parts = res.out.split()
        return parts[1] if len(parts) > 1 else ""
    if "GNOME" in d and runner.which("gnome-shell"):
        res = runner.query(["gnome-shell", "--version"], timeout=10)
        return res.out.split()[-1] if res.out.split() else ""
    return ""


def has_nvidia(root: Path = Path("/")) -> bool:
    """NVIDIA GPU present (PCI vendor 0x10de, display class), without needing lspci."""
    base = root / "sys/bus/pci/devices"
    try:
        for dev in base.iterdir():
            vendor = read_text(dev / "vendor").strip()
            klass = read_text(dev / "class").strip()
            if vendor == "0x10de" and klass.startswith("0x03"):
                return True
    except OSError:
        return False
    return False


def detect(runner: Runner, root: Path = Path("/"), env: dict[str, str] | None = None) -> SystemInfo:
    env = os.environ if env is None else env
    osr = parse_env_file(read_text(root / "etc/os-release") or read_text(root / "usr/lib/os-release"))
    info = SystemInfo()
    info.distro_id = osr.get("ID", "linux").lower() or "linux"
    info.distro_name = osr.get("PRETTY_NAME") or osr.get("NAME") or "Linux"
    info.distro_version = osr.get("VERSION_ID", "")
    info.id_like = osr.get("ID_LIKE", "")
    info.family = family_of(info.distro_id, info.id_like)
    info.package_manager, info.atomic, info.layering = _package_manager(runner, root)
    if info.package_manager == "pacman":
        info.aur_helper = next((h for h in ("paru", "yay") if runner.which(h)), "")
    pw = pwd.getpwuid(os.getuid())
    info.user = env.get("USER") or pw.pw_name
    info.uid = os.getuid()
    info.home = env.get("HOME") or pw.pw_dir
    info.home_real = os.path.realpath(info.home)
    info.login_shell = pw.pw_shell
    info.host = socket.gethostname().split(".")[0]
    info.desktop = env.get("XDG_CURRENT_DESKTOP", "")
    if not info.desktop:
        info.desktop = "KDE" if runner.which("plasmashell") else "GNOME" if runner.which("gnome-shell") else ""
    info.desktop_version = desktop_version(runner, info.desktop)
    info.session_type = env.get("XDG_SESSION_TYPE", "")
    info.kernel = platform.release()
    info.arch = platform.machine()
    info.python = f"{sys.version_info.major}.{sys.version_info.minor}"
    py = runner.which("python3")
    if py:
        res = runner.query([py, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"], timeout=10)
        if res.ok and res.out.strip():
            info.python = res.out.strip()
    info.nvidia = has_nvidia(root)
    for tool in (
        "rsync",
        "restic",
        "gpg",
        "zstd",
        "flatpak",
        "snap",
        "brew",
        "podman",
        "docker",
        "distrobox",
        "btrfs",
        "pkexec",
        "systemctl",
        "nmcli",
        "bluetoothctl",
        "secret-tool",
        "ssh",
        "openssl",
    ):
        info.tools[tool] = bool(runner.which(tool))
    return info
