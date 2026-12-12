"""Test helpers: fake homes and fake system commands.

End-to-end tests never touch the real session: every command that could
act on it (systemctl, pgrep, flatpak, nmcli...) is replaced by a stub that
does nothing, and the system is described explicitly instead of detected.
"""

from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

import pytest

from distrohopper.core.events import Emitter
from distrohopper.core.paths import AppPaths
from distrohopper.core.settings import Settings
from distrohopper.system.info import SystemInfo
from stubs import STUBS, write_stubs  # noqa: F401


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
    from distrohopper.engine.context import RunContext

    stubs = write_stubs(tmp_path / "stubs")
    path = f"{stubs}:{os.environ.get('PATH', '/usr/bin:/bin')}"
    monkeypatch.setenv("PATH", path)
    monkeypatch.setenv("DISTROHOPPER_TEST_ROOT", str(tmp_path / "root"))
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    created = []

    def factory(home: Path, dry_run: bool = False, host: str = "pc", distro_id: str = "fedora") -> RunContext:
        env = {
            "PATH": path,
            "HOME": str(home),
            "USER": os.environ.get("USER", "user"),
            "LANG": "C.UTF-8",
            "DISTROHOPPER_TEST_ROOT": str(tmp_path / "root"),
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
