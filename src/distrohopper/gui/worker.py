"""Running engine operations off the interface thread.

A :class:`Task` runs a function in a QThread. The engine's events arrive in
the interface thread as Qt signals, so widgets update safely while the
work goes on, and the window never freezes.
"""

from __future__ import annotations

import threading
import traceback
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal

from distrohopper.core.events import Cancelled, Emitter, Event
from distrohopper.core.i18n import _


class _Bridge(QObject):
    event = Signal(object)
    done = Signal(object)
    failed = Signal(str)


class Task(QThread):
    def __init__(self, fn: Callable[[Emitter], Any], parent: QObject | None = None):
        super().__init__(parent)
        self.fn = fn
        self.bridge = _Bridge()
        self.events = Emitter(cancel=threading.Event())
        self.events.connect(self._forward)
        self.result: Any = None
        self.error = ""

    def _forward(self, ev: Event) -> None:
        self.bridge.event.emit(ev)

    def run(self) -> None:
        try:
            self.result = self.fn(self.events)
        except Cancelled:
            self.bridge.failed.emit(_("The operation was stopped."))
            return
        except Exception as exc:  # shown to the user; the traceback goes to the log
            self.error = f"{exc}" or exc.__class__.__name__
            self.events.log(traceback.format_exc())
            self.bridge.failed.emit(self.error)
            return
        self.bridge.done.emit(self.result)

    def cancel(self) -> None:
        self.events.cancel_event.set()


class Tasks(QObject):
    """Keeps running tasks alive and lets the window stop them all on close."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.running: list[Task] = []

    def start(
        self,
        fn: Callable[[Emitter], Any],
        on_done: Callable[[Any], None] | None = None,
        on_failed: Callable[[str], None] | None = None,
        on_event: Callable[[Event], None] | None = None,
    ) -> Task:
        task = Task(fn, self)
        if on_event:
            task.bridge.event.connect(on_event)
        if on_done:
            task.bridge.done.connect(on_done)
        if on_failed:
            task.bridge.failed.connect(on_failed)
        task.finished.connect(lambda t=task: self._forget(t))
        self.running.append(task)
        task.start()
        return task

    def _forget(self, task: Task) -> None:
        if task in self.running:
            self.running.remove(task)
        task.deleteLater()

    def busy(self) -> bool:
        return any(t.isRunning() for t in self.running)

    def stop_all(self, wait_ms: int = 250) -> bool:
        for t in list(self.running):
            t.cancel()
        for t in list(self.running):
            t.wait(wait_ms)
        return not self.busy()
