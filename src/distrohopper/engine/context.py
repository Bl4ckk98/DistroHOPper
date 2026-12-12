"""Everything a module needs during a run, in one object."""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from distrohopper.core.events import Emitter
from distrohopper.core.i18n import _
from distrohopper.core.paths import AppPaths, home_relative_excludes
from distrohopper.core.runner import Runner
from distrohopper.core.settings import Settings
from distrohopper.knowledge import KnowledgeBase
from distrohopper.privileged.client import AuthError, HelperClient, HelperError
from distrohopper.storage.base import CopyReader
from distrohopper.system import info as sysinfo
from distrohopper.system.packages import PackageManager

BREW_PREFIX = Path("/home/linuxbrew/.linuxbrew")


@dataclass
class RunContext:
    paths: AppPaths
    settings: Settings
    system: sysinfo.SystemInfo
    kb: KnowledgeBase
    runner: Runner
    events: Emitter
    helper: HelperClient
    tmp: Path
    dry_run: bool = False
    unattended: bool = False
    source_root: Path = field(default_factory=Path.home)  # export: the home, or its snapshot
    copy: CopyReader | None = None  # restore: the copy being restored
    stamp: str = field(default_factory=lambda: f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}")
    state: dict[str, Any] = field(default_factory=dict)  # shared between modules during one run
    cleanup: list[Any] = field(default_factory=list)

    @classmethod
    def create(
        cls,
        *,
        paths: AppPaths | None = None,
        settings: Settings | None = None,
        events: Emitter | None = None,
        dry_run: bool = False,
        unattended: bool = False,
        system: sysinfo.SystemInfo | None = None,
        env: dict[str, str] | None = None,
        cancel: threading.Event | None = None,
    ) -> RunContext:
        paths = (paths or AppPaths.from_env()).ensure()
        settings = settings or Settings.load(paths)
        events = events or Emitter(cancel=cancel)
        env = dict(os.environ if env is None else env)
        if (BREW_PREFIX / "bin/brew").exists() and str(BREW_PREFIX / "bin") not in env.get("PATH", ""):
            env["PATH"] = env.get("PATH", "") + f":{BREW_PREFIX / 'bin'}"
        runner = Runner(dry_run=dry_run, env=env, cancel=events.cancel_event, on_log=events.log)
        system = system or sysinfo.detect(runner, env=env)
        tmp = Path(tempfile.mkdtemp(prefix="distrohopper-"))
        os.chmod(tmp, 0o700)
        return cls(
            paths=paths,
            settings=settings,
            system=system,
            kb=KnowledgeBase.load(paths.user_knowledge),
            runner=runner,
            events=events,
            helper=HelperClient(events, unattended=unattended, env=env),
            tmp=tmp,
            dry_run=dry_run,
            unattended=unattended,
            source_root=Path(system.home),
        )

    def close(self) -> None:
        self.helper.close()
        for cleanup in reversed(self.cleanup):
            cleanup()
        self.cleanup.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def bind_reader(self, copy: CopyReader) -> None:
        """Use this run's preview mode, cancellation and log for an already opened copy."""
        copy.runner = self.runner
        for name in ("rsync", "restic"):
            backend = getattr(copy, name, None)
            if backend is not None:
                backend.runner = self.runner
        self.copy = copy

    # ------------------------------------------------------------ shortcuts

    @property
    def home(self) -> Path:
        return Path(self.system.home)

    @cached_property
    def pm(self) -> PackageManager:
        return PackageManager(self.system.package_manager, self.runner)

    @property
    def lists(self) -> Path:
        """Lists of the copy being restored."""
        assert self.copy is not None
        return self.copy.lists

    @property
    def backup_dir(self) -> Path:
        """Where a restore puts the files it replaces."""
        return self.paths.replaced / self.stamp

    def own_excludes(self) -> list[str]:
        """The program's own folders, as anchored patterns."""
        return [f"/{p}/" for p in home_relative_excludes(self.paths)]

    def admin(self, op: str, reason: str, **args: Any) -> dict[str, Any] | None:
        """Run an administrator operation. Problems become warnings; returns None if it did not happen."""
        if self.dry_run:
            self.events.log(f"[preview] admin {op}")
            return {}
        try:
            return self.helper.call(op, reason, **args)
        except AuthError:
            self.events.warning(_("{what}: skipped, the administrator password was not given").format(what=reason))
        except HelperError as exc:
            self.events.warning(_("{what}: not done ({error})").format(what=reason, error=exc))
        return None

    def user_tmp(self, name: str) -> Path:
        """A private folder in the run's temporary area (readable by the helper as the user's own)."""
        p = self.tmp / name
        p.mkdir(parents=True, exist_ok=True)
        os.chmod(p, 0o700)
        return p
