"""Overview: the state of the copies and of this computer."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout

from distrohopper.core import fmt
from distrohopper.core.i18n import _
from distrohopper.gui import icons
from distrohopper.gui.state import AppState
from distrohopper.gui.widgets.core import Facts, Page, button, label, panel, status_color


def kind_title(kind: str) -> str:
    return {
        "backup": _("Copy"),
        "restore": _("Restore"),
        "preview": _("Preview"),
        "send": _("Sent"),
        "receive": _("Received"),
        "verify": _("Check"),
    }.get(kind, kind)


def status_text(status: str) -> str:
    return {
        "ok": _("completed"),
        "warning": _("completed, with something to check"),
        "error": _("not completed"),
        "cancelled": _("stopped"),
        "postponed": _("postponed"),
        "running": _("running"),
    }.get(status, status)


class OverviewPage(Page):
    def __init__(self, state: AppState, go):
        super().__init__(_("Overview"), _("The state of your copies and of this computer."))
        self.state = state
        self.go = go
        self.header.add_action(button(_("Restore"), lambda: go("restore"), icon="restore"))
        self.header.add_action(button(_("Back up now"), lambda: go("backup"), role="primary", icon="backup"))

        row = QHBoxLayout()
        row.setSpacing(16)
        last = panel()
        ll = QVBoxLayout(last)
        ll.setContentsMargins(22, 20, 22, 20)
        ll.setSpacing(8)
        ll.addWidget(label(_("Last copy of this computer"), "caption"))
        self.last_title = label("", "title")
        ll.addWidget(self.last_title)
        self.last_where = label("", "mono", selectable=True)
        ll.addWidget(self.last_where)
        self.last_detail = label("", "muted")
        ll.addWidget(self.last_detail)
        ll.addSpacing(10)
        self.next_line = label("", "")
        ll.addWidget(self.next_line)
        self.schedule_link = button(_("Schedule the copy"), lambda: go("schedule"), role="link")
        ll.addWidget(self.schedule_link, 0, Qt.AlignmentFlag.AlignLeft)
        ll.addStretch(1)
        row.addWidget(last, 3)

        machine = panel()
        ml = QVBoxLayout(machine)
        ml.setContentsMargins(22, 20, 22, 20)
        ml.setSpacing(12)
        ml.addWidget(label(_("This computer"), "caption"))
        self.facts = Facts()
        ml.addWidget(self.facts)
        ml.addStretch(1)
        row.addWidget(machine, 2)
        self.body.addLayout(row)

        self.body.addWidget(label(_("Recent activity"), "section"))
        self.recent = QListWidget()
        self.recent.setIconSize(QSize(18, 18))
        self.recent.setAccessibleName(_("Recent activity"))
        self.recent.itemActivated.connect(lambda _i: go("history"))
        self.body.addWidget(self.recent)
        self.body.addStretch(1)
        state.system_ready.connect(self.refresh)
        state.history_changed.connect(self.refresh)

    def entered(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        st = self.state
        last = next((r for r in st.history.all(100) if r.kind == "backup" and r.status in ("ok", "warning")), None)
        if last:
            where = last.details.get("copy") or last.target
            disk = where.rstrip("/").rsplit("/", 2)[-2] if where.count("/") >= 2 else where
            self.last_title.setText(_("{when}, on {disk}").format(when=fmt.when(last.finished).capitalize(), disk=disk))
            self.last_where.setText(where)
            self.last_where.show()
            kind = _("Encrypted repository") if last.details.get("backend") == "restic" else _("Mirror copy")
            parts = [kind]
            if last.details.get("estimate"):
                parts.append(_("{size} written").format(size=fmt.size(last.details["estimate"])))
            parts.append(_("took {time}").format(time=fmt.duration(last.seconds)))
            parts.append(_("everything was saved") if last.status == "ok" else _("something to check, see History"))
            self.last_detail.setText(", ".join(parts) + ".")
        else:
            self.last_title.setText(_("No copy yet"))
            self.last_where.hide()
            self.last_detail.setText(
                _("Make the first copy on an external disk, a second internal disk or a server reachable by SSH.")
            )
        scheduled = [j for j in st.jobs.all() if j.schedule != "off"]
        if scheduled:
            j = scheduled[0]
            every = {"daily": _("every day"), "weekly": _("every week"), "monthly": _("every month")}.get(
                j.schedule, j.schedule
            )
            self.next_line.setText(
                _("Scheduled copy: {name}, {every}, to {target}.").format(name=j.name, every=every, target=j.target)
            )
            self.schedule_link.setText(_("Manage scheduled copies"))
        else:
            self.next_line.setText(_("No scheduled copy: the copy is updated only when you start it."))
            self.schedule_link.setText(_("Schedule the copy"))
        self.facts.clear()
        if st.system:
            s = st.system
            self.facts.add(_("Name"), s.host)
            self.facts.add(_("System"), s.distro_name)
            desktop = " ".join(x for x in (s.desktop.split(":")[0], s.desktop_version) if x) or _("unknown")
            self.facts.add(_("Desktop"), desktop)
            pm = s.package_manager + (_(" (image-based system)") if s.atomic else "")
            self.facts.add(_("Packages"), pm)
            self.facts.add(_("Home"), s.home, mono=True)
            self.facts.add(
                _("Frozen copies"), _("available (btrfs)") if st.extra.get("snapshot") else _("not available")
            )
            self.facts.add(_("Encrypted copies"), _("ready (restic)") if st.restic else _("restic not installed"))
        else:
            self.facts.add(_("System"), _("Looking at this computer..."))
        self.recent.clear()
        for rec in st.history.all(8)[:8]:
            text = _("{kind} {status}, {when}").format(
                kind=kind_title(rec.kind), status=status_text(rec.status), when=fmt.when(rec.started)
            )
            if rec.target:
                text += f"  {rec.target}"
            icon_name = {"ok": "ok", "warning": "warning", "error": "error"}.get(rec.status, "skipped")
            self.recent.addItem(QListWidgetItem(icons.icon(icon_name, status_color(rec.status), 18), text))
        if self.recent.count() == 0:
            item = QListWidgetItem(_("Nothing yet: copies, restores and transfers will be listed here."))
            item.setForeground(self.palette().placeholderText())
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.recent.addItem(item)
        rows = max(1, self.recent.count())
        self.recent.setFixedHeight(min(rows, 8) * 34 + 12)
