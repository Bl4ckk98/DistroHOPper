"""Following an operation while it runs, and reading its result."""

from __future__ import annotations

import time
from collections import deque

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from distrohopper.core import fmt
from distrohopper.core.events import (
    AuthRequested,
    Event,
    Level,
    LogLine,
    Notice,
    Progress,
    Report,
    StepFinished,
    StepStarted,
)
from distrohopper.core.i18n import _, ngettext
from distrohopper.gui import icons, theme
from distrohopper.gui.widgets.core import Banner, IconLabel, Spinner, button, label, panel, status_color

_LEVEL_ICON = {Level.OK: "ok", Level.WARNING: "warning", Level.MANUAL: "todo", Level.ERROR: "error", Level.INFO: "info"}


def _level_status(level: Level) -> str:
    return {Level.OK: "ok", Level.WARNING: "warning", Level.MANUAL: "manual", Level.ERROR: "error"}.get(level, "info")


class RunView(QWidget):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)

        left = panel()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(14, 14, 14, 14)
        ll.addWidget(label(_("Steps"), "section"))
        self.steps = QListWidget()
        self.steps.setFrameShape(QListWidget.Shape.NoFrame)
        self.steps.setStyleSheet("QListWidget { border: none; background: transparent; }")
        self.steps.setIconSize(QSize(18, 18))
        self.steps.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.steps.setWordWrap(True)
        self.steps.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.steps.setAccessibleName(_("Steps"))
        ll.addWidget(self.steps, 1)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(4, 0, 0, 0)
        rl.setSpacing(10)
        head = QHBoxLayout()
        self.spinner = Spinner(20)
        head.addWidget(self.spinner)
        self.current = label(_("Starting"), "section")
        head.addWidget(self.current, 1)
        self.elapsed = label("", "muted", wrap=False)
        head.addWidget(self.elapsed)
        rl.addLayout(head)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName(_("Progress"))
        rl.addWidget(self.bar)
        # What is happening now (the app being installed, the service being stopped)...
        self.activity = label("")
        self.activity.hide()
        rl.addWidget(self.activity)
        # ...and how far along: percentage, amount, speed, time left.
        self.detail = label("", "muted")
        rl.addWidget(self.detail)
        self.auth = Banner("caution", "")
        rl.addWidget(self.auth)
        rl.addWidget(label(_("Messages"), "section"))
        self.messages = QListWidget()
        self.messages.setWordWrap(True)
        self.messages.setIconSize(QSize(18, 18))
        self.messages.setAccessibleName(_("Messages"))
        rl.addWidget(self.messages, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 5)
        split.setSizes([300, 700])
        lay.addWidget(split, 1)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setProperty("role", "log")
        self.log.setMaximumBlockCount(20000)
        self.log.setMinimumHeight(160)
        self.log.hide()
        lay.addWidget(self.log)

        self._rows: dict[str, QListWidgetItem] = {}
        self._started = 0.0
        self._step_started = 0.0
        self._samples: deque[tuple[float, int]] = deque()  # (time, bytes done) of the last seconds, for the speed
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick)

    def toggle_log_button(self) -> QPushButton:
        b = button(_("Show the log"))
        b.setCheckable(True)

        def flip(on: bool) -> None:
            self.log.setVisible(on)
            b.setText(_("Hide the log") if on else _("Show the log"))

        b.toggled.connect(flip)
        return b

    def reset(self, title: str) -> None:
        self.steps.clear()
        self.messages.clear()
        self.log.clear()
        self._rows.clear()
        self.current.setText(title)
        self._set_activity("")
        self.detail.setText("")
        self.auth.set("caution", "")
        self.bar.setRange(0, 0)
        self.spinner.start()
        self._started = time.monotonic()
        self._clock.start(1000)
        self._tick()

    def _tick(self) -> None:
        if self._started:
            self.elapsed.setText(fmt.duration(time.monotonic() - self._started))

    def finish(self) -> None:
        self.spinner.stop()
        self._clock.stop()
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.auth.set("caution", "")

    def _set_activity(self, text: str) -> None:
        self.activity.setText(text)
        self.activity.setVisible(bool(text))

    def _progress_parts(self, ev: Progress) -> list[str]:
        """Percentage, amount, speed and time left; speed and time are worked out here when not given."""
        now = time.monotonic()
        parts = []
        if ev.fraction is not None:
            parts.append(f"{int(ev.fraction * 100)}%")
        if ev.total:
            parts.append(_("{done} of {total}").format(done=fmt.size(ev.done), total=fmt.size(ev.total)))
        elif ev.done:
            parts.append(fmt.size(ev.done))
        rate = ev.rate
        if ev.done:
            self._samples.append((now, ev.done))
            while len(self._samples) > 2 and now - self._samples[0][0] > 30:
                self._samples.popleft()
            first_t, first_done = self._samples[0]
            if not rate and now - first_t >= 3 and ev.done > first_done:
                rate = (ev.done - first_done) / (now - first_t)
        if rate:
            parts.append(fmt.rate(rate))
        left = None
        if ev.total and rate and ev.done < ev.total:
            left = (ev.total - ev.done) / rate
        elif ev.fraction and 0.02 <= ev.fraction < 1:
            spent = now - self._step_started
            if spent >= 20:
                left = spent * (1 - ev.fraction) / ev.fraction
        if left is not None and left >= 1:
            parts.append(_("about {time} left").format(time=fmt.duration(left)))
        return parts

    def on_event(self, ev: Event) -> None:
        t = theme.tokens()
        if isinstance(ev, StepStarted):
            row = QListWidgetItem(icons.icon("pending", t.accent, 18), ev.title)
            row.setData(Qt.ItemDataRole.UserRole, ev.key)
            self.steps.addItem(row)
            self.steps.scrollToItem(row)
            self._rows[ev.key] = row
            self.current.setText(ev.title)
            self.bar.setRange(0, 0)
            self._set_activity("")
            self.detail.setText("")
            self._step_started = time.monotonic()
            self._samples.clear()
            self.log.appendPlainText(f"\n==> {ev.title}")
        elif isinstance(ev, StepFinished):
            row = self._rows.get(ev.key)
            if row is not None:
                status = str(ev.status)
                row.setIcon(
                    icons.icon(
                        {"ok": "ok", "warning": "warning", "error": "error", "skipped": "skipped"}.get(status, "ok"),
                        status_color(status),
                        18,
                    )
                )
                if ev.seconds >= 1:
                    row.setToolTip(_("Took {time}").format(time=fmt.duration(ev.seconds)))
        elif isinstance(ev, Progress):
            if ev.fraction is None:
                self.bar.setRange(0, 0)
            else:
                self.bar.setRange(0, 1000)
                self.bar.setValue(int(ev.fraction * 1000))
            if ev.detail:
                self._set_activity(ev.detail)
            self.detail.setText(", ".join(self._progress_parts(ev)))
        elif isinstance(ev, Notice):
            self.log.appendPlainText(f"  [{ev.level}] {ev.text}")
            if ev.level == Level.INFO:
                self._set_activity(ev.text)
                return
            status = _level_status(ev.level)
            item = QListWidgetItem(icons.icon(_LEVEL_ICON[ev.level], status_color(status), 18), ev.text)
            self.messages.addItem(item)
            self.messages.scrollToBottom()
        elif isinstance(ev, AuthRequested):
            self.auth.set(
                "caution",
                _("The administrator password is needed for: {reason}. Type it in the window that opened.").format(
                    reason=ev.reason
                ),
            )
        elif isinstance(ev, LogLine):
            self.log.appendPlainText(ev.text)
            if self.auth.isVisible() and not ev.text.startswith("[admin]"):
                self.auth.set("caution", "")


