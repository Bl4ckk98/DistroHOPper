"""The selection: sections and items with check boxes, sizes and an inspector that explains each choice."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
    QVBoxLayout,
    QWidget,
)

from distrohopper.core import fmt
from distrohopper.core.i18n import _, ngettext
from distrohopper.core.model import Default, Item, Plan, Section
from distrohopper.gui import icons, theme
from distrohopper.gui.widgets.core import button, label, panel

ROLE = Qt.ItemDataRole.UserRole


class Inspector(QWidget):
    def __init__(self):
        super().__init__()
        frame = panel("inspector")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(8)
        self.kind = label("", "caption")
        self.title = label("", "section")
        self.size = label("", "muted")
        self.note = label("")
        self.ident = label("", "mono", selectable=True)
        for w in (self.kind, self.title, self.size, self.note, self.ident):
            lay.addWidget(w)
        lay.addStretch(1)
        self.setMinimumWidth(250)
        self.show_hint()

    def show_hint(self) -> None:
        self.kind.setText("")
        self.title.setText(_("Pick an item"))
        self.size.setText("")
        self.note.setText(_("Select an item to see what it holds and why it is chosen or not."))
        self.ident.setText("")

    def show_section(self, section: Section, size: int) -> None:
        self.kind.setText(_("Section"))
        self.title.setText(section.title)
        self.size.setText(_("{size} selected").format(size=fmt.size(size)) if size else "")
        self.note.setText(section.description)
        self.ident.setText(section.id)

    def show_item(self, section: Section, item: Item) -> None:
        self.kind.setText(section.title)
        self.title.setText(item.label)
        self.size.setText(fmt.size(item.size) if item.size else "")
        if item.default == Default.INFO:
            self.note.setText(item.note or _("To do by hand: this cannot be done automatically."))
        else:
            self.note.setText(item.note or section.description)
        self.ident.setText(f"{section.id}/{item.id}")


class SelectionView(QWidget):
    changed = Signal()

    def __init__(self, empty_text: str = ""):
        super().__init__()
        self.sections: dict[str, tuple[Section, QTreeWidgetItem]] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText(_("Search the items"))
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search", theme.tokens().muted, 16), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self._filter)
        tools.addWidget(self.search, 1)
        tools.addWidget(button(_("Recommended"), self.recommended))
        tools.addWidget(button(_("All"), lambda: self._all(True)))
        tools.addWidget(button(_("None"), lambda: self._all(False)))
        lay.addLayout(tools)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels([_("Item"), _("Size")])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setStretchLastSection(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setAccessibleName(_("Items to choose"))
        self.tree.itemChanged.connect(self._on_change)
        self.tree.currentItemChanged.connect(self._on_current)
        split.addWidget(self.tree)
        self.inspector = Inspector()
        split.addWidget(self.inspector)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([640, 280])
        lay.addWidget(split, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._refresh)
        self.empty_text = empty_text

    # ------------------------------------------------------------ content

    def clear(self) -> None:
        self.tree.clear()
        self.sections.clear()
        self.inspector.show_hint()

    def add_section(self, section: Section, plan: Plan | None = None) -> None:
        t = theme.tokens()
        self.tree.blockSignals(True)
        top = QTreeWidgetItem([section.title, ""])
        f = theme.font(13, QFont.Weight.DemiBold)
        top.setFont(0, f)
        top.setData(0, ROLE, ("section", section.id, ""))
        top.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        selectable = section.selectable
        for item in section.items:
            child = QTreeWidgetItem([item.label, fmt.size(item.size) if item.size else ""])
            child.setData(0, ROLE, ("item", section.id, item.id))
            child.setData(1, ROLE, item.size or 0)
            child.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            child.setToolTip(0, item.note or item.label)
            if item.default == Default.INFO:
                child.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                child.setIcon(0, icons.icon("info", t.muted, 16))
                child.setForeground(0, self.palette().placeholderText())
            else:
                child.setFlags(
                    Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable
                )
                on = plan.has(section.id, item.id) if plan else (section.default_on and item.default == Default.ON)
                child.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            top.addChild(child)
        if selectable:
            top.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsAutoTristate
            )
        else:
            top.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        self.tree.addTopLevelItem(top)
        top.setExpanded(len(section.items) <= 8)
        self.sections[section.id] = (section, top)
        self.tree.blockSignals(False)
        self._refresh()

    def _children(self):
        it = QTreeWidgetItemIterator(self.tree)
        while it.value():
            node = it.value()
            data = node.data(0, ROLE)
            if data and data[0] == "item" and node.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                yield node, data[1], data[2]
            it += 1

    def plan(self, action: str) -> Plan:
        plan = Plan(action)
        for node, sec, item in self._children():
            plan.select(sec, item, node.checkState(0) == Qt.CheckState.Checked)
        return plan

    def apply(self, plan: Plan) -> None:
        self.tree.blockSignals(True)
        for node, sec, item in self._children():
            if sec in plan.selected or sec in plan.excluded:
                node.setCheckState(0, Qt.CheckState.Checked if plan.has(sec, item) else Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._refresh()

    def selected(self) -> tuple[int, int]:
        """(count, bytes) of the checked items."""
        n = size = 0
        for node, _sec, _item in self._children():
            if node.checkState(0) == Qt.CheckState.Checked:
                n += 1
                size += node.data(1, ROLE) or 0
        return n, size

    # ------------------------------------------------------------ actions

    def recommended(self) -> None:
        self.tree.blockSignals(True)
        for node, sec, item_id in self._children():
            section = self.sections[sec][0]
            item = section.item(item_id)
            on = bool(item) and section.default_on and item.default == Default.ON
            node.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._refresh()

    def _all(self, on: bool) -> None:
        self.tree.blockSignals(True)
        for node, _sec, _item in self._children():
            if not node.isHidden():
                node.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._refresh()

    def _filter(self, text: str) -> None:
        text = text.strip().lower()
        for _sid, (section, top) in self.sections.items():
            visible = 0
            for i in range(top.childCount()):
                child = top.child(i)
                ok = not text or text in child.text(0).lower() or text in (child.toolTip(0) or "").lower()
                child.setHidden(not ok)
                visible += ok
            top.setHidden(bool(text) and visible == 0 and text not in section.title.lower())
            if text and visible:
                top.setExpanded(True)

    def _on_change(self, *_args) -> None:
        self._timer.start()

    def _refresh(self) -> None:
        self.tree.blockSignals(True)
        for _sid, (_section, top) in self.sections.items():
            total = 0
            for i in range(top.childCount()):
                child = top.child(i)
                if child.flags() & Qt.ItemFlag.ItemIsUserCheckable and child.checkState(0) == Qt.CheckState.Checked:
                    total += child.data(1, ROLE) or 0
            top.setText(1, fmt.size(total) if total else "")
        self.tree.blockSignals(False)
        self.changed.emit()

    def _on_current(self, node: QTreeWidgetItem | None, _prev=None) -> None:
        if node is None:
            self.inspector.show_hint()
            return
        kind, sec, item_id = node.data(0, ROLE)
        section = self.sections[sec][0]
        if kind == "section":
            total = sum(
                node.child(i).data(1, ROLE) or 0
                for i in range(node.childCount())
                if node.child(i).flags() & Qt.ItemFlag.ItemIsUserCheckable
                and node.child(i).checkState(0) == Qt.CheckState.Checked
            )
            self.inspector.show_section(section, total)
        else:
            item = section.item(item_id)
            if item:
                self.inspector.show_item(section, item)

    def summary(self) -> str:
        n, size = self.selected()
        text = ngettext("{n} item", "{n} items", n).format(n=n)
        return text + (f", {fmt.size(size)}" if size else "")
