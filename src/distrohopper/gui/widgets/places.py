"""Choosing where a copy goes (disks, folders, SSH servers) and which copy to restore."""

from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from distrohopper.core import fmt
from distrohopper.core.i18n import _
from distrohopper.gui import icons, theme
from distrohopper.gui.state import AppState
from distrohopper.gui.widgets.core import Spinner, button, label
from distrohopper.storage import FoundCopy
from distrohopper.storage.target import Target
from distrohopper.system.disks import Disk

ROLE = Qt.ItemDataRole.UserRole


def _two_lines(title: str, detail: str) -> str:
    return f"{title}\n{detail}"


class DestinationPicker(QWidget):
    """Mounted disks, any folder, or an SSH address."""

    chosen = Signal(object)  # Target or None

    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label(_("Disks connected to this computer"), "section"), 1)
        self.spinner = Spinner(16)
        self.spinner.hide()
        head.addWidget(self.spinner)
        head.addWidget(button(_("Refresh"), self.refresh, icon="refresh"))
        head.addWidget(button(_("Another folder..."), self.pick_folder, icon="folder"))
        lay.addLayout(head)
        self.list = QListWidget()
        self.list.setIconSize(QSize(22, 22))
        self.list.setSpacing(2)
        self.list.setAccessibleName(_("Destinations"))
        self.list.currentItemChanged.connect(self._picked)
        lay.addWidget(self.list, 1)
        lay.addSpacing(6)
        lay.addWidget(label(_("Or a computer reachable by SSH (a NAS, a server)"), "section"))
        row = QHBoxLayout()
        self.ssh = QLineEdit()
        self.ssh.setPlaceholderText(_("user@server:/folder/for/copies"))
        self.ssh.setAccessibleName(_("SSH address"))
        self.ssh.returnPressed.connect(self.check_ssh)
        row.addWidget(self.ssh, 1)
        row.addWidget(button(_("Check the connection"), self.check_ssh, icon="network"))
        lay.addLayout(row)
        self.ssh_state = label("", "caption")
        lay.addWidget(self.ssh_state)
        self.target: Target | None = None

    def refresh(self) -> None:
        from distrohopper.core.runner import Runner
        from distrohopper.system.disks import list_disks

        self.spinner.start()
        home = self.state.system.home if self.state.system else os.path.expanduser("~")

        def work(_e):
            return list_disks(Runner(), home)

        def done(disks: list[Disk]) -> None:
            self.spinner.stop()
            previous = self.target
            self.list.blockSignals(True)
            self.list.clear()
            for d in disks:
                self._add_disk(d)
            for job in self.state.jobs.all():
                if not job.target.startswith("ssh://") and os.path.isdir(job.target) and not self._has(job.target):
                    self._add_folder(job.target, _("Used by the job {name}").format(name=job.name))
            if self.list.count() == 0:
                item = QListWidgetItem(_("No other disk is connected. Connect one, or choose a folder or a server."))
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                self.list.addItem(item)
            self.list.blockSignals(False)
            if previous and not previous.remote:
                if not self._has(previous.path) and os.path.isdir(previous.path):
                    self._add_folder(previous.path, _("Selected folder"))
                self._select_path(previous.path)
            elif previous:
                self.target = previous
                self.chosen.emit(previous)

        def failed(err: str) -> None:
            self.spinner.stop()
            self.ssh_state.setText(err)

        self.state.tasks.start(work, done, failed)

    def _has(self, path: str) -> bool:
        return any((self.list.item(i).data(ROLE) or (None,))[0] == path for i in range(self.list.count()))

    def _select_path(self, path: str) -> None:
        for i in range(self.list.count()):
            data = self.list.item(i).data(ROLE)
            if data and data[0] == path:
                self.list.setCurrentRow(i)

    def _add_disk(self, d: Disk) -> None:
        t = theme.tokens()
        detail = _("{fs}, {free} free of {size}").format(fs=d.fstype, free=fmt.size(d.free), size=fmt.size(d.size))
        if d.fat:
            detail += "  " + _("FAT32 cannot hold files over 4 GB: not usable")
        elif not d.posix:
            detail += "  " + _("Not a Linux file system: an encrypted repository is used")
        if d.same_disk_as_home:
            detail += "  " + _("Same physical disk as the home: if you format it, the copy is lost too")
        item = QListWidgetItem(
            icons.icon("usb" if d.removable else "disk", t.ink, 22), _two_lines(f"{d.label}   {d.mountpoint}", detail)
        )
        item.setData(ROLE, (d.mountpoint, d))
        if d.fat:
            item.setFlags(Qt.ItemFlag.NoItemFlags)
        self.list.addItem(item)

    def _add_folder(self, path: str, note: str = "") -> None:
        from distrohopper.system.disks import free_space

        free, size = free_space(path)
        detail = _("{free} free of {size}").format(free=fmt.size(free), size=fmt.size(size)) + (
            f"  {note}" if note else ""
        )
        item = QListWidgetItem(
            icons.icon("folder", theme.tokens().ink, 22),
            _two_lines(os.path.basename(path.rstrip("/")) or path, f"{path}\n{detail}"),
        )
        item.setData(ROLE, (path, None))
        self.list.addItem(item)

    def pick_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, _("Folder for the copy"), os.path.expanduser("~"))
        if d:
            if not self._has(d):
                self._add_folder(d)
            self._select_path(d)

    def _picked(self, item: QListWidgetItem | None, _prev=None) -> None:
        if item is None or not item.data(ROLE):
            return
        self.ssh_state.setText("")
        self.target = Target(item.data(ROLE)[0])
        self.chosen.emit(self.target)

    def check_ssh(self) -> None:
        from distrohopper.core.runner import Runner
        from distrohopper.engine.runs import ssh_problem
        from distrohopper.storage.target import test_ssh

        text = self.ssh.text().strip()
        try:
            target = Target.parse(text)
        except ValueError:
            self.ssh_state.setText(_("Write the address as user@server:/folder"))
            return
        if not target.remote:
            self.ssh_state.setText(_("Write the address as user@server:/folder"))
            return
        self.ssh_state.setText(_("Connecting to {host}...").format(host=target.host))
        self.list.clearSelection()

        def work(_e):
            return test_ssh(Runner(), target)

        def done(result) -> None:
            ok, reason = result
            if ok:
                self.ssh_state.setText(_("Connected: the folder can be written."))
                self.target = target
                self.chosen.emit(target)
            else:
                self.ssh_state.setText(ssh_problem(reason, target))
                self.target = None
                self.chosen.emit(None)

        self.state.tasks.start(work, done)