class ResultView(QWidget):
    """The end of an operation: what happened, what to check, what to do by hand."""

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        head = QHBoxLayout()
        head.setSpacing(12)
        self.icon = IconLabel("ok", size=32)
        head.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        self.headline = label("", "title")
        self.subline = label("", "muted")
        col.addWidget(self.headline)
        col.addWidget(self.subline)
        head.addLayout(col, 1)
        lay.addLayout(head)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setIconSize(QSize(18, 18))
        self.list.setAccessibleName(_("Result"))
        lay.addWidget(self.list, 1)

    def show_outcome(self, status: str, report: Report, headline: str, subline: str) -> None:
        self.icon.set(
            {"ok": "ok", "warning": "warning", "error": "error", "cancelled": "skipped", "postponed": "schedule"}.get(
                status, "info"
            ),
            status_color(status),
        )
        self.headline.setText(headline)
        self.subline.setText(subline)
        self.list.clear()

        def section(title: str, notices, icon_name: str, status_key: str) -> None:
            if not notices:
                return
            head = QListWidgetItem(title)
            head.setFont(theme.font(13, QFont.Weight.DemiBold))
            head.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.list.addItem(head)
            for n in notices:
                self.list.addItem(QListWidgetItem(icons.icon(icon_name, status_color(status_key), 18), n.text))

        section(_("Something went wrong"), report.errors, "error", "error")
        section(_("To do by hand"), report.manual, "todo", "manual")
        section(_("To check"), report.warnings, "warning", "warning")
        section(
            ngettext("Done ({n})", "Done ({n})", len(report.done)).format(n=len(report.done)), report.done, "ok", "ok"
        )


def headline_for(kind: str, status: str, preview: bool = False) -> str:
    if status == "cancelled":
        return _("Stopped")
    if status == "postponed":
        return _("Postponed")
    if status == "error":
        return {
            "backup": _("The copy is not complete"),
            "restore": _("The restore is not complete"),
            "send": _("The transfer is not complete"),
            "receive": _("Nothing was received"),
        }.get(kind, _("Not completed"))
    if kind == "restore" and preview:
        return (
            _("This is what the restore would do")
            if status == "ok"
            else _("The restore would leave something to check")
        )
    titles = {
        ("backup", "ok"): _("The copy is complete"),
        ("backup", "warning"): _("The copy is complete, with something to check"),
        ("restore", "ok"): _("The restore is complete"),
        ("restore", "warning"): _("The restore is complete, with something to check"),
        ("send", "ok"): _("The system was sent"),
        ("send", "warning"): _("The system was sent, with something to check"),
        ("receive", "ok"): _("The copy was received"),
        ("receive", "warning"): _("The copy was received, with something to check"),
    }
    return titles.get((kind, status), _("Done"))
