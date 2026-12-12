"""Fake system commands for tests and for the bundle check (no pytest needed)."""

from __future__ import annotations

import stat
from pathlib import Path

STUBS = [
    "systemctl",
    "pgrep",
    "pkill",
    "kquitapp5",
    "kquitapp6",
    "kstart",
    "plasmashell",
    "gnome-shell",
    "dconf",
    "gsettings",
    "flatpak",
    "nmcli",
    "bluetoothctl",
    "podman",
    "docker",
    "distrobox",
    "steam",
    "crontab",
    "lpstat",
    "firewall-cmd",
    "virsh",
    "hostnamectl",
    "timedatectl",
    "localectl",
    "lspci",
    "snap",
    "brew",
    "pipx",
    "uv",
    "npm",
    "cargo",
    "rpm",
    "dnf",
    "dnf5",
    "rpm-ostree",
    "pacman",
    "apt-get",
    "apt-mark",
    "apt-cache",
    "dpkg-query",
    "zypper",
    "paru",
    "yay",
    "pkexec",
    "sudo",
    "notify-send",
    "secret-tool",
    "fc-list",
    "btrfs",
    "locale",
    "nix",
    "lsblk",
    "findmnt",
]


def write_stubs(folder: Path, extra: dict[str, str] | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    scripts = {name: "#!/bin/sh\nexit 1\n" for name in STUBS}
    scripts.update(extra or {})
    for name, body in scripts.items():
        p = folder / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return folder
