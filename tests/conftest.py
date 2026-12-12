"""Test helpers: fake homes and fake system commands.

End-to-end tests never touch the real session: every command that could
act on it (systemctl, pgrep, flatpak, nmcli...) is replaced by a stub that
does nothing, and the system is described explicitly instead of detected.
"""

from __future__ import annotations

import os
import shutil
import stat
import threading
from pathlib import Path

import pytest

from migrazione.core.events import Emitter
from migrazione.core.paths import AppPaths
from migrazione.core.settings import Settings
from migrazione.system.info import SystemInfo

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


def needs(*tools: str):
    missing = [t for t in tools if not shutil.which(t)]
    return pytest.mark.skipif(bool(missing), reason=f"needs {', '.join(missing)}")


def system_for(home: Path, host: str = "pc", distro_id: str = "fedora") -> SystemInfo:
    return SystemInfo(
        distro_id=distro_id,
        distro_name=f"{distro_id.title()} Test",
        family="fedora" if distro_id == "fedora" else "arch",
        package_manager="none",
        user=os.environ.get("USER", "user"),
        uid=os.getuid(),
        host=host,
        home=str(home),
        home_real=str(home),
        login_shell="/bin/bash",
        desktop="",
        python="3.13",
    )


@pytest.fixture
def make_context(tmp_path, monkeypatch):
    """make_context(home, dry_run=False, host="pc") -> RunContext on a fake system."""
    from migrazione.engine.context import RunContext

    stubs = write_stubs(tmp_path / "stubs")
    path = f"{stubs}:{os.environ.get('PATH', '/usr/bin:/bin')}"
    monkeypatch.setenv("PATH", path)
    monkeypatch.setenv("MIGRAZIONE_TEST_ROOT", str(tmp_path / "root"))
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    created = []

    def factory(home: Path, dry_run: bool = False, host: str = "pc", distro_id: str = "fedora") -> RunContext:
        env = {
            "PATH": path,
            "HOME": str(home),
            "USER": os.environ.get("USER", "user"),
            "LANG": "C.UTF-8",
            "MIGRAZIONE_TEST_ROOT": str(tmp_path / "root"),
        }
        paths = AppPaths.from_env(env, home=home)
        ctx = RunContext.create(
            paths=paths,
            settings=Settings(),
            events=Emitter(cancel=threading.Event()),
            dry_run=dry_run,
            system=system_for(home, host, distro_id),
            env=env,
        )
        created.append(ctx)
        return ctx

    yield factory
    for ctx in created:
        ctx.close()
