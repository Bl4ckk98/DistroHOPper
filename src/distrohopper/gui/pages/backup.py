"""Back up: destination, content, protection, review, then the copy itself."""

from __future__ import annotations

import html
import os
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QRadioButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from distrohopper.core import fmt
from distrohopper.core.events import Payload
from distrohopper.core.i18n import _
from distrohopper.core.model import Inventory, Plan
from distrohopper.core.settings import Job, Retention
from distrohopper.gui import theme
from distrohopper.gui.state import AppState
from distrohopper.gui.widgets.core import Banner, CapacityBar, Page, Route, Spinner, button, label, panel
from distrohopper.gui.widgets.places import DestinationPicker
from distrohopper.gui.widgets.runview import ResultView, RunView, headline_for
from distrohopper.gui.widgets.selection import SelectionView
from distrohopper.storage.target import Target

MIN_PASSWORD = 8


def password_strength(text: str) -> str:
    """ "short", "fair", "good" or "strong": length counts most, one kind of character only counts less."""
    if len(text) < MIN_PASSWORD:
        return "short"
    kinds = sum(
        any(test(c) for c in text) for test in (str.islower, str.isupper, str.isdigit, lambda c: not c.isalnum())
    )
    score = 0 if len(text) < 12 else 1 if len(text) < 16 else 2
    if kinds == 1:
        score -= 1
    return ("fair", "fair", "good", "strong")[score + 1]


class PasswordFields(QWidget):
    """Password and confirmation: the rule is written before typing, and checked while typing."""

    def __init__(self, explanation: str):
        super().__init__()
        # The whole block is narrow, not its labels: a label narrower than its layout wraps into more lines
        # than the layout expects, and the fields below get squeezed.
        self.setMaximumWidth(640)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.explain = label(explanation, "muted")
        lay.addWidget(self.explain)
        rule = label(
            _(
                "It only has to be at least {n} characters long: no symbols or numbers are required. A sentence of "
                "a few words is easy to remember and hard to guess."
            ).format(n=MIN_PASSWORD),
            "caption",
        )
        lay.addWidget(rule)
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        self.first = QLineEdit()
        self.first.setEchoMode(QLineEdit.EchoMode.Password)
        self.first.setMaximumWidth(380)
        self.first.setPlaceholderText(_("At least {n} characters").format(n=MIN_PASSWORD))
        self.second = QLineEdit()
        self.second.setEchoMode(QLineEdit.EchoMode.Password)
        self.second.setMaximumWidth(380)
        form.addRow(_("Password"), self.first)
        form.addRow(_("Repeat it"), self.second)
        lay.addLayout(form)
        self.show_box = QCheckBox(_("Show the password"))
        self.show_box.toggled.connect(
            lambda on: [
                w.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
                for w in (self.first, self.second)
            ]
        )
        lay.addWidget(self.show_box)
        self.checks = label("")
        self.checks.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.checks)
        self.state = label("", "caption")
        lay.addWidget(self.state)
        for field in (self.first, self.second):
            field.textChanged.connect(self._update)
        self._update()

    def value(self) -> str:
        return self.first.text()

    def problem(self) -> str:
        """Why the password cannot be used yet, or "" when it can."""
        a, b = self.first.text(), self.second.text()
        if len(a) < MIN_PASSWORD:
            return _("The password needs at least {n} characters.").format(n=MIN_PASSWORD)
        if a != b:
            return _("Repeat the same password in the second field.")
        return ""

    def valid(self) -> bool:
        return not self.problem()

    def _update(self) -> None:
        t = theme.tokens()
        a, b = self.first.text(), self.second.text()

        def line(ok: bool, text: str) -> str:
            mark, color = ("✓", t.done) if ok else ("✗", t.stop if a else t.muted)
            return f'<span style="color:{color}">{mark}</span> {html.escape(text)}'

        rows = [
            line(
                len(a) >= MIN_PASSWORD,
                _("At least {n} characters (now {count})").format(n=MIN_PASSWORD, count=len(a)),
            ),
            line(bool(a) and a == b, _("The two passwords are the same")),
        ]
        level = {
            "fair": (_("acceptable: a longer one is safer"), t.caution),
            "good": (_("good"), t.done),
            "strong": (_("very good"), t.done),
        }.get(password_strength(a))
        if level:
            text, color = level
            rows.append(html.escape(_("Strength:")) + f' <span style="color:{color}">{html.escape(text)}</span>')
        self.checks.setText("<br>".join(rows))
        self.state.setText(
            _("Keep it somewhere safe: without it the protected data cannot be restored.") if self.valid() else ""
        )


