"""Events that the engine sends to whoever is watching (GUI, CLI, log, report).

The engine never talks to the user directly: it emits events. The GUI turns
them into a timeline and progress bars, the CLI into terminal lines, and the
:class:`Report` keeps what the user must read at the end.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Level(StrEnum):
    INFO = "info"
    OK = "ok"
    WARNING = "warning"
    MANUAL = "manual"
    ERROR = "error"


class StepStatus(StrEnum):
    RUNNING = "running"
    OK = "ok"
    WARNING = "warning"
    ERROR = "error"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class StepStarted:
    key: str
    title: str


@dataclass(frozen=True)
class StepFinished:
    key: str
    status: StepStatus
    seconds: float = 0.0


@dataclass(frozen=True)
class Progress:
    """``fraction`` is None when the amount of work is unknown."""

    fraction: float | None
    done: int = 0
    total: int = 0
    rate: float = 0.0
    detail: str = ""


@dataclass(frozen=True)
class Notice:
    level: Level
    text: str
    step: str = ""


@dataclass(frozen=True)
class LogLine:
    text: str


@dataclass(frozen=True)
class AuthRequested:
    """Administrator authentication is about to be asked (polkit dialog)."""

    reason: str


@dataclass(frozen=True)
class Payload:
    """Structured data for a watcher, for example a finished inventory section."""

    kind: str
    data: Any


Event = StepStarted | StepFinished | Progress | Notice | LogLine | AuthRequested | Payload
Sink = Callable[[Event], None]


class Cancelled(Exception):
    """The user stopped the operation."""


@dataclass
class Report:
    """What happened, for the summary at the end and the saved report."""

    done: list[Notice] = field(default_factory=list)
    warnings: list[Notice] = field(default_factory=list)
    manual: list[Notice] = field(default_factory=list)
    errors: list[Notice] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    reboot_recommended: bool = False

    def add(self, notice: Notice) -> None:
        bucket = {
            Level.OK: self.done,
            Level.WARNING: self.warnings,
            Level.MANUAL: self.manual,
            Level.ERROR: self.errors,
        }.get(notice.level)
        if bucket is not None:
            bucket.append(notice)

    @property
    def status(self) -> str:
        if self.errors:
            return "error"
        if self.warnings:
            return "warning"
        return "ok"

    def to_dict(self) -> dict[str, Any]:
        def notices(items: list[Notice]) -> list[dict[str, str]]:
            return [{"text": n.text, "step": n.step} for n in items]

        return {
            "status": self.status,
            "done": notices(self.done),
            "warnings": notices(self.warnings),
            "manual": notices(self.manual),
            "errors": notices(self.errors),
            "steps": self.steps,
            "reboot_recommended": self.reboot_recommended,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Report:
        def notices(key: str, level: Level) -> list[Notice]:
            return [Notice(level, n.get("text", ""), n.get("step", "")) for n in data.get(key, [])]

        return cls(
            done=notices("done", Level.OK),
            warnings=notices("warnings", Level.WARNING),
            manual=notices("manual", Level.MANUAL),
            errors=notices("errors", Level.ERROR),
            steps=list(data.get("steps", [])),
            reboot_recommended=bool(data.get("reboot_recommended")),
        )


class Emitter:
    """Fan-out of events to sinks, with helpers used throughout the engine."""

    def __init__(self, sinks: list[Sink] | None = None, cancel: threading.Event | None = None):
        self.sinks: list[Sink] = list(sinks or [])
        self.cancel_event = cancel or threading.Event()
        self.report = Report()
        self._step = ""
        self._step_worst = StepStatus.OK
        self._lock = threading.Lock()

    def connect(self, sink: Sink) -> None:
        self.sinks.append(sink)

    def emit(self, event: Event) -> None:
        if isinstance(event, Notice):
            self.report.add(event)
            if event.level == Level.WARNING and self._step_worst == StepStatus.OK:
                self._step_worst = StepStatus.WARNING
            elif event.level == Level.ERROR:
                self._step_worst = StepStatus.ERROR
        with self._lock:
            for sink in list(self.sinks):
                sink(event)

    def check_cancel(self) -> None:
        if self.cancel_event.is_set():
            raise Cancelled()

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    @contextmanager
    def step(self, key: str, title: str) -> Iterator[None]:
        """A visible step of the operation. Its status is the worst notice emitted inside it."""
        self.check_cancel()
        previous, previous_worst = self._step, self._step_worst
        self._step, self._step_worst = key, StepStatus.OK
        start = time.monotonic()
        self.emit(StepStarted(key, title))
        status = StepStatus.OK
        try:
            yield
            status = self._step_worst
        except Cancelled:
            status = StepStatus.SKIPPED
            raise
        except Exception as exc:  # recorded here; the caller decides whether to go on
            status = StepStatus.ERROR
            self.error(str(exc) or exc.__class__.__name__)
            raise
        finally:
            elapsed = time.monotonic() - start
            self.report.steps.append({"key": key, "title": title, "status": str(status), "seconds": round(elapsed, 1)})
            self.emit(StepFinished(key, status, elapsed))
            self._step, self._step_worst = previous, previous_worst

    def notice(self, level: Level, text: str) -> None:
        self.emit(Notice(level, text, self._step))

    def info(self, text: str) -> None:
        self.notice(Level.INFO, text)

    def ok(self, text: str) -> None:
        self.notice(Level.OK, text)

    def warning(self, text: str) -> None:
        self.notice(Level.WARNING, text)

    def manual(self, text: str) -> None:
        self.notice(Level.MANUAL, text)

    def error(self, text: str) -> None:
        self.notice(Level.ERROR, text)

    def log(self, text: str) -> None:
        self.emit(LogLine(text))

    def progress(
        self, fraction: float | None, done: int = 0, total: int = 0, rate: float = 0.0, detail: str = ""
    ) -> None:
        self.emit(Progress(fraction, done, total, rate, detail))

    def payload(self, kind: str, data: Any) -> None:
        self.emit(Payload(kind, data))