class CopyPicker(QWidget):
    """Copies found on connected disks, in received transfers, or on an SSH server."""

    chosen = Signal(object)  # FoundCopy or None

    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label(_("Copies found"), "section"), 1)
        self.spinner = Spinner(16)
        self.spinner.hide()
        head.addWidget(self.spinner)
        head.addWidget(button(_("Look again"), self.refresh, icon="refresh"))
        head.addWidget(button(_("Look in a folder..."), self.pick_folder, icon="folder"))
        lay.addLayout(head)
        self.list = QListWidget()
        self.list.setIconSize(QSize(22, 22))
        self.list.setSpacing(2)
        self.list.setAccessibleName(_("Copies"))
        self.list.currentItemChanged.connect(self._picked)
        lay.addWidget(self.list, 1)
        lay.addSpacing(6)
        lay.addWidget(label(_("Or a copy on a computer reachable by SSH"), "section"))
        row = QHBoxLayout()
        self.ssh = QLineEdit()
        self.ssh.setPlaceholderText(_("user@server:/folder/with/copies"))
        self.ssh.returnPressed.connect(self.look_ssh)
        row.addWidget(self.ssh, 1)
        row.addWidget(button(_("Look there"), self.look_ssh, icon="network"))
        lay.addLayout(row)
        self.note = label("", "caption")
        lay.addWidget(self.note)
        self.copies: list[FoundCopy] = []

    def refresh(self, extra: list[str] | None = None) -> None:
        from pathlib import Path

        from distrohopper.storage import default_places, discover

        self.spinner.start()
        st = self.state
        current = self.list.currentItem()
        selected = current.data(ROLE) if current is not None else None
        user = st.system.user if st.system else os.environ.get("USER", "")
        home = Path(st.system.home if st.system else os.path.expanduser("~"))
        places = default_places(user, home, st.paths.received) + [Path(p) for p in extra or []]
        if selected is not None and not selected.target.remote:
            places.append(Path(selected.target.path))

        def work(_e):
            return discover(places)

        self.state.tasks.start(work, lambda copies: self._show(copies, keep=selected), lambda _e: self.spinner.stop())

    def _show(self, copies: list[FoundCopy], keep: FoundCopy | None = None) -> None:
        self.spinner.stop()
        t = theme.tokens()
        self.list.clear()
        self.copies = copies
        for c in copies:
            lock = "  " + _("protected by a password") if c.encrypted else ""
            kind = {
                "restic": _("encrypted repository"),
                "mirror": _("mirror copy"),
                "legacy": _("made by version 2"),
            }.get(c.backend, c.backend)
            first = f"{c.host}   {c.distro}"
            second = _("Updated {when}, {kind}{lock}").format(when=fmt.when(c.updated), kind=kind, lock=lock)
            item = QListWidgetItem(
                icons.icon("lock" if c.encrypted else ("server" if c.target.remote else "disk"), t.ink, 22),
                f"{first}\n{second}\n{c.location}",
            )
            item.setData(ROLE, c)
            if c.backend == "legacy":
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                item.setToolTip(_("Restore it with legacy/migrazione-linux-v2.sh, the program that made it."))
            self.list.addItem(item)
        if not copies:
            item = QListWidgetItem(
                _("No copy found. Connect the disk with the copy, or look in a folder or on a server.")
            )
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(item)
        elif keep:
            for i in range(self.list.count()):
                if self.list.item(i).data(ROLE) and self.list.item(i).data(ROLE).key == keep.key:
                    self.list.setCurrentRow(i)

    def add_and_select(self, found: FoundCopy) -> None:
        copies = [c for c in self.copies if c.key != found.key]
        self._show([found, *copies], keep=found)

    def pick_folder(self) -> None:
        from pathlib import Path

        from distrohopper.storage import scan_folder

        d = QFileDialog.getExistingDirectory(self, _("Folder with the copy"), os.path.expanduser("~"))
        if not d:
            return
        found = scan_folder(Path(d))
        if not found:
            self.note.setText(_("There is no copy of {app} in this folder.").format(app="DistroHOPper"))
            return
        merged = {c.key: c for c in self.copies}
        for c in found:
            merged[c.key] = c
        self._show(sorted(merged.values(), key=lambda c: c.updated, reverse=True), keep=found[0])

    def look_ssh(self) -> None:
        from distrohopper.core.runner import Runner
        from distrohopper.storage import discover_remote

        try:
            target = Target.parse(self.ssh.text().strip())
        except ValueError:
            self.note.setText(_("Write the address as user@server:/folder"))
            return
        if not target.remote:
            self.note.setText(_("Write the address as user@server:/folder"))
            return
        self.note.setText(_("Looking on {host}...").format(host=target.host))

        def work(_e):
            return discover_remote(target, Runner())

        def done(found: list[FoundCopy]) -> None:
            if not found:
                self.note.setText(_("No copy found there (or the server cannot be reached without a password)."))
                return
            self.note.setText("")
            merged = {c.key: c for c in self.copies}
            for c in found:
                merged[c.key] = c
            self._show(sorted(merged.values(), key=lambda c: c.updated, reverse=True), keep=found[0])

        self.state.tasks.start(work, done)

    def _picked(self, item: QListWidgetItem | None, _prev=None) -> None:
        self.chosen.emit(item.data(ROLE) if item is not None and item.data(ROLE) else None)