def attach_folder_tree(selection: SelectionView, state: AppState) -> None:
    """Personal folders open into what they hold, Steam libraries into their games.

    Sizes that are not known at once are measured in the background.
    """
    from pathlib import Path

    from distrohopper.modules.homedata import folder_child_sizes, folder_children, steam_game_sizes, steam_games

    def home() -> Path:
        return Path(state.system.home if state.system else os.path.expanduser("~"))

    def children(section_id: str, item_id: str):
        if section_id == "folders":
            return folder_children(home(), item_id)
        if section_id == "steamgames":
            return steam_games(home(), item_id)
        return []

    def child_sizes(section_id: str, ids: list[str], done) -> None:
        measure = {"folders": folder_child_sizes, "steamgames": steam_game_sizes}.get(section_id)
        if measure is not None:
            base = home()
            state.tasks.start(lambda _e: measure(base, ids), done)

    selection.children_provider = children
    selection.sizes_provider = child_sizes


class BackupPage(Page):
    STEPS = ("destination", "content", "protection", "review", "run", "done")

    def __init__(self, state: AppState, go):
        super().__init__(
            _("Back up"),
            _("Save this computer's apps, settings and files, to bring them back here or on another distribution."),
        )
        self.state = state
        self.go = go
        self.task = None
        self.inventory: Inventory | None = None
        self.target: Target | None = None
        self.job: Job | None = None
        self.outcome: Any = None
        self.route = Route([_("Destination"), _("Content"), _("Protection"), _("Review"), _("Copy")])
        self.body.addWidget(self.route)
        self.stack = QStackedWidget()
        self.body.addWidget(self.stack, 1)
        self._build_destination()
        self._build_content()
        self._build_protection()
        self._build_review()
        self._build_run()
        self._build_done()
        self.back_btn = button(_("Back"), self.back)
        self.bar.addWidget(self.back_btn)
        self.log_btn = self.runview.toggle_log_button()
        self.bar.addWidget(self.log_btn)
        self.open_btn = button(_("Open the copy"), self._open_copy, icon="open")
        self.bar.addWidget(self.open_btn)
        self.bar.addStretch(1)
        self.status = label("", "muted", wrap=False)
        self.bar.addWidget(self.status)
        self.next_btn = button(_("Continue"), self.next, role="primary")
        self.bar.addWidget(self.next_btn)
        self._show("destination")

    # ------------------------------------------------------------ steps

    def _build_destination(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self.picker = DestinationPicker(self.state)
        self.picker.chosen.connect(self._target_chosen)
        lay.addWidget(self.picker, 1)
        info = panel()
        il = QVBoxLayout(info)
        il.setContentsMargins(16, 14, 16, 14)
        il.setSpacing(6)
        self.dest_line = label(_("Choose where the copy goes."), "")
        il.addWidget(self.dest_line)
        row = QHBoxLayout()
        row.addWidget(label(_("Kind of copy"), "muted", wrap=False))
        self.backend = QComboBox()
        self.backend.addItem(_("Automatic (recommended)"), "auto")
        self.backend.addItem(_("Mirror: plain folders you can browse"), "mirror")
        self.backend.addItem(_("Encrypted repository with versions (restic)"), "restic")
        self.backend.currentIndexChanged.connect(lambda _i: self._explain_backend())
        row.addWidget(self.backend)
        row.addStretch(1)
        il.addLayout(row)
        self.backend_note = label("", "caption")
        il.addWidget(self.backend_note)
        self.restic_banner = Banner("caution", "")
        il.addWidget(self.restic_banner)
        self.get_restic = button(_("Download restic"), self._download_restic, icon="restore")
        self.get_restic.hide()
        il.addWidget(self.get_restic, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(info)
        self.stack.addWidget(w)

    def _build_content(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        row = QHBoxLayout()
        self.loading = Spinner(16)
        row.addWidget(self.loading)
        self.loading_text = label(_("Measuring the home: with many files it takes a few minutes."), "muted")
        row.addWidget(self.loading_text, 1)
        lay.addLayout(row)
        self.selection = SelectionView()
        attach_folder_tree(self.selection, self.state)
        self.selection.changed.connect(self._update_capacity)
        self.selection.reset.connect(lambda: self.state.choices.forget("export"))
        lay.addWidget(self.selection, 1)
        self.capacity = CapacityBar()
        lay.addWidget(self.capacity)
        self.snapshot_box = QCheckBox(_("Freeze the home while copying (btrfs snapshot): apps can stay open"))
        self.snapshot_box.setToolTip(
            _(
                "The copy reads a frozen picture of the home, so browsers and databases are saved "
                "in a consistent state. It may ask for the administrator password."
            )
        )
        lay.addWidget(self.snapshot_box)
        lay.addWidget(
            label(_("The lists of apps, packages, services and system settings are always saved."), "caption")
        )
        self.stack.addWidget(w)

    def _build_protection(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        self.prot_title = label("", "section")
        lay.addWidget(self.prot_title)
        self.prot_group = QButtonGroup(self)
        self.encrypt_radio = QRadioButton(_("Encrypt them with a password (recommended)"))
        self.plain_radio = QRadioButton(_("Save them without encryption: anyone with the disk can read them"))
        self.prot_group.addButton(self.encrypt_radio)
        self.prot_group.addButton(self.plain_radio)
        self.encrypt_radio.setChecked(True)
        lay.addWidget(self.encrypt_radio)
        self.password = PasswordFields("")
        self.password.first.textChanged.connect(self._check_protection)
        self.password.second.textChanged.connect(self._check_protection)
        lay.addWidget(self.password)
        lay.addWidget(self.plain_radio)
        self.prot_group.buttonToggled.connect(lambda *_a: self._check_protection())
        self.remember = QCheckBox(_("Remember the password in the keyring (needed for scheduled copies)"))
        lay.addWidget(self.remember)
        lay.addStretch(1)
        self.stack.addWidget(w)

    def _build_review(self) -> None:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)
        summary = panel()
        sl = QVBoxLayout(summary)
        sl.setContentsMargins(20, 18, 20, 18)
        sl.setSpacing(8)
        sl.addWidget(label(_("What happens"), "caption"))
        self.review_text = label("")
        self.review_text.setTextFormat(Qt.TextFormat.RichText)
        sl.addWidget(self.review_text)
        sl.addStretch(1)
        lay.addWidget(summary, 3)
        job = panel()
        jl = QVBoxLayout(job)
        jl.setContentsMargins(20, 18, 20, 18)
        jl.setSpacing(10)
        jl.addWidget(label(_("Keep the copy up to date"), "caption"))
        self.save_job = QCheckBox(_("Save these choices as a job"))
        self.save_job.setChecked(True)
        jl.addWidget(self.save_job)
        form = QFormLayout()
        self.job_name = QLineEdit()
        form.addRow(_("Name"), self.job_name)
        self.frequency = QComboBox()
        for value, text in (
            ("off", _("Only when I start it")),
            ("daily", _("Every day")),
            ("weekly", _("Every week")),
            ("monthly", _("Every month")),
        ):
            self.frequency.addItem(text, value)
        form.addRow(_("Repeat"), self.frequency)
        self.scheduled_secrets = QComboBox()
        self.scheduled_secrets.addItem(_("Leave them out (the last manual copy stays valid)"), "skip")
        self.scheduled_secrets.addItem(_("Include them"), "include")
        form.addRow(_("Keys in scheduled copies"), self.scheduled_secrets)
        jl.addLayout(form)
        self.job_note = label(
            _("A scheduled copy runs only when the destination is connected, and sends only the differences."),
            "caption",
        )
        jl.addWidget(self.job_note)
        jl.addStretch(1)
        self.save_job.toggled.connect(
            lambda on: [x.setEnabled(on) for x in (self.job_name, self.frequency, self.scheduled_secrets)]
        )
        lay.addWidget(job, 2)
        self.stack.addWidget(w)

    def _build_run(self) -> None:
        self.runview = RunView()
        self.stack.addWidget(self.runview)

    def _build_done(self) -> None:
        self.result = ResultView()
        self.stack.addWidget(self.result)

    # ------------------------------------------------------------ navigation

    def busy(self) -> bool:
        return self.step == "run"

    def _show(self, step: str) -> None:
        if getattr(self, "step", "") == "content" and step != "content" and self.inventory is not None:
            # Leaving the choices, forward or back: the next copy starts from them.
            self.state.choices.save("export", self._plan())
        self.step = step
        index = self.STEPS.index(step)
        self.stack.setCurrentIndex(index)
        self.route.set_current(min(index, 4))
        self.back_btn.setVisible(step in ("content", "protection", "review"))
        self.log_btn.setVisible(step in ("run", "done"))
        copy = self.outcome.details.get("copy", "") if self.outcome else ""
        self.open_btn.setVisible(step == "done" and bool(copy) and os.path.isdir(copy))
        self.status.setText("")
        texts = {
            "destination": _("Continue"),
            "content": _("Continue"),
            "protection": _("Continue"),
            "review": _("Start the copy"),
            "run": _("Stop"),
            "done": _("Done"),
        }
        self.next_btn.setText(texts[step])
        self.next_btn.setProperty("role", "danger" if step == "run" else "primary")
        from distrohopper.gui import theme

        theme.repolish(self.next_btn)
        self.next_btn.setEnabled(True)
        if step == "destination":
            self.next_btn.setEnabled(self.target is not None)
            self.picker.refresh()
            self._explain_backend()
        elif step == "content":
            self._update_capacity()
        elif step == "protection":
            self._enter_protection()
        elif step == "review":
            self._enter_review()

    def entered(self) -> None:
        if self.step in ("destination",):
            self._show("destination")

    def start_with(self, job: Job | None = None, schedule: str = "") -> None:
        """Open the flow prefilled from a job (to change its content) or ready to schedule."""
        self.job = job
        self.inventory = None
        self.password.first.clear()
        self.password.second.clear()
        if job:
            self.target = Target.parse(job.target)
            self.picker.target = self.target
            self.backend.setCurrentIndex(max(0, self.backend.findData(job.backend)))
            self.job_name.setText(job.name)
            self.frequency.setCurrentIndex(max(0, self.frequency.findData(job.schedule)))
            self.scheduled_secrets.setCurrentIndex(max(0, self.scheduled_secrets.findData(job.secrets_in_scheduled)))
        else:
            self.job_name.clear()
            self.frequency.setCurrentIndex(0)
        if schedule:
            self.frequency.setCurrentIndex(max(0, self.frequency.findData(schedule)))
        self._show("destination")
        self.next_btn.setEnabled(self.target is not None)

    def back(self) -> None:
        order = ["destination", "content", "protection", "review"]
        i = order.index(self.step)
        prev = order[max(0, i - 1)]
        if prev == "protection" and not self._needs_protection():
            prev = "content"
        self._show(prev)

    def next(self) -> None:
        if not self.next_btn.isEnabled():
            return
        if self.step == "destination":
            self._load_inventory()
            self._show("content")
        elif self.step == "content":
            self._show("protection" if self._needs_protection() else "review")
        elif self.step == "protection":
            self._show("review")
        elif self.step == "review":
            self._start()
        elif self.step == "run":
            if self.task:
                self.task.cancel()
                self.next_btn.setEnabled(False)
                self.status.setText(_("Stopping..."))
        elif self.step == "done":
            self.inventory = None
            self._show("destination")
            self.go("overview")

    # ------------------------------------------------------------ destination

    def _target_chosen(self, target: Target | None) -> None:
        self.target = target
        self.next_btn.setEnabled(target is not None and self.step == "destination")
        self._explain_backend()

    def _resolved_backend(self) -> str:
        choice = self.backend.currentData()
        if choice != "auto" or self.target is None:
            return choice
        if self.target.remote:
            return "restic" if self.state.restic else "mirror"
        data = self.picker.list.currentItem().data(Qt.ItemDataRole.UserRole) if self.picker.list.currentItem() else None
        disk = data[1] if data else None
        if disk is not None:
            return "mirror" if disk.posix else "restic"
        from distrohopper.core.runner import Runner
        from distrohopper.system.disks import POSIX_FS, fs_type

        return "mirror" if fs_type(Runner(), self.target.path) in POSIX_FS else "restic"

    def _explain_backend(self) -> None:
        if self.target is None:
            self.dest_line.setText(_("Choose where the copy goes."))
            self.backend_note.setText("")
            self.restic_banner.set("caution", "")
            self.get_restic.hide()
            return
        host = self.state.system.host if self.state.system else "computer"
        backend = self._resolved_backend()
        folder = f"distrohopper-{host}" + (".restic" if backend == "restic" else "")
        self.dest_line.setText(_("The copy goes in {path}").format(path=f"{self.target.display.rstrip('/')}/{folder}"))
        if backend == "restic":
            self.backend_note.setText(
                _(
                    "Everything is encrypted with your password, later copies store only what changed, "
                    "and older versions stay available. Works on any disk and over SSH."
                )
            )
        else:
            self.backend_note.setText(
                _(
                    "Plain folders you can open without this program. Later copies send only the differences; "
                    "files changed or deleted are kept for the last 3 copies."
                )
            )
        missing = backend == "restic" and not self.state.restic
        self.restic_banner.set(
            "caution", _("This kind of copy needs restic, which is not installed.") if missing else ""
        )
        self.get_restic.setVisible(missing)
        if self.step == "destination":
            self.next_btn.setEnabled(not missing)

    def _download_restic(self) -> None:
        from distrohopper.storage import restic_bin

        self.get_restic.setEnabled(False)
        self.restic_banner.set("caution", _("Downloading restic from its official releases..."))

        def work(_e):
            return str(restic_bin.download(self.state.paths))

        def done(path: str) -> None:
            self.state.restic = path
            self.get_restic.setEnabled(True)
            self._explain_backend()

        def failed(err: str) -> None:
            self.get_restic.setEnabled(True)
            self.restic_banner.set(
                "stop", _("The download failed: {error}. Install restic from your distribution.").format(error=err)
            )

        self.state.tasks.start(work, done, failed)

    # ------------------------------------------------------------ content

    def _load_inventory(self) -> None:
        from distrohopper.engine.runs import export_inventory

        if self.inventory is not None:
            return
        self.selection.clear()
        self.loading.start()
        self.loading_text.show()
        # A saved job keeps its own choices; otherwise what was chosen last time.
        previous = self.job.plan if self.job else self.state.choices.load("export")
        snapshot_ok = bool(self.state.extra.get("snapshot"))
        self.snapshot_box.setVisible(snapshot_ok)
        self.snapshot_box.setChecked(snapshot_ok and (self.job is None or self.job.snapshot != "never"))

        def work(events):
            ctx = self.state.context(events, dry_run=True)
            try:
                return export_inventory(ctx, sizes=True, on_section=lambda s: events.payload("section", s))
            finally:
                ctx.close()

        def on_event(ev) -> None:
            if isinstance(ev, Payload) and ev.kind == "section":
                plan = Plan.from_inventory(Inventory("export", sections=[ev.data]), previous) if previous else None
                self.selection.add_section(ev.data, plan)

        def done(inv: Inventory) -> None:
            self.inventory = inv
            self.loading.stop()
            self.loading_text.hide()
            self._update_capacity()

        def failed(err: str) -> None:
            self.loading.stop()
            self.loading_text.setText(_("The home could not be measured: {error}").format(error=err))

        self.task = self.state.tasks.start(work, done, failed, on_event)
        self.next_btn.setEnabled(False)

    def _update_capacity(self) -> None:
        if self.step != "content":
            return
        _n, size = self.selection.selected()
        free = None
        if self.target and not self.target.remote:
            from distrohopper.system.disks import free_space

            free = free_space(self.target.path)[0]
        where = _("on the destination")
        self.capacity.set(size, free, where)
        ready = self.inventory is not None and _n > 0
        overflow = self.capacity.overflow and self._resolved_backend() == "mirror"
        self.next_btn.setEnabled(ready and not overflow)
        self.status.setText(self.selection.summary())

    # ------------------------------------------------------------ protection

    def _plan(self) -> Plan:
        return self.selection.plan("export")

    def _sensitive(self) -> bool:
        plan = self._plan()
        return plan.has_category("secrets") or plan.has_category("network")

    def _needs_protection(self) -> bool:
        return self._resolved_backend() == "restic" or self._sensitive()

    def _enter_protection(self) -> None:
        restic = self._resolved_backend() == "restic"
        if restic:
            self.prot_title.setText(_("Password of the repository"))
            self.password.explain.setText(
                _(
                    "Everything in the repository is encrypted with this password. Without it the copy "
                    "cannot be opened by anyone, you included."
                )
            )
            self.encrypt_radio.hide()
            self.plain_radio.hide()
            self.encrypt_radio.setChecked(True)
        else:
            self.prot_title.setText(_("Keys, saved passwords and network data"))
            self.password.explain.setText(
                _(
                    "SSH and GPG keys, the passwords saved in the keyring and the Wi-Fi passwords are "
                    "sensitive. With a password, whoever finds the disk cannot read them."
                )
            )
            self.encrypt_radio.show()
            self.plain_radio.show()
        self.remember.show()
        self._check_protection()

    def _check_protection(self) -> None:
        if self.step != "protection":
            return
        encrypt = self.encrypt_radio.isChecked()
        for w in (self.password.first, self.password.second, self.password.show_box):
            w.setEnabled(encrypt)
        problem = self.password.problem() if encrypt else ""
        self.next_btn.setEnabled(not problem)
        self.status.setText(problem)

    # ------------------------------------------------------------ review

    def _enter_review(self) -> None:
        plan = self._plan()
        backend = self._resolved_backend()
        lines = [f"<p><b>{_('Destination')}</b><br>{html.escape(self.target.display) if self.target else ''}</p>"]
        kind = _("Encrypted repository with versions (restic)") if backend == "restic" else _("Mirror copy")
        lines.append(f"<p><b>{_('Kind')}</b><br>{kind}</p>")
        rows = []
        for section in self.inventory.sections if self.inventory else []:
            items = plan.items(section.id)
            if not items:
                continue
            size = sum((section.item(i).size or 0) for i in items if section.item(i))
            rows.append(f"{html.escape(section.title)}: {len(items)}" + (f", {fmt.size(size)}" if size else ""))
        lines.append(f"<p><b>{_('Content')}</b><br>" + "<br>".join(rows) + "</p>")
        if self._needs_protection():
            prot = _("encrypted with your password") if self.encrypt_radio.isChecked() else _("not encrypted")
            lines.append(f"<p><b>{_('Keys and passwords')}</b><br>{prot}</p>")
        if not self.snapshot_box.isHidden():
            snap = (
                _("yes: apps can stay open")
                if self.snapshot_box.isChecked()
                else _("no: close browsers and mail apps first")
            )
            lines.append(f"<p><b>{_('Frozen home')}</b><br>{snap}</p>")
        self.review_text.setText("".join(lines))
        if not self.job_name.text():
            disk = (self.target.display.rstrip("/").rsplit("/", 1)[-1] if self.target else "") or _("disk")
            self.job_name.setText(_("Copy on {disk}").format(disk=disk))
        self.scheduled_secrets.setEnabled(self.save_job.isChecked())

    # ------------------------------------------------------------ run

    def _start(self) -> None:
        from distrohopper.core.keyring import PasswordStore, ssh_key
        from distrohopper.core.runner import Runner
        from distrohopper.engine import runs, schedule

        plan = self._plan()
        backend = self._resolved_backend()
        password = self.password.value() if self._needs_protection() and self.encrypt_radio.isChecked() else ""
        secrets = "encrypt" if password else "plain"
        snapshot = "always" if not self.snapshot_box.isHidden() and self.snapshot_box.isChecked() else "never"
        job_id = ""
        job = None
        if self.save_job.isChecked() and self.target is not None:
            job = self.job or Job(
                id=Job.new_id(self.job_name.text() or "copia"), name=self.job_name.text(), target=str(self.target)
            )
            job.name = self.job_name.text() or job.name
            job.target, job.backend, job.plan = str(self.target), self.backend.currentData(), plan
            job.encrypt_secrets = bool(password)
            job.snapshot = "always" if snapshot == "always" else "never"
            job.schedule = self.frequency.currentData()
            job.secrets_in_scheduled = self.scheduled_secrets.currentData()
            job_id = job.id
        remember = self.remember.isChecked()
        ssh_password = self.picker.ssh.password.text() if self.target is not None and self.target.ssh_program else ""
        req = runs.ExportRequest(
            target=self.target,
            plan=plan,
            backend=self.backend.currentData(),
            password=password,
            secrets=secrets,
            snapshot=snapshot,
            inventory=self.inventory,
            job_id=job_id,
            retention=self.job.retention if self.job else Retention(),
        )
        self._show("run")
        self.runview.reset(_("Preparing"))

        def work(events):
            ctx = self.state.context(events)
            try:
                if job:
                    needs_password = backend == "restic" or (password and job.secrets_in_scheduled == "include")
                    if password and (remember or (job.schedule != "off" and needs_password)):
                        try:
                            PasswordStore(self.state.paths, ctx.runner).set(
                                job.id, password, f"DistroHOPper: {job.name}"
                            )
                        except OSError as exc:
                            raise OSError(
                                _(
                                    "The password could not be saved in the keyring. Unlock the keyring, or turn off "
                                    "scheduling and remembering the password."
                                )
                            ) from exc
                    if ssh_password:
                        try:
                            PasswordStore(self.state.paths, ctx.runner).set(
                                ssh_key(job.id), ssh_password, f"DistroHOPper: {job.name} (SSH)"
                            )
                        except OSError:
                            events.warning(
                                _(
                                    "The SSH password could not be saved in the keyring: later copies of this job "
                                    "will not be able to log in to the server."
                                )
                            )
                    self.state.jobs.save(job)
                outcome = runs.run_export(ctx, req)
                if job and outcome.status in ("ok", "warning"):
                    if job.schedule != "off" and not schedule.enable(self.state.paths, Runner(), job):
                        saved_job = self.state.jobs.get(job.id) or job
                        saved_job.schedule = "off"
                        saved_job.last_status = "warning"
                        self.state.jobs.save(saved_job)
                        events.warning(
                            _(
                                "The copy was saved, but its schedule could not be enabled. Check the user systemd session."
                            )
                        )
                        outcome.status = "warning"
                        if outcome.record:
                            self.state.history.finish(outcome.record, outcome.status, outcome.report, **outcome.details)
                    elif job.schedule == "off":
                        schedule.disable(self.state.paths, Runner(), job)
                return outcome
            finally:
                ctx.close()

        self.task = self.state.tasks.start(work, self._finished, self._failed, self.runview.on_event)

    def _finished(self, outcome) -> None:
        self.runview.finish()
        self.outcome = outcome
        self._show("done")
        sub = outcome.message or ""
        if outcome.details.get("copy") and outcome.status in ("ok", "warning"):
            sub = _("The copy is in {path}.").format(path=outcome.details["copy"])
        self.result.show_outcome(outcome.status, outcome.report, headline_for("backup", outcome.status), sub)
        self.state.history_changed.emit()
        self.state.jobs_changed.emit()

    def _failed(self, err: str) -> None:
        from distrohopper.core.events import Report

        self.runview.finish()
        self._show("done")
        self.result.show_outcome("error", Report(), headline_for("backup", "error"), err)

    def _open_copy(self) -> None:
        copy = self.outcome.details.get("copy", "") if self.outcome else ""
        if copy:
            QDesktopServices.openUrl(QUrl.fromLocalFile(copy))
