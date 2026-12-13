"""Servers: computers reachable by SSH, saved once after a check and picked when copying or restoring."""

from __future__ import annotations

import html
import time

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QVBoxLayout,
)

from distrohopper import APP_NAME
from distrohopper.core import fmt
from distrohopper.core.hosts import Host
from distrohopper.core.i18n import _
from distrohopper.gui import icons, theme
from distrohopper.gui.state import AppState
from distrohopper.gui.widgets.core import AdaptiveSplit, Page, Spinner, button, label, panel
from distrohopper.gui.widgets.places import SshFields
from distrohopper.storage.target import ServerCheck, Target, check_server

ROLE = Qt.ItemDataRole.UserRole


def _address(target: Target) -> str:
    return Target(target.path, target.host, target.user).display


class ServersPage(Page):
    def __init__(self, state: AppState, go):
        super().__init__(
            _("Servers"),
            _(
                "Computers reachable by SSH where copies can go. A server is saved after a check; then pick it "
                "when you make or restore a copy."
            ),
        )
        self.state = state
        self.go = go
        self.host: Host | None = None  # the saved server on show, None for a new one
        self.passed: tuple | None = None  # the address, port and password that passed the last check
        self.loaded: tuple | None = None  # the same, as saved
        self.result: ServerCheck | None = None
        self.header.add_action(button(_("New server"), self._new, role="primary", icon="plus"))

        split = AdaptiveSplit()
        self.list = QListWidget()
        self.list.setAccessibleName(_("Saved servers"))
        self.list.setMinimumSize(250, 130)
        self.list.setIconSize(QSize(22, 22))
        self.list.setSpacing(2)
        self.list.setWordWrap(True)
        self.list.currentItemChanged.connect(self._picked)
        split.addWidget(self.list)

        detail = panel()
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(20, 18, 20, 18)
        dl.setSpacing(10)
        self.d_title = label("", "section")
        dl.addWidget(self.d_title)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText(_("For example: NAS, office server"))
        form.addRow(_("Name"), self.name)
        dl.addLayout(form)
        self.ssh = SshFields(_("user@server:/folder/for/copies"), _("Check"), "network")
        self.ssh.submitted.connect(self._check)
        dl.addWidget(self.ssh)
        row = QHBoxLayout()
        self.spin = Spinner(16)
        self.spin.hide()
        row.addWidget(self.spin, 0, Qt.AlignmentFlag.AlignTop)
        self.result_text = label("")
        self.result_text.setTextFormat(Qt.TextFormat.RichText)
        row.addWidget(self.result_text, 1)
        dl.addLayout(row)
        self.note = label("", "caption")
        dl.addWidget(self.note)
        dl.addStretch(1)
        actions = QHBoxLayout()
        self.delete_btn = button(_("Delete"), self._delete, role="danger", icon="trash")
        actions.addWidget(self.delete_btn)
        actions.addStretch(1)
        self.save_btn = button(_("Save"), self._save, role="primary")
        actions.addWidget(self.save_btn)
        dl.addLayout(actions)
        split.add_detail(detail)
        split.setStretchFactor(0, 2)  # the form needs room for the address
        split.setStretchFactor(1, 3)
        self.body.addWidget(split, 1)

        for field in (self.name, self.ssh.address, self.ssh.password):
            field.textChanged.connect(self._edited)
        self.ssh.port.valueChanged.connect(self._edited)
        state.hosts_changed.connect(self.refresh)
        self.refresh()
        self._new()

    def entered(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        keep = self.host.id if self.host else ""
        self.list.blockSignals(True)
        self.list.clear()
        for h in self.state.hosts.all():
            target = Target.parse(h.address)
            port = f" · {_('port')} {target.port}" if target.port else ""
            item = QListWidgetItem(icons.icon("server", theme.tokens().ink, 22), f"{h.name}\n{_address(target)}{port}")
            item.setData(ROLE, h.id)
            self.list.addItem(item)
            if h.id == keep:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)

    def _values(self) -> tuple:
        return (self.ssh.address.text().strip(), self.ssh.port.value(), self.ssh.password.text())

    def _new(self) -> None:
        self.host = None
        self.list.clearSelection()
        self.d_title.setText(_("New server"))
        self.name.clear()
        self.ssh.address.clear()
        self.ssh.port.setValue(22)
        self.ssh.password.clear()
        self.passed = self.loaded = None
        self.result = None
        self._show_result()
        self._edited()

    def _picked(self, item: QListWidgetItem | None, _prev=None) -> None:
        host = self.state.hosts.get(item.data(ROLE)) if item is not None else None
        if host is None:
            return
        from distrohopper.core.keyring import PasswordStore, host_key
        from distrohopper.core.runner import Runner

        self.host = host
        target = Target.parse(host.address)
        self.d_title.setText(host.name)
        self.name.setText(host.name)
        self.ssh.address.setText(_address(target))
        self.ssh.port.setValue(target.port or 22)
        self.ssh.password.clear()
        self.passed = None
        self.loaded = self._values()
        self.result = ServerCheck("ok", host.rsync, host.sftp)
        self._show_result(target, host.checked)
        self._edited()
        if host.password:
            state = self.state

            def done(password: str) -> None:
                if self.host is host:
                    self.ssh.password.setText(password)
                    self.loaded = self._values()
                    self._edited()

            state.tasks.start(lambda _e: PasswordStore(state.paths, Runner()).get(host_key(host.id)) or "", done)

    def _edited(self) -> None:
        values = self._values()
        ready = values in (self.passed, self.loaded) and bool(values[0])
        self.save_btn.setEnabled(ready and bool(self.name.text().strip()))
        self.delete_btn.setEnabled(self.host is not None)
        if not values[0]:
            self.note.setText("")
        elif not ready:
            self.note.setText(_("Check the server to save it: it is saved only when everything is in place."))
        elif not self.name.text().strip():
            self.note.setText(_("Give it a name to save it."))
        else:
            self.note.setText("")

    # ------------------------------------------------------------ check

    def _check(self) -> None:
        from distrohopper.core.runner import Runner
        from distrohopper.storage.restic_bin import find as find_restic

        try:
            target = self.ssh.target()
        except ValueError:
            self.result_text.setText(html.escape(_("Write the address as user@server:/folder")))
            return
        values = self._values()
        paths = self.state.paths
        self.spin.show()
        self.spin.start()
        self.result_text.setText(html.escape(_("Checking {host}...").format(host=target.host)))

        def work(_e):
            runner = Runner()
            return check_server(runner, target), bool(find_restic(runner, paths))

        def done(result) -> None:
            check, restic_here = result
            self.spin.stop()
            self.spin.hide()
            self.result = check
            self.passed = values if check.ok else None
            self._show_result(target, time.time() if check.ok else 0, restic_here)
            self._edited()

        def failed(err: str) -> None:
            self.spin.stop()
            self.spin.hide()
            self.result_text.setText(html.escape(err))

        self.state.tasks.start(work, done, failed)

    def _show_result(self, target: Target | None = None, checked: float = 0, restic_here: bool | None = None) -> None:
        from distrohopper.engine.runs import ssh_problem

        r = self.result
        if r is None or target is None:
            self.result_text.setText("")
            return
        t = theme.tokens()

        def line(ok: bool, text: str, fix: str = "") -> str:
            mark, color = ("✓", t.done) if ok else ("✗", t.stop)
            out = f'<span style="color:{color}">{mark}</span> {html.escape(text)}'
            if fix and not ok:
                out += f'<br><span style="color:{t.muted}">{html.escape(fix)}</span>'
            return out

        login = r.login == "ok"
        rows = [line(login, _("Login, and the folder can be written"), "" if login else ssh_problem(r.login, target))]
        if login:
            rows.append(
                line(
                    r.rsync,
                    _("rsync on the server, for mirror copies"),
                    _(
                        "Install rsync on the server: sudo pacman -S rsync, sudo apt install rsync or sudo dnf install rsync."
                    ),
                )
            )
            rows.append(
                line(
                    r.sftp,
                    _("SFTP on the server, for restic copies"),
                    _("Turn on SFTP in the SSH server of that computer (the Subsystem sftp line of sshd_config)."),
                )
            )
        if restic_here is not None:
            rows.append(
                line(
                    restic_here,
                    _("restic on this computer (it runs here, not on the server)"),
                    _("Download it from the settings to make restic copies."),
                )
            )
        if checked and r.ok:
            rows.append(html.escape(_("Checked {when}.").format(when=fmt.when(checked))))
        self.result_text.setText("<br>".join(rows))

    # ------------------------------------------------------------ save

    def _save(self) -> None:
        from distrohopper.core.keyring import PasswordStore, host_key
        from distrohopper.core.runner import Runner

        name = self.name.text().strip()
        target = self.ssh.target()
        password = self.ssh.password.text()
        fresh = self.passed == self._values() and self.result is not None
        old = self.host
        host = Host(
            id=old.id if old else Host.new_id(name),
            name=name,
            address=str(target),
            password=bool(password),
            checked=time.time() if fresh else old.checked if old else 0,
            rsync=self.result.rsync if self.result else False,
            sftp=self.result.sftp if self.result else False,
        )
        state = self.state

        def work(_e) -> Host:
            store = PasswordStore(state.paths, Runner())
            if password:
                store.set(host_key(host.id), password, f"{APP_NAME}: {name} (SSH)")
            else:
                store.delete(host_key(host.id))
            state.hosts.save(host)
            return host

        def done(saved: Host) -> None:
            self.host = saved
            self.d_title.setText(saved.name)
            self.loaded = self._values()
            state.hosts_changed.emit()
            self._edited()
            self.note.setText(_("Saved: choose it under Saved servers when you make or restore a copy."))

        def failed(_err: str) -> None:
            self.note.setText(
                _(
                    "The password could not be saved in the keyring: unlock the keyring and try again, or use an SSH key."
                )
            )

        state.tasks.start(work, done, failed)

    def _delete(self) -> None:
        from distrohopper.core.keyring import PasswordStore, host_key
        from distrohopper.core.runner import Runner

        host = self.host
        if host is None:
            return
        if (
            QMessageBox.question(
                self,
                APP_NAME,
                _("Delete the server {name}? The copies on it stay where they are.").format(name=host.name),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        PasswordStore(self.state.paths, Runner()).delete(host_key(host.id))
        self.state.hosts.delete(host.id)
        self.state.hosts_changed.emit()
        self._new()
