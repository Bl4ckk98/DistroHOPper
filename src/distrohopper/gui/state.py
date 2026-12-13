"""What the pages share: paths, settings, this system, the running tasks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QObject, Signal

from distrohopper.core.choices import Choices
from distrohopper.core.events import Emitter
from distrohopper.core.history import History
from distrohopper.core.hosts import HostStore
from distrohopper.core.paths import AppPaths
from distrohopper.core.runner import Runner
from distrohopper.core.settings import JobStore, Settings
from distrohopper.engine.context import RunContext
from distrohopper.gui.worker import Tasks
from distrohopper.system.info import SystemInfo


class AppState(QObject):
    system_ready = Signal()
    history_changed = Signal()
    jobs_changed = Signal()
    hosts_changed = Signal()  # saved SSH servers
    appearance_changed = Signal()  # language or theme: the window is rebuilt in the new one

    def __init__(self, paths: AppPaths | None = None):
        super().__init__()
        self.paths = (paths or AppPaths.from_env()).ensure()
        self.settings = Settings.load(self.paths)
        self.jobs = JobStore(self.paths)
        self.choices = Choices(self.paths)  # what was ticked last time, per kind
        self.hosts = HostStore(self.paths)
        self.history = History(self.paths)
        self.history.prune(max(7, self.settings.keep_logs_days))
        self.tasks = Tasks(self)
        self.system: SystemInfo | None = None
        self.extra: dict[str, Any] = {}
        self.restic: str | None = None

    def context(self, events: Emitter, dry_run: bool = False, unattended: bool = False) -> RunContext:
        return RunContext.create(
            paths=self.paths,
            settings=self.settings,
            events=events,
            dry_run=dry_run,
            unattended=unattended,
            system=self.system,
        )

    def detect(self) -> None:
        """Look at the system once, in the background."""
        from distrohopper.snapshot import btrfs
        from distrohopper.storage.restic_bin import find

        def work(_events: Emitter) -> dict[str, Any]:
            from distrohopper.system.info import detect

            runner = Runner()
            info = detect(runner)
            from pathlib import Path

            return {
                "system": info,
                "restic": find(runner, self.paths, self.settings.restic_path),
                "snapshot": btrfs.plan(runner, Path(info.home)) is not None,
            }

        def done(result: dict[str, Any]) -> None:
            self.system = result["system"]
            self.restic = result["restic"]
            self.extra["snapshot"] = result["snapshot"]
            self.system_ready.emit()

        self.tasks.start(work, done)


@dataclass
class Flow:
    """Answers collected by a guided flow before it starts."""

    values: dict[str, Any] = field(default_factory=dict)

    def __getitem__(self, key: str) -> Any:
        return self.values.get(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.values[key] = value
