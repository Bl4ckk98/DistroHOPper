"""Schedule: the saved jobs, how often they run, how many versions they keep."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from distrohopper import APP_NAME
from distrohopper.core import fmt
from distrohopper.core.i18n import _
from distrohopper.core.runner import Runner
from distrohopper.core.settings import Job
from distrohopper.gui.state import AppState
from distrohopper.gui.widgets.core import AdaptiveSplit, EmptyState, Page, button, label, panel

FREQ = (("off", "Only when I start it"), ("daily", "Every day"), ("weekly", "Every week"), ("monthly", "Every month"))


def frequency_text(value: str) -> str:
    return {
        "off": _("Only when I start it"),
        "daily": _("Every day"),
        "weekly": _("Every week"),
        "monthly": _("Every month"),
    }.get(value, value)


class SchedulePage(Page):
    def __init__(self, state: AppState, go):
        super().__init__(
            _("Schedule"),
            _(
                "Saved copies and how often they run. A scheduled copy waits for its disk or server to be "
                "reachable, then sends only what changed."
            ),
        )
        self.state = state
        self.go = go
        self.header.add_action(
            button(_("New copy"), lambda: go("backup", schedule="weekly"), role="primary", icon="plus")
        )
        row = AdaptiveSplit()
        self.split = row
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([_("Name"), _("Destination"), _("Repeat"), _("Last copy")])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAccessibleName(_("Saved copies"))
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.setMinimumSize(250, 130)
        row.addWidget(self.table)

        self.detail = panel()
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(20, 18, 20, 18)
        dl.setSpacing(10)
        self.d_title = label("", "section")
        dl.addWidget(self.d_title)
        self.d_target = label("", "mono", selectable=True)
        dl.addWidget(self.d_target)
        form = QFormLayout()
        form.setVerticalSpacing(8)
        self.freq = QComboBox()
        for value, _text in FREQ:
            self.freq.addItem(frequency_text(value), value)
        form.addRow(_("Repeat"), self.freq)
        self.secrets = QComboBox()
        self.secrets.addItem(_("Leave them out"), "skip")
        self.secrets.addItem(_("Include them"), "include")
        form.addRow(_("Keys in scheduled copies"), self.secrets)
        self.keep = {}
        for key, text in (
            ("daily", _("Daily versions to keep")),
            ("weekly", _("Weekly versions to keep")),
            ("monthly", _("Monthly versions to keep")),
        ):
            spin = QSpinBox()
            spin.setRange(0, 365)
            self.keep[key] = spin
            form.addRow(text, spin)
        dl.addLayout(form)
        self.d_note = label("", "caption")
        dl.addWidget(self.d_note)
        dl.addStretch(1)
        actions = QHBoxLayout()
        actions.addWidget(button(_("Delete"), self._delete, role="danger", icon="trash"))
        actions.addStretch(1)
        actions.addWidget(button(_("Change content"), self._edit))
        actions.addWidget(button(_("Run now"), self._run_now, icon="play"))
        actions.addWidget(button(_("Save"), self._save, role="primary"))
        dl.addLayout(actions)
        self.detail_scroll = row.add_detail(self.detail)
        self.empty = EmptyState(
            "schedule",
            _("No saved copy yet"),
            _(
                "Make a copy and keep 'Save these choices as a job' on: it appears here, and it can run "
                "every day, week or month."
            ),
            button(_("Make the first copy"), lambda: go("backup"), role="primary"),
        )
        self.body.addWidget(row, 1)
        self.body.addWidget(self.empty, 1)
        self.jobs: list[Job] = []
        state.jobs_changed.connect(self.refresh)
        state.history_changed.connect(self.refresh)

    def entered(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.jobs = self.state.jobs.all()
        has = bool(self.jobs)
        self.split.setVisible(has)
        self.table.setVisible(has)
        self.detail.setVisible(has)
        self.empty.setVisible(not has)
        self.table.setRowCount(len(self.jobs))
        for r, job in enumerate(self.jobs):
            values = [
                job.name,
                job.target,
                frequency_text(job.schedule),
                fmt.when(job.last_run) if job.last_run else _("never"),
            ]
            for c, v in enumerate(values):
                item = QTableWidgetItem(v)
                item.setData(Qt.ItemDataRole.UserRole, job.id)
                self.table.setItem(r, c, item)
        if has and not self.table.selectedItems():
            self.table.selectRow(0)
        self._selected()

    def _job(self) -> Job | None:
        items = self.table.selectedItems()
        if not items:
            return None
        job_id = items[0].data(Qt.ItemDataRole.UserRole)
        return next((j for j in self.jobs if j.id == job_id), None)

    def _selected(self) -> None:
        job = self._job()
        if job is None:
            return
        self.d_title.setText(job.name)
        self.d_target.setText(job.target)
        self.freq.setCurrentIndex(max(0, self.freq.findData(job.schedule)))
        self.secrets.setCurrentIndex(max(0, self.secrets.findData(job.secrets_in_scheduled)))
        for key, spin in self.keep.items():
            spin.setValue(getattr(job.retention, key))
        restic = job.backend == "restic"
        for spin in self.keep.values():
            spin.setEnabled(restic or job.backend == "auto")
        status = {
            "ok": _("completed"),
            "warning": _("completed, with something to check"),
            "error": _("not completed"),
            "postponed": _("postponed: the destination was not reachable"),
        }.get(job.last_status, job.last_status)
        self.d_note.setText(
            _("Last copy: {when}, {status}.").format(when=fmt.when(job.last_run), status=status)
            if job.last_run
            else _("This job has not run yet.")
        )

    def _save(self) -> None:
        from distrohopper.engine import schedule

        job = self._job()
        if job is None:
            return
        job.schedule = self.freq.currentData()
        job.secrets_in_scheduled = self.secrets.currentData()
        for key, spin in self.keep.items():
            setattr(job.retention, key, spin.value())
        self.state.jobs.save(job)
        runner = Runner()
        if job.schedule != "off":
            if not schedule.enable(self.state.paths, runner, job):
                QMessageBox.warning(
                    self, APP_NAME, _("The systemd timer could not be turned on. See the log for details.")
                )
        else:
            schedule.disable(self.state.paths, runner, job)
        self.state.jobs_changed.emit()

    def _run_now(self) -> None:
        from distrohopper.engine import schedule

        job = self._job()
        if job:
            schedule.write_units(self.state.paths, job)
            runner = Runner()
            runner.run(["systemctl", "--user", "daemon-reload"])
            if schedule.run_now(runner, job):
                self.d_note.setText(_("The copy started in the background: a notification arrives when it ends."))
            else:
                self.d_note.setText(_("The copy could not be started. Check the user systemd session."))

    def _edit(self) -> None:
        job = self._job()
        if job:
            self.go("backup", job=job)

    def _delete(self) -> None:
        from distrohopper.core.keyring import PasswordStore, ssh_key
        from distrohopper.engine import schedule

        job = self._job()
        if job is None:
            return
        if (
            QMessageBox.question(
                self,
                APP_NAME,
                _("Delete the job {name}? The copy on the destination stays where it is.").format(name=job.name),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        runner = Runner()
        schedule.disable(self.state.paths, runner, job)
        store = PasswordStore(self.state.paths, runner)
        store.delete(job.id)
        store.delete(ssh_key(job.id))
        self.state.jobs.delete(job.id)
        self.state.jobs_changed.emit()
