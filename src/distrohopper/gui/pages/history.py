"""History: every copy, restore and transfer, with its report, log and undo."""

from __future__ import annotations

import html
import json
import os

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from distrohopper import APP_NAME, __version__
from distrohopper.core import fmt
from distrohopper.core.history import RunRecord
from distrohopper.core.i18n import _
from distrohopper.gui import icons
from distrohopper.gui.pages.overview import kind_title, status_text
from distrohopper.gui.state import AppState
from distrohopper.gui.widgets.core import AdaptiveSplit, EmptyState, Page, button, label, panel, status_color


def report_html(rec: RunRecord) -> str:
    rep = rec.report_obj()

    def block(title: str, notices) -> str:
        if not notices:
            return ""
        rows = "".join(f"<li>{html.escape(n.text)}</li>" for n in notices)
        return f"<h2>{html.escape(title)}</h2><ul>{rows}</ul>"

    steps = "".join(
        f"<tr><td>{html.escape(s.get('title', ''))}</td><td>{html.escape(str(s.get('status', '')))}</td>"
        f"<td>{fmt.duration(s.get('seconds', 0))}</td></tr>"
        for s in rep.steps
    )
    return f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>{html.escape(rec.title)}</title>
<style>body{{font:15px/1.5 Overpass,system-ui,sans-serif;max-width:46rem;margin:3rem auto;color:#1B2420;padding:0 1rem}}
h1{{font-size:1.5rem;margin-bottom:.2rem}}h2{{font-size:1.05rem;margin-top:2rem}}.meta{{color:#5C6964}}
table{{border-collapse:collapse;width:100%}}td{{border-bottom:1px solid #D2D9D5;padding:.35rem .5rem}}</style>
<h1>{html.escape(rec.title)}</h1>
<p class="meta">{html.escape(status_text(rec.status))}, {fmt.date_time(rec.started)}, {fmt.duration(rec.seconds)}.
{html.escape(rec.target)}</p>
{block(_("Something went wrong"), rep.errors)}{block(_("To do by hand"), rep.manual)}{block(_("To check"), rep.warnings)}
{block(_("Done"), rep.done)}
<h2>{html.escape(_("Steps"))}</h2><table>{steps}</table>
<p class="meta">{APP_NAME} {__version__}</p></html>"""


class HistoryPage(Page):
    def __init__(self, state: AppState, go):
        super().__init__(_("History"), _("Every copy, restore and transfer made on this computer, with what happened."))
        self.state = state
        self._undoing = False
        self.records: list[RunRecord] = []
        row = AdaptiveSplit()
        self.split = row
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([_("Operation"), _("When"), _("Result"), _("Took")])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setIconSize(QSize(18, 18))
        self.table.setAccessibleName(_("History"))
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.setMinimumSize(250, 130)
        row.addWidget(self.table)
        self.detail = panel()
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(18, 16, 18, 16)
        dl.setSpacing(8)
        self.d_title = label("", "section")
        dl.addWidget(self.d_title)
        self.d_meta = label("", "muted")
        dl.addWidget(self.d_meta)
        self.d_list = QListWidget()
        self.d_list.setWordWrap(True)
        self.d_list.setIconSize(QSize(18, 18))
        dl.addWidget(self.d_list, 1)
        actions = QHBoxLayout()
        self.undo_btn = button(_("Undo this restore"), self._undo, icon="undo")
        actions.addWidget(self.undo_btn)
        actions.addStretch(1)
        actions.addWidget(button(_("Open the log"), self._open_log, icon="report"))
        actions.addWidget(button(_("Save the report"), self._export, icon="open"))
        dl.addLayout(actions)
        self.detail_scroll = row.add_detail(self.detail)
        self.body.addWidget(row, 1)
        self.empty = EmptyState(
            "history",
            _("Nothing here yet"),
            _("Copies, restores and transfers will be listed here with their reports."),
        )
        self.body.addWidget(self.empty, 1)
        state.history_changed.connect(self.refresh)

    def entered(self) -> None:
        self.refresh()

    def busy(self) -> bool:
        return self._undoing

    def refresh(self) -> None:
        self.records = self.state.history.all(300)
        has = bool(self.records)
        self.split.setVisible(has)
        self.table.setVisible(has)
        self.detail.setVisible(has)
        self.empty.setVisible(not has)
        self.table.setRowCount(len(self.records))
        for r, rec in enumerate(self.records):
            name = QTableWidgetItem(
                icons.icon(
                    {"ok": "ok", "warning": "warning", "error": "error"}.get(rec.status, "skipped"),
                    status_color(rec.status),
                    18,
                ),
                f"{kind_title(rec.kind)}: {rec.title}",
            )
            cells = [
                name,
                QTableWidgetItem(fmt.date_time(rec.started)),
                QTableWidgetItem(status_text(rec.status)),
                QTableWidgetItem(fmt.duration(rec.seconds) if rec.finished else ""),
            ]
            for c, item in enumerate(cells):
                item.setData(Qt.ItemDataRole.UserRole, rec.id)
                self.table.setItem(r, c, item)
        if has and not self.table.selectedItems():
            self.table.selectRow(0)
        self._selected()

    def _record(self) -> RunRecord | None:
        items = self.table.selectedItems()
        if not items:
            return None
        rid = items[0].data(Qt.ItemDataRole.UserRole)
        return next((r for r in self.records if r.id == rid), None)

    def _selected(self) -> None:
        rec = self._record()
        if rec is None or self._undoing:
            return
        self.d_title.setText(rec.title)
        meta = [status_text(rec.status), fmt.date_time(rec.started)]
        if rec.target:
            meta.append(rec.target)
        self.d_meta.setText(", ".join(meta))
        self.d_list.clear()
        rep = rec.report_obj()
        for notices, icon_name, st in (
            (rep.errors, "error", "error"),
            (rep.manual, "todo", "manual"),
            (rep.warnings, "warning", "warning"),
            (rep.done, "ok", "ok"),
        ):
            for n in notices:
                self.d_list.addItem(QListWidgetItem(icons.icon(icon_name, status_color(st), 18), n.text))
        replaced = rec.details.get("replaced") or ""
        self.undo_btn.setVisible(rec.kind == "restore" and bool(replaced) and os.path.isdir(replaced))

    def _open_log(self) -> None:
        rec = self._record()
        if rec and os.path.isfile(rec.log):
            QDesktopServices.openUrl(QUrl.fromLocalFile(rec.log))

    def _export(self) -> None:
        rec = self._record()
        if rec is None:
            return
        path, file_filter = QFileDialog.getSaveFileName(
            self, _("Save the report"), os.path.expanduser(f"~/{rec.id}.html"), "HTML (*.html);;JSON (*.json)"
        )
        if path:
            as_json = file_filter.startswith("JSON") or path.lower().endswith(".json")
            if not os.path.splitext(path)[1]:
                path += ".json" if as_json else ".html"
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(rec.__dict__, ensure_ascii=False, indent=2) + "\n" if as_json else report_html(rec))
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _undo(self) -> None:
        from distrohopper.engine import runs

        rec = self._record()
        if rec is None or self._undoing:
            return
        if (
            QMessageBox.question(
                self,
                APP_NAME,
                _(
                    "Put back the files of the home that this restore replaced? Installed programs and "
                    "system settings stay as they are."
                ),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        def work(events):
            ctx = self.state.context(events)
            try:
                return runs.undo_restore(ctx, rec)
            finally:
                ctx.close()

        def done(_out) -> None:
            self._undoing = False
            self.undo_btn.setEnabled(True)
            self.state.history_changed.emit()
            if _out.status in ("ok", "warning"):
                QMessageBox.information(self, APP_NAME, _("The replaced files are back."))
            else:
                QMessageBox.warning(self, APP_NAME, _out.message or _("The undo was not completed."))

        def failed(err: str) -> None:
            self._undoing = False
            self.undo_btn.setEnabled(True)
            QMessageBox.warning(self, APP_NAME, err)

        self._undoing = True
        self.undo_btn.setEnabled(False)
        self.state.tasks.start(work, done, failed)
