"""Restore: pick a copy, unlock it, choose, preview, restore."""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from distrohopper import APP_NAME
from distrohopper.core import fmt
from distrohopper.core.events import Payload, Report
from distrohopper.core.i18n import _
from distrohopper.core.model import Inventory, Plan
from distrohopper.gui import theme
from distrohopper.gui.state import AppState
from distrohopper.gui.widgets.core import Banner, CapacityBar, Page, Route, Spinner, button, label, panel
from distrohopper.gui.widgets.places import CopyPicker
from distrohopper.gui.widgets.runview import ResultView, RunView, headline_for
from distrohopper.gui.widgets.selection import SelectionView
from distrohopper.storage import FoundCopy


class RestorePage(Page):
    STEPS = ("source", "unlock", "choose", "review", "run", "done")

    def __init__(self, state: AppState, go):
        super().__init__(
            _("Restore"), _("Bring a copy back on this computer: programs, settings, browsers, keys and files.")
        )
        self.state = state
        self.go = go
        self.found: FoundCopy | None = None
        self.reader: Any = None
        self.password = ""
        self.inventory: Inventory | None = None
        self.preview = False
        self.outcome: Any = None
        self.task = None
        self.verifying = False
        self.route = Route([_("Copy"), _("Unlock"), _("Choose"), _("Review"), _("Restore")])
        self.body.addWidget(self.route)
        self.stack = QStackedWidget()
        self.body.addWidget(self.stack, 1)

        self.picker = CopyPicker(state)
        self.picker.chosen.connect(self._chosen)
        self.stack.addWidget(self.picker)

        unlock = QWidget()
        ul = QVBoxLayout(unlock)
        ul.setContentsMargins(0, 0, 0, 0)
        ul.setSpacing(12)
        self.unlock_title = label("", "section")
        ul.addWidget(self.unlock_title)
        self.unlock_text = label("", "muted")
        self.unlock_text.setMaximumWidth(620)
        ul.addWidget(self.unlock_text)
        row = QHBoxLayout()
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.pw.setMaximumWidth(380)
        self.pw.setAccessibleName(_("Password of the copy"))
        self.pw.returnPressed.connect(self.next)
        row.addWidget(self.pw)
        self.unlock_spin = Spinner(18)
        self.unlock_spin.hide()
        row.addWidget(self.unlock_spin)
        row.addStretch(1)
        ul.addLayout(row)
        self.unlock_state = label("", "error")
        ul.addWidget(self.unlock_state)
        self.skip_btn = button(_("Continue without the password"), self._skip_password, role="link")
        self.skip_btn.setToolTip(_("Keys, saved passwords and network data will not be restored."))
        ul.addWidget(self.skip_btn, 0, Qt.AlignmentFlag.AlignLeft)
        ul.addStretch(1)
        self.stack.addWidget(unlock)

        choose = QWidget()
        cl = QVBoxLayout(choose)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)
        version_row = QHBoxLayout()
        version_row.addWidget(label(_("Version to restore")))
        self.versions = QComboBox()
        self.versions.setAccessibleName(_("Version to restore"))
        self.versions.currentIndexChanged.connect(self._version_changed)
        version_row.addWidget(self.versions, 1)
        cl.addLayout(version_row)
        self.notice = Banner("info", "")
        cl.addWidget(self.notice)
        row = QHBoxLayout()
        self.loading = Spinner(16)
        row.addWidget(self.loading)
        self.loading_text = label(
            _("Comparing the copy with this system: checking which programs exist here takes a minute."), "muted"
        )
        row.addWidget(self.loading_text, 1)
        cl.addLayout(row)
        self.selection = SelectionView()
        self.selection.changed.connect(self._update_capacity)
        self.selection.reset.connect(lambda: self.state.choices.forget("restore"))
        cl.addWidget(self.selection, 1)
        self.capacity = CapacityBar()
        cl.addWidget(self.capacity)
        self.stack.addWidget(choose)

        review = QWidget()
        rl = QHBoxLayout(review)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(16)
        summary = panel()
        sl = QVBoxLayout(summary)
        sl.setContentsMargins(20, 18, 20, 18)
        sl.addWidget(label(_("What will be restored"), "caption"))
        self.review_text = label("")
        self.review_text.setTextFormat(Qt.TextFormat.RichText)
        sl.addWidget(self.review_text)
        sl.addStretch(1)
        rl.addWidget(summary, 3)
        safety = panel()
        fl = QVBoxLayout(safety)
        fl.setContentsMargins(20, 18, 20, 18)
        fl.setSpacing(10)
        fl.addWidget(label(_("Before you start"), "caption"))
        self.safety_text = label("")
        fl.addWidget(self.safety_text)
        self.closed_apps = QCheckBox(_("I closed the programs whose data is being restored"))
        fl.addWidget(self.closed_apps)
        fl.addStretch(1)
        rl.addWidget(safety, 2)
        self.stack.addWidget(review)

        self.runview = RunView()
        self.stack.addWidget(self.runview)
        self.result = ResultView()
        self.stack.addWidget(self.result)

        self.back_btn = button(_("Back"), self.back)
        self.bar.addWidget(self.back_btn)
        self.log_btn = self.runview.toggle_log_button()
        self.bar.addWidget(self.log_btn)
        self.bar.addStretch(1)
        self.status = label("", "muted", wrap=False)
        self.bar.addWidget(self.status)
        self.preview_btn = button(_("Preview"), lambda: self._start(preview=True), icon="eye")
        self.preview_btn.setToolTip(_("Shows what the restore would do, without changing anything"))
        self.bar.addWidget(self.preview_btn)
        self.verify_btn = button(_("Verify the copy"), self._verify, icon="check")
        self.bar.addWidget(self.verify_btn)
        self.reboot_btn = button(_("Restart now"), self._reboot, icon="refresh")
        self.bar.addWidget(self.reboot_btn)
        self.next_btn = button(_("Continue"), self.next, role="primary")
        self.bar.addWidget(self.next_btn)
        self.step = "source"
        self._show("source")

    def busy(self) -> bool:
        return self.step == "run"

    def entered(self) -> None:
        if self.step == "source":
            self.picker.refresh()

    def start_with(self, copy: FoundCopy | None = None) -> None:
        """Open the flow on a given copy (for example one just received over the network)."""
        self._show("source")
        if copy is not None:
            self.picker.add_and_select(copy)

    # ------------------------------------------------------------ navigation

    def _show(self, step: str) -> None:
        if getattr(self, "step", "") == "choose" and step != "choose" and self.inventory is not None:
            # Leaving the choices, forward or back: the next restore starts from them.
            self.state.choices.save("restore", self.selection.plan("restore"))
        self.step = step
        i = self.STEPS.index(step)
        self.stack.setCurrentIndex(i)
        self.route.set_current(min(i, 4))
        self.back_btn.setVisible(step in ("unlock", "choose", "review") or (step == "done" and self.preview))
        self.log_btn.setVisible(step in ("run", "done"))
        self.preview_btn.setVisible(step == "review")
        self.verify_btn.setVisible(step == "choose")
        self.verify_btn.setEnabled(self.inventory is not None)
        self.reboot_btn.setVisible(
            step == "done" and not self.preview and bool(self.outcome) and self.outcome.report.reboot_recommended
        )
        self.status.setText("")
        texts = {
            "source": _("Continue"),
            "unlock": _("Unlock"),
            "choose": _("Continue"),
            "review": _("Restore"),
            "run": _("Stop"),
            "done": _("Restore now") if self.preview and self.outcome and self.outcome.status != "error" else _("Done"),
        }
        self.next_btn.setText(texts[step])
        self.next_btn.setProperty("role", "danger" if step == "run" else "primary")
        theme.repolish(self.next_btn)
        self.next_btn.setEnabled(True)
        if step == "source":
            self.next_btn.setEnabled(self.found is not None and self.found.backend != "legacy")
        elif step == "unlock":
            self.pw.setFocus()
        elif step == "choose":
            self._update_capacity()
        elif step == "review":
            self._enter_review()

    def back(self) -> None:
        if self.step == "done" and self.preview:
            self._show("review")
            return
        order = ["source", "unlock", "choose", "review"]
        prev = order[max(0, order.index(self.step) - 1)]
        if prev == "unlock" and not self._needs_unlock():
            prev = "source"
        self._show(prev)

    def next(self) -> None:
        if not self.next_btn.isEnabled():
            return
        if self.step == "source":
            self.inventory = None
            if self._needs_unlock():
                self._enter_unlock()
                self._show("unlock")
            else:
                self._open("")
        elif self.step == "unlock":
            self._open(self.pw.text())
        elif self.step == "choose":
            self._show("review")
        elif self.step == "review":
            self._start(preview=False)
        elif self.step == "run":
            if self.task:
                self.task.cancel()
                self.next_btn.setEnabled(False)
                self.status.setText(_("Stopping..."))
        elif self.step == "done":
            if self.preview and self.outcome and self.outcome.status != "error":
                self._start(preview=False)
            else:
                self.found = None
                self.reader = None
                self.outcome = None
                self._show("source")
                self.go("overview")

    # ------------------------------------------------------------ copy and password

    def _chosen(self, found: FoundCopy | None) -> None:
        self.found = found
        if self.step == "source":
            self.next_btn.setEnabled(found is not None and found.backend != "legacy")

    def _needs_unlock(self) -> bool:
        return bool(self.found and self.found.encrypted)

    def _enter_unlock(self) -> None:
        self.pw.clear()
        self.unlock_state.setText("")
        if self.found and self.found.backend == "restic":
            self.unlock_title.setText(_("This copy is encrypted"))
            self.unlock_text.setText(
                _(
                    "Type the password chosen when the copy was made. Everything in this repository is "
                    "encrypted with it."
                )
            )
            self.skip_btn.hide()
        else:
            self.unlock_title.setText(_("Keys and passwords are encrypted"))
            self.unlock_text.setText(
                _(
                    "Type the password chosen when the copy was made. Without it, everything else can still "
                    "be restored, but not keys, saved passwords and network data."
                )
            )
            self.skip_btn.show()

    def _skip_password(self) -> None:
        if self.next_btn.isEnabled():
            self._open("")

    def _open(self, password: str) -> None:
        from distrohopper.engine import runs

        found = self.found
        if found is None:
            return
        self.unlock_spin.start()
        self.unlock_state.setText("")
        self.next_btn.setEnabled(False)
        self.skip_btn.setEnabled(False)

        def work(events):
            ctx = self.state.context(events, dry_run=True)
            try:
                reader = runs.open_copy(ctx, found, password)
                return reader, reader.versions()
            finally:
                ctx.close()

        def done(result) -> None:
            reader, versions = result
            self.unlock_spin.stop()
            self.skip_btn.setEnabled(True)
            self.reader = reader
            self.password = password
            self.versions.blockSignals(True)
            self.versions.clear()
            for version in versions:
                self.versions.addItem(fmt.date_time(version.time), version.id)
            if not versions:
                self.versions.addItem(_("Current copy"), "")
            self.versions.blockSignals(False)
            self.versions.setEnabled(bool(versions))
            self._load_inventory()
            self._show("choose")

        def failed(err: str) -> None:
            self.unlock_spin.stop()
            self.skip_btn.setEnabled(True)
            self.next_btn.setEnabled(True)
            if self.step != "unlock":
                self._enter_unlock()
                self._show("unlock")
            self.unlock_state.setText(err)
            self.pw.selectAll()

        self.task = self.state.tasks.start(work, done, failed)

    # ------------------------------------------------------------ choose

    def _version_changed(self, index: int) -> None:
        version_id = self.versions.itemData(index)
        if not version_id or self.reader is None:
            return
        self.inventory = None
        self.next_btn.setEnabled(False)
        self.versions.setEnabled(False)

        def work(events):
            ctx = self.state.context(events, dry_run=True)
            try:
                ctx.bind_reader(self.reader)
                self.reader.select_version(version_id)
                self.reader.load(self.reader.staging)
            finally:
                ctx.close()

        def done(_result) -> None:
            self.versions.setEnabled(True)
            self._load_inventory()

        self.state.tasks.start(work, done, self._failed)

    def _load_inventory(self) -> None:
        from distrohopper.engine import runs

        self.selection.clear()
        self.notice.set("info", "")
        self.loading.start()
        self.loading_text.show()
        reader, password = self.reader, self.password
        previous = self.state.choices.load("restore")

        def work(events):
            ctx = self.state.context(events, dry_run=True)
            ctx.state["password"] = password
            try:
                return runs.restore_inventory(ctx, reader, on_section=lambda s: events.payload("section", s))
            finally:
                ctx.close()

        def on_event(ev) -> None:
            if isinstance(ev, Payload) and ev.kind == "section":
                plan = Plan.from_inventory(Inventory("restore", sections=[ev.data]), previous) if previous else None
                self.selection.add_section(ev.data, plan)

        def done(inv: Inventory) -> None:
            self.inventory = inv
            self.loading.stop()
            self.loading_text.hide()
            self.notice.set("info", " ".join(inv.notices))
            self._update_capacity()
            self.verify_btn.setEnabled(True)

        def failed(err: str) -> None:
            self.loading.stop()
            self.loading_text.setText(_("The copy could not be compared with this system: {error}").format(error=err))

        self.task = self.state.tasks.start(work, done, failed, on_event)
        self.next_btn.setEnabled(False)

    def _update_capacity(self) -> None:
        if self.step != "choose":
            return
        n, size = self.selection.selected()
        from distrohopper.system.disks import free_space

        home = self.state.system.home if self.state.system else "/"
        self.capacity.set(size, free_space(home)[0], _("in the home"))
        self.next_btn.setEnabled(self.inventory is not None and n > 0 and not self.capacity.overflow)
        self.status.setText(self.selection.summary())

    # ------------------------------------------------------------ review and run

    def _enter_review(self) -> None:
        plan = self.selection.plan("restore")
        src = self.reader.manifest.get("source", {}) if self.reader else {}
        lines = [
            f"<p><b>{_('From')}</b><br>{html.escape(src.get('host', '?'))}, {html.escape(src.get('distro_name', '?'))}, "
            f"{fmt.date_time(self.reader.manifest.get('updated') if self.reader else 0)}</p>"
        ]
        here = self.state.system.distro_name if self.state.system else ""
        lines.append(f"<p><b>{_('To')}</b><br>{html.escape(here)}</p>")
        rows = []
        for section in self.inventory.sections if self.inventory else []:
            items = plan.items(section.id)
            if items:
                rows.append(f"{html.escape(section.title)}: {len(items)}")
        lines.append(f"<p><b>{_('Sections')}</b><br>" + "<br>".join(rows) + "</p>")
        self.review_text.setText("".join(lines))
        notes = [_("Files that get replaced are kept, and the restore can be undone from History.")]
        if plan.has_category("config") and self.state.system and self.state.system.is_kde:
            notes.append(_("The Plasma panel closes while the settings are copied; restart at the end."))
        if any(plan.has_category(c) for c in ("programs", "flatpakapps", "network", "system")):
            notes.append(_("The administrator password is asked once, when the first change to the system is needed."))
        self.safety_text.setText("\n\n".join(notes))
        self.closed_apps.setChecked(False)
        self.closed_apps.setVisible(any(plan.has_category(c) for c in ("config", "flatpak", "games", "secrets")))

    def _start(self, preview: bool) -> None:
        from distrohopper.engine import runs

        if not preview and self.closed_apps.isVisible() and not self.closed_apps.isChecked() and self.step == "review":
            answer = QMessageBox.question(
                self,
                APP_NAME,
                _(
                    "Programs that are open may overwrite what is restored when they close. "
                    "Restore anyway? Flatpak apps and Steam are closed automatically."
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        plan = self.selection.plan("restore")
        self.preview = preview
        self.verifying = False
        reader, password = self.reader, self.password
        self._show("run")
        self.runview.reset(_("Preview of the restore") if preview else _("Restoring"))

        def work(events):
            ctx = self.state.context(events, dry_run=preview)
            ctx.state["password"] = password
            try:
                return runs.run_restore(ctx, reader, plan)
            finally:
                ctx.close()

        self.task = self.state.tasks.start(work, self._finished, self._failed, self.runview.on_event)

    def _verify(self) -> None:
        from distrohopper.engine import runs

        self.preview = False
        self.verifying = True
        self._show("run")
        self.runview.reset(_("Checking the copy"))

        def work(events):
            ctx = self.state.context(events)
            try:
                ctx.bind_reader(self.reader)
                return runs.verify_copy(ctx, self.reader)
            finally:
                ctx.close()

        self.task = self.state.tasks.start(work, self._finished, self._failed, self.runview.on_event)

    def _finished(self, outcome) -> None:
        self.runview.finish()
        self.outcome = outcome
        self._show("done")
        if self.preview:
            sub = _("Nothing was changed. Restore now, or go back to change the choices.")
        elif outcome.status in ("ok", "warning"):
            sub = (
                _("Replaced files are in {path}.").format(path=outcome.details.get("replaced", ""))
                if outcome.details.get("replaced")
                else ""
            )
        else:
            sub = outcome.message
        title = _("Copy checked") if self.verifying else headline_for("restore", outcome.status, self.preview)
        self.result.show_outcome(outcome.status, outcome.report, title, sub)
        self.state.history_changed.emit()

    def _failed(self, err: str) -> None:
        self.runview.finish()
        self.outcome = None
        self._show("done")
        self.result.show_outcome("error", Report(), headline_for("restore", "error"), err)

    def _reboot(self) -> None:
        import subprocess

        if (
            QMessageBox.question(self, APP_NAME, _("Restart the computer now? Save your work in other programs first."))
            == QMessageBox.StandardButton.Yes
        ):
            subprocess.Popen(["systemctl", "reboot"])
