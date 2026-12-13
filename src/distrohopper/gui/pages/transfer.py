"""Transfer: move this system straight to another computer on the same network."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from distrohopper.core.events import Payload, Report
from distrohopper.core.i18n import _
from distrohopper.core.model import Inventory
from distrohopper.gui import icons, theme
from distrohopper.gui.state import AppState
from distrohopper.gui.widgets.core import Banner, Page, Spinner, button, label, panel
from distrohopper.gui.widgets.runview import ResultView, RunView, headline_for
from distrohopper.gui.widgets.selection import SelectionView
from distrohopper.transfer import protocol


def _choice(icon_name: str, title: str, text: str) -> Any:
    b = button("")
    b.setProperty("role", "choice")
    b.setCheckable(True)
    lay = QHBoxLayout(b)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(14)
    from distrohopper.gui.widgets.core import IconLabel

    ic = IconLabel(icon_name, theme.tokens().accent, 28)
    ic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
    col = QVBoxLayout()
    col.setSpacing(4)
    t = label(title, "section")
    d = label(text, "muted")
    for w in (t, d):
        w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        col.addWidget(w)
    lay.addLayout(col, 1)
    b.setMinimumHeight(92)
    b.setAccessibleName(title)
    b.setAccessibleDescription(text)
    return b


class TransferPage(Page):
    def __init__(self, state: AppState, go):
        super().__init__(
            _("Transfer"),
            _("Move this system straight to another computer on the same network, without an external disk."),
        )
        self.state = state
        self.go = go
        self.task = None
        self.mode = ""
        self.connection = None
        self.connecting = False
        self.discovering = False
        self.inventory: Inventory | None = None
        self.found = None
        self.outcome: Any = None

        choices = QHBoxLayout()
        choices.setSpacing(14)
        self.send_choice = _choice(
            "backup", _("Send this computer"), _("Run this on the old computer: it sends apps, settings and files.")
        )
        self.recv_choice = _choice(
            "restore", _("Receive here"), _("Run this on the new computer: it shows a code to type on the old one.")
        )
        self.choices = QButtonGroup(self)
        self.choices.addButton(self.send_choice)
        self.choices.addButton(self.recv_choice)
        self.send_choice.clicked.connect(lambda: self._mode("send"))
        self.recv_choice.clicked.connect(lambda: self._mode("receive"))
        choices.addWidget(self.send_choice)
        choices.addWidget(self.recv_choice)
        self.body.addLayout(choices)

        self.stack = QStackedWidget()
        self.body.addWidget(self.stack, 1)
        self.stack.addWidget(QWidget())  # nothing chosen yet

        # ---- receive: the code
        recv = panel()
        rl = QVBoxLayout(recv)
        rl.setContentsMargins(28, 24, 28, 24)
        rl.setSpacing(10)
        rl.addWidget(label(_("Type this code on the computer that sends"), "caption"))
        self.code = label("", wrap=False, selectable=True)
        self.code.setFont(theme.font(40, QFont.Weight.DemiBold, mono=True))
        self.code.setAccessibleName(_("Pairing code"))
        rl.addWidget(self.code)
        self.address = label("", "mono", selectable=True)
        rl.addWidget(self.address)
        row = QHBoxLayout()
        self.wait_spin = Spinner(18)
        row.addWidget(self.wait_spin)
        self.wait_text = label(_("Waiting for the other computer"), "")
        row.addWidget(self.wait_text, 1)
        rl.addLayout(row)
        rl.addSpacing(6)
        rl.addWidget(
            label(
                _(
                    "The two computers must be on the same network. If the other computer cannot find this one, "
                    "a firewall may block the port shown above: allow it, or type the address there by hand."
                ),
                "caption",
            )
        )
        rl.addStretch(1)
        self.stack.addWidget(recv)

        # ---- send: find the receiver and type the code
        send = QWidget()
        sl = QVBoxLayout(send)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label(_("Computers waiting to receive"), "section"), 1)
        self.find_spin = Spinner(16)
        head.addWidget(self.find_spin)
        sl.addLayout(head)
        self.peers = QListWidget()
        self.peers.setIconSize(QSize(22, 22))
        self.peers.setAccessibleName(_("Computers waiting to receive"))
        self.peers.currentItemChanged.connect(self._peer_chosen)
        sl.addWidget(self.peers, 1)
        form = QHBoxLayout()
        form.setSpacing(10)
        col = QVBoxLayout()
        col.addWidget(label(_("Address (if it is not listed)"), "caption"))
        self.peer_addr = QLineEdit()
        self.peer_addr.setPlaceholderText(f"192.168.1.20:{protocol.PORT}")
        col.addWidget(self.peer_addr)
        form.addLayout(col, 2)
        col = QVBoxLayout()
        col.addWidget(label(_("Code shown on the other computer"), "caption"))
        self.code_in = QLineEdit()
        self.code_in.setProperty("role", "code")
        self.code_in.setPlaceholderText("XXXX-XXXX-XXXX")
        self.code_in.setMaxLength(16)
        self.code_in.textEdited.connect(self._format_code)
        self.code_in.returnPressed.connect(self.next)
        col.addWidget(self.code_in)
        form.addLayout(col, 3)
        sl.addLayout(form)
        self.send_state = Banner("stop", "")
        sl.addWidget(self.send_state)
        self.stack.addWidget(send)

        # ---- send: choose what to send
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)
        self.connected = Banner("info", "")
        cl.addWidget(self.connected)
        row = QHBoxLayout()
        self.loading = Spinner(16)
        row.addWidget(self.loading)
        self.loading_text = label(_("Measuring the home..."), "muted")
        row.addWidget(self.loading_text, 1)
        cl.addLayout(row)
        self.selection = SelectionView()
        from distrohopper.gui.pages.backup import attach_folder_tree

        attach_folder_tree(self.selection, self.state)
        self.selection.changed.connect(lambda: self.status.setText(self.selection.summary()))
        cl.addWidget(self.selection, 1)
        self.stack.addWidget(content)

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
        self.next_btn = button(_("Continue"), self.next, role="primary")
        self.bar.addWidget(self.next_btn)
        self.discovery = QTimer(self)
        self.discovery.setInterval(3500)
        self.discovery.timeout.connect(self._discover)
        self.step = "none"
        self._show("none")

    def busy(self) -> bool:
        return self.connecting or self.step in ("waiting", "run", "content")

    def shutdown(self) -> None:
        self.discovery.stop()
        if self.connection:
            self.connection.close()
            self.connection = None

    # ------------------------------------------------------------ steps

    def _show(self, step: str) -> None:
        self.step = step
        index = {"none": 0, "waiting": 1, "find": 2, "content": 3, "run": 4, "done": 5}[step]
        self.stack.setCurrentIndex(index)
        for w in (self.send_choice, self.recv_choice):
            w.setEnabled(step in ("none", "find", "waiting", "done"))
        self.back_btn.setVisible(step == "content")
        self.log_btn.setVisible(step in ("run", "done"))
        self.status.setText("")
        self.next_btn.setVisible(step != "none")
        self.next_btn.setEnabled(True)
        texts = {
            "waiting": _("Stop waiting"),
            "find": _("Connect"),
            "content": _("Send"),
            "run": _("Stop"),
            "done": _("Done"),
        }
        if step == "done" and self.mode == "receive" and self.found is not None:
            texts["done"] = _("Restore it now")
        self.next_btn.setText(texts.get(step, _("Continue")))
        self.next_btn.setProperty("role", "danger" if step in ("waiting", "run") else "primary")
        theme.repolish(self.next_btn)
        if step == "find":
            self._discover()
            self.discovery.start()
        else:
            self.discovery.stop()
            self.find_spin.stop()

    def _sync_choices(self) -> None:
        """Check the choice of the current mode, or none. An exclusive group refuses to uncheck its button."""
        self.choices.setExclusive(False)
        self.send_choice.setChecked(self.mode == "send")
        self.recv_choice.setChecked(self.mode == "receive")
        self.choices.setExclusive(True)

    def _mode(self, mode: str) -> None:
        if self.step == "waiting" and mode == "send":
            # Nothing has arrived yet: stop waiting and go on with sending.
            if self.task:
                self.task.cancel()
                self.task = None  # its end must not replace the page any more
            self.wait_spin.stop()
        elif self.busy():
            self._sync_choices()
            return
        self.mode = mode
        if mode == "receive":
            self._receive()
        else:
            self.send_state.set("stop", "")
            self._show("find")

    def back(self) -> None:
        if self.step == "content":
            if self.connection:
                self.connection.close()
                self.connection = None
            self._show("find")

    def next(self) -> None:
        if not self.next_btn.isEnabled():
            return
        if self.step == "waiting" or self.step == "run":
            if self.task:
                self.task.cancel()
            self.next_btn.setEnabled(False)
        elif self.step == "find":
            self._connect()
        elif self.step == "content":
            self._send()
        elif self.step == "done":
            if self.mode == "receive" and self.found is not None:
                found, self.found = self.found, None
                self.go("restore", copy=found)
            self.mode = ""
            self._show("none")
            self._sync_choices()

    # ------------------------------------------------------------ receive

    def _receive(self) -> None:
        from distrohopper.transfer import session

        self.code.setText("")
        self.address.setText("")
        self.wait_text.setText(_("Preparing"))
        self.wait_spin.start()
        self._show("waiting")
        holder: dict[str, Any] = {}

        def current() -> bool:
            """False once the user left this wait (to send, or to wait again)."""
            return self.task is not None and self.task is holder.get("task")

        def work(events):
            ctx = self.state.context(events)
            try:

                def ready(receiver) -> None:
                    holder["r"] = receiver
                    events.payload(
                        "ready", {"code": receiver.code, "port": receiver.port, "addresses": receiver.addresses()}
                    )

                return session.receive(ctx, on_ready=ready)
            finally:
                ctx.close()

        def on_event(ev) -> None:
            from distrohopper.core.events import Notice, StepStarted

            if not current():
                return
            if isinstance(ev, Payload) and ev.kind == "ready":
                self.code.setText(ev.data["code"])
                addrs = ", ".join(f"{a}:{ev.data['port']}" for a in ev.data["addresses"]) or str(ev.data["port"])
                self.address.setText(_("Address of this computer: {addr}").format(addr=addrs))
                self.wait_text.setText(_("Waiting for the other computer"))
            elif isinstance(ev, StepStarted) and self.step == "waiting":
                self._show("run")
                self.runview.reset(_("Receiving"))
            elif isinstance(ev, Notice) and self.step == "waiting":
                self.wait_text.setText(ev.text)
            if self.step == "run":
                self.runview.on_event(ev)

        def done(result) -> None:
            if not current():
                self.state.history_changed.emit()  # the stopped wait is in the history
                return
            outcome, found = result
            self.found = found
            self._finish("receive", outcome)

        def failed(err: str) -> None:
            if current():
                self._fail("receive", err)

        self.task = holder["task"] = self.state.tasks.start(work, done, failed, on_event)

    # ------------------------------------------------------------ send

    def _discover(self) -> None:
        from distrohopper.transfer.client import discover

        if self.discovering or self.step != "find":
            return
        self.discovering = True
        self.find_spin.start()

        def work(_e):
            return discover(3.0)

        def done(found: list[dict]) -> None:
            self.discovering = False
            self.find_spin.stop()
            if self.step != "find":
                return
            current = self.peers.currentItem().data(Qt.ItemDataRole.UserRole) if self.peers.currentItem() else None
            self.peers.clear()
            t = theme.tokens()
            for peer in found:
                item = QListWidgetItem(
                    icons.icon("computer", t.ink, 22),
                    f"{peer['host']}   {peer.get('distro', '')}\n{peer['address']}:{peer['port']}",
                )
                item.setData(Qt.ItemDataRole.UserRole, peer)
                self.peers.addItem(item)
                if current and current.get("address") == peer["address"]:
                    self.peers.setCurrentItem(item)
            if not found:
                item = QListWidgetItem(
                    _("No computer found yet. On the new computer open Transfer and choose Receive here.")
                )
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                self.peers.addItem(item)

        def failed(_err: str) -> None:
            self.discovering = False
            self.find_spin.stop()

        self.state.tasks.start(work, done, failed)

    def _peer_chosen(self, item, _prev=None) -> None:
        peer = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if peer:
            self.peer_addr.setText(f"{peer['address']}:{peer['port']}")
            self.code_in.setFocus()

    def _format_code(self, text: str) -> None:
        raw = protocol.normalize_code(text)[:12]
        pretty = "-".join(raw[i : i + 4] for i in range(0, len(raw), 4))
        if pretty != text:
            self.code_in.setText(pretty)

    def _connect(self) -> None:
        from distrohopper.transfer import session

        addr = self.peer_addr.text().strip()
        host, _sep, port = addr.rpartition(":")
        if not host:
            host, port = addr, str(protocol.PORT)
        code = self.code_in.text()
        if not host or len(protocol.normalize_code(code)) != 12:
            self.send_state.set("stop", _("Choose the receiving computer and type the 12 characters of its code."))
            return
        self.send_state.set("stop", "")
        self.connecting = True
        self.send_choice.setEnabled(False)
        self.recv_choice.setEnabled(False)
        self.next_btn.setEnabled(False)
        self.status.setText(_("Connecting..."))

        def work(_e):
            return session.connect(host.strip("[]"), int(port or protocol.PORT), code)

        def done(conn) -> None:
            self.connecting = False
            self.connection = conn
            self.connected.set(
                "info",
                _("Connected to {host} ({distro}). Choose what to send.").format(
                    host=conn.peer_host, distro=conn.peer_distro
                ),
            )
            self._show("content")
            self._load_inventory()

        def failed(err: str) -> None:
            self.connecting = False
            self.send_choice.setEnabled(True)
            self.recv_choice.setEnabled(True)
            self.next_btn.setEnabled(True)
            self.status.setText("")
            if "code" in err.lower() or "prove" in err.lower():
                self.send_state.set("stop", _("The code is wrong. Check it on the other computer and type it again."))
            else:
                self.send_state.set(
                    "stop",
                    _(
                        "Cannot reach {host}: {error}. Check that it is waiting, and that a firewall "
                        "does not block port {port}."
                    ).format(host=host, error=err, port=port or protocol.PORT),
                )

        self.state.tasks.start(work, done, failed)

    def _load_inventory(self) -> None:
        from distrohopper.engine.runs import export_inventory

        self.selection.clear()
        self.loading.start()
        self.loading_text.show()
        self.next_btn.setEnabled(False)

        def work(events):
            ctx = self.state.context(events, dry_run=True)
            try:
                return export_inventory(ctx, sizes=True, on_section=lambda s: events.payload("section", s))
            finally:
                ctx.close()

        def on_event(ev) -> None:
            if isinstance(ev, Payload) and ev.kind == "section":
                self.selection.add_section(ev.data)

        def done(inv) -> None:
            self.inventory = inv
            self.loading.stop()
            self.loading_text.hide()
            self.next_btn.setEnabled(True)
            self.status.setText(self.selection.summary())

        self.state.tasks.start(work, done, lambda err: self.loading_text.setText(err), on_event)

    def _send(self) -> None:
        from distrohopper.transfer import session

        conn, self.connection = self.connection, None
        plan = self.selection.plan("export")
        inv = self.inventory
        self._show("run")
        self.runview.reset(_("Sending"))

        def work(events):
            ctx = self.state.context(events)
            try:
                return session.send(ctx, conn, plan, inv)
            finally:
                ctx.close()

        self.task = self.state.tasks.start(
            work, lambda out: self._finish("send", out), lambda err: self._fail("send", err), self.runview.on_event
        )

    # ------------------------------------------------------------ end

    def _finish(self, kind: str, outcome) -> None:
        self.runview.finish()
        self.wait_spin.stop()
        self.outcome = outcome
        self._show("done")
        sub = outcome.message
        if kind == "receive" and self.found is not None:
            sub = _("The copy of {host} is ready. Restore it now to choose what to bring back.").format(
                host=self.found.host
            )
        elif kind == "send" and outcome.status in ("ok", "warning"):
            sub = _("On the other computer, choose Restore it now.")
        self.result.show_outcome(outcome.status, outcome.report, headline_for(kind, outcome.status), sub)
        self.state.history_changed.emit()

    def _fail(self, kind: str, err: str) -> None:
        self.runview.finish()
        self.wait_spin.stop()
        self._show("done")
        self.result.show_outcome("error", Report(), headline_for(kind, "error"), err)
