"""The selection: sections and items with check boxes, sizes and an inspector that explains each choice."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath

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
    QVBoxLayout,
    QWidget,
)

from distrohopper.core import fmt
from distrohopper.core.i18n import _, ngettext
from distrohopper.core.model import PATH, Default, Inventory, Item, Plan, Section
from distrohopper.gui import icons, theme
from distrohopper.gui.widgets.core import button, label, panel

ROLE = Qt.ItemDataRole.UserRole
LOADED = Qt.ItemDataRole.UserRole + 1  # False: sub-items not loaded yet


class _Branch(QTreeWidgetItem):
    """A section or a folder of items: its tick follows the items under it. Qt's own gives no tick at all
    as soon as one row under it cannot be ticked (a thing to do by hand); this one leaves such rows out."""

    def data(self, column: int, role: int):
        if (
            role == Qt.ItemDataRole.CheckStateRole
            and column == 0
            and self.flags() & Qt.ItemFlag.ItemIsAutoTristate
            and self.childCount()
        ):
            states = set()
            for i in range(self.childCount()):
                value = self.child(i).data(0, role)
                if value is not None:
                    states.add(Qt.CheckState(value))
            if len(states) == 1:
                return states.pop().value
            if states:
                return Qt.CheckState.PartiallyChecked.value
        return super().data(column, role)


@dataclass
class _Folder:
    """Items with a path (``data[PATH]``), arranged by the folders they are in."""

    path: str = ""
    folders: dict[str, _Folder] = field(default_factory=dict)
    items: list[Item] = field(default_factory=list)

    @classmethod
    def of(cls, items: list[Item]) -> _Folder:
        root = cls()
        for item in items:
            folder = root
            for part in PurePosixPath(item.data[PATH]).parent.parts:
                inner = str(PurePosixPath(folder.path, part)) if folder.path else part
                folder = folder.folders.setdefault(part, cls(inner))
            folder.items.append(item)
        return root

    def all_items(self) -> list[Item]:
        return self.items + [i for f in self.folders.values() for i in f.all_items()]

    def squeezed(self) -> _Folder:
        """The folder, or the first one under it that holds more than a single folder: ``/etc/fonts/conf.d``
        is one row, not three."""
        folder = self
        while not folder.items and len(folder.folders) == 1:
            folder = next(iter(folder.folders.values()))
        return folder


def _relative(path: str, base: str) -> str:
    return str(PurePosixPath(path).relative_to(base)) if base else path


class Inspector(QWidget):
    switch = Signal()  # the user asked to use the alternative of the item shown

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
        self.note = label("", selectable=True)
        self.alt_note = label("", "muted")
        self.alt_button = button("", self.switch.emit, role="link")
        self.ident = label("", "mono", selectable=True)
        for w in (self.kind, self.title, self.size, self.note, self.alt_note):
            lay.addWidget(w)
        lay.addWidget(self.alt_button, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(self.ident)
        lay.addStretch(1)
        self.setMinimumWidth(250)
        self.show_hint()

    def _alternative(self, mine: str = "", other: str = "", text: str = "") -> None:
        """``text``: what the pair of items means, when it is not two ways to install a program."""
        self.alt_note.setVisible(bool(other))
        self.alt_button.setVisible(bool(other))
        if other:
            self.alt_note.setText(
                text
                or _(
                    "Two ways to install it: {mine} or {other}. Only one is used: ticking one unticks the other."
                ).format(mine=mine, other=other)
            )
            self.alt_button.setText(_("Use instead: {other}").format(other=other))

    def show_hint(self) -> None:
        self._alternative()
        self.kind.setText("")
        self.title.setText(_("Pick an item"))
        self.size.setText("")
        self.note.setText(_("Select an item to see what it holds and why it is chosen or not."))
        self.ident.setText("")

    def show_section(self, section: Section, size: int) -> None:
        self._alternative()
        self.kind.setText(_("Section"))
        self.title.setText(section.title)
        self.size.setText(_("{size} selected").format(size=fmt.size(size)) if size else "")
        self.note.setText(section.description)
        self.ident.setText(section.id)

    def show_folder(self, section: Section, path: str, count: int, size: int) -> None:
        self._alternative()
        self.kind.setText(section.title)
        self.title.setText(path.rstrip("/") + "/")
        self.size.setText(_("{size} selected").format(size=fmt.size(size)) if size else "")
        self.note.setText(
            ngettext(
                "{n} file in this folder: its box turns them all on or off at once.",
                "{n} files in this folder: its box turns them all on or off at once.",
                count,
            ).format(n=count)
        )
        self.ident.setText("")

    def show_item(self, section: Section, item: Item, alternative: tuple[str, str, str] | None = None) -> None:
        """``alternative``: (how this item does it, how its alternative does, what the pair means), when it has one."""
        self._alternative(*(alternative or ()))
        self.kind.setText(section.title)
        self.title.setText(item.label)
        self.size.setText(fmt.size(item.size) if item.size else "")
        if item.default == Default.INFO:
            self.note.setText(item.note or _("To do by hand: this cannot be done automatically."))
        else:
            self.note.setText(item.note or section.description)
        self.ident.setText(f"{section.id}/{item.id}")


class SelectionView(QWidget):
    """Sections and items with check boxes. Items marked ``data["children"]`` open into sub-items on demand
    (folders into their subfolders), so a part of a folder can be chosen. Items with a path (``data[PATH]``)
    are shown in the folders they are in, each with a box for all of its files."""

    changed = Signal()
    reset = Signal()  # the user went back to the recommended choices: the page forgets what it remembered

    def __init__(self, empty_text: str = ""):
        super().__init__()
        self.sections: dict[str, tuple[Section, QTreeWidgetItem]] = {}
        self.extra: dict[tuple[str, str], Item] = {}  # sub-items loaded on demand
        self.nodes: dict[tuple[str, str], QTreeWidgetItem] = {}
        self.groups: list[QTreeWidgetItem] = []  # folders of items with a path
        # children_provider(section, item) -> sub-items; sizes_provider(section, ids, done) fills sizes later.
        self.children_provider: Callable[[str, str], list[Item]] | None = None
        self.sizes_provider: Callable[[str, list[str], Callable[[dict[str, int]], None]], None] | None = None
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
        reset = button(_("Reset the choices"), self.reset_choices, icon="undo")
        reset.setToolTip(_("Go back to the recommended choices and forget the ones remembered from last time."))
        tools.addWidget(reset)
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
        self.tree.itemExpanded.connect(self._expanded)
        split.addWidget(self.tree)
        self.inspector = Inspector()
        self.inspector.switch.connect(self._switch_to_alternative)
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
        self.extra.clear()
        self.nodes.clear()
        self.groups.clear()
        self.inspector.show_hint()

    def _node(self, section_id: str, item: Item, checked: bool, text: str = "") -> QTreeWidgetItem:
        """``text``: what the row says when it is not the label, as for a file inside its folder."""
        t = theme.tokens()
        node = QTreeWidgetItem([text or item.label, fmt.size(item.size) if item.size else ""])
        node.setData(0, ROLE, ("item", section_id, item.id))
        node.setData(1, ROLE, item.size or 0)
        node.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        node.setToolTip(0, item.label if text else (item.note or item.label))
        if item.default == Default.INFO:
            node.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            node.setIcon(0, icons.icon("info", t.muted, 16))
            node.setForeground(0, self.palette().placeholderText())
        else:
            node.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            node.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            if item.data.get("children") and self.children_provider is not None:
                placeholder = QTreeWidgetItem([_("Loading..."), ""])
                placeholder.setData(0, ROLE, ("placeholder", section_id, item.id))
                placeholder.setFlags(Qt.ItemFlag.ItemIsEnabled)
                node.addChild(placeholder)
                node.setData(0, LOADED, False)
        self.nodes[(section_id, item.id)] = node
        return node

    def add_section(self, section: Section, plan: Plan | None = None) -> None:
        self.tree.blockSignals(True)
        top = _Branch([section.title, ""])
        f = theme.font(13, QFont.Weight.DemiBold)
        top.setFont(0, f)
        top.setData(0, ROLE, ("section", section.id, ""))
        top.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        def on(item: Item) -> bool:
            return plan.has(section.id, item.id) if plan else (section.default_on and item.default == Default.ON)

        with_path = [item for item in section.items if item.data.get(PATH)]
        folders = _Folder.of(with_path) if len(with_path) > 1 else None
        for item in section.items:
            if folders is None or not item.data.get(PATH):
                top.addChild(self._node(section.id, item, on(item)))
            elif item is with_path[0]:  # the folders go where the first file was
                self._add_folder(top, section.id, folders, "", on)
        if section.selectable:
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
        for group in self.groups:
            if group.parent() is top:  # the first level of folders open, the ones inside closed
                group.setExpanded(True)
        self.sections[section.id] = (section, top)
        if plan is not None:
            for node in self._item_children(top):
                self._apply_nested(node, plan)
        self._settle()
        self.tree.blockSignals(False)
        self._refresh()

    def _add_folder(
        self, parent: QTreeWidgetItem, section_id: str, folder: _Folder, base: str, on: Callable[[Item], bool]
    ) -> None:
        """Put under ``parent`` the folders and files of ``folder``; ``base``: the path ``parent`` stands for.
        A folder with a single file in it is no folder: the file goes straight under ``parent``."""
        for sub in sorted((f.squeezed() for f in folder.folders.values()), key=lambda f: f.path.lower()):
            files = sub.all_items()
            if len(files) == 1:
                self._add_file(parent, section_id, files[0], base, on)
                continue
            name = _relative(sub.path, base).rstrip("/") + "/"
            group = _Branch(
                [ngettext("{path} ({n} file)", "{path} ({n} files)", len(files)).format(path=name, n=len(files)), ""]
            )
            group.setData(0, ROLE, ("group", section_id, sub.path))
            group.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            group.setToolTip(0, sub.path)
            group.setIcon(0, icons.icon("folder", theme.tokens().muted, 16))
            group.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsAutoTristate
            )
            parent.addChild(group)
            self.groups.append(group)
            self._add_folder(group, section_id, sub, sub.path, on)
        for item in sorted(folder.items, key=lambda i: str(i.data[PATH]).lower()):
            self._add_file(parent, section_id, item, base, on)

    def _add_file(
        self, parent: QTreeWidgetItem, section_id: str, item: Item, base: str, on: Callable[[Item], bool]
    ) -> None:
        path = str(item.data[PATH])
        name = _relative(path, base)
        text = name + item.label[len(path) :] if item.label.startswith(path) else item.label
        parent.addChild(self._node(section_id, item, on(item), text))

    # ------------------------------------------------------------ sub-items loaded on demand

    def _expanded(self, node: QTreeWidgetItem) -> None:
        data = node.data(0, ROLE)
        if data and data[0] == "item" and node.data(0, LOADED) is False:
            self.tree.blockSignals(True)
            self._load(node)
            self.tree.blockSignals(False)
            self._refresh()

    def _load(self, node: QTreeWidgetItem) -> None:
        _kind, section_id, item_id = node.data(0, ROLE)
        if node.data(0, LOADED) is not False or self.children_provider is None:
            return
        checked = node.checkState(0) == Qt.CheckState.Checked
        node.takeChildren()
        children = self.children_provider(section_id, item_id)
        for child in children:
            self.extra[(section_id, child.id)] = child
            node.addChild(self._node(section_id, child, checked))
        node.setData(0, LOADED, True)
        if children:
            node.setFlags(node.flags() | Qt.ItemFlag.ItemIsAutoTristate)
        pending = [c.id for c in children if c.size is None]
        if pending and self.sizes_provider is not None:
            self.sizes_provider(section_id, pending, lambda sizes, s=section_id: self._sizes_arrived(s, sizes))

    def _sizes_arrived(self, section_id: str, sizes: dict[str, int]) -> None:
        self.tree.blockSignals(True)
        for item_id, size in sizes.items():
            node = self.nodes.get((section_id, item_id))
            item = self.extra.get((section_id, item_id))
            if node is None:
                continue
            try:
                node.setText(1, fmt.size(size) if size else "")
                node.setData(1, ROLE, size or 0)
            except RuntimeError:  # the tree was cleared meanwhile
                continue
            if item is not None:
                item.size = size
        self.tree.blockSignals(False)
        self._refresh()

    def _item_children(self, node: QTreeWidgetItem) -> list[QTreeWidgetItem]:
        """The items that can be ticked right under ``node``, those in its folders included."""
        out = []
        for i in range(node.childCount()):
            child = node.child(i)
            data = child.data(0, ROLE)
            if data and data[0] == "group":
                out.extend(self._item_children(child))
            elif data and data[0] == "item" and child.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                out.append(child)
        return out

    def _count_files(self, node: QTreeWidgetItem) -> int:
        return sum(self._count_files(r) if r.data(0, ROLE)[0] == "group" else 1 for r in self._rows(node))

    def _rows(self, node: QTreeWidgetItem) -> list[QTreeWidgetItem]:
        """The rows right under ``node`` that the search can show or hide: items, things to know, folders."""
        rows = [node.child(i) for i in range(node.childCount())]
        return [r for r in rows if (r.data(0, ROLE) or ("",))[0] in ("item", "group")]

    def _apply_nested(self, node: QTreeWidgetItem, plan: Plan) -> None:
        """Open the items for which the plan chose only some sub-items, and tick those."""
        _kind, section_id, item_id = node.data(0, ROLE)
        chosen = plan.selected.get(section_id, []) + plan.excluded.get(section_id, [])
        if not any(c.startswith(item_id + "/") for c in chosen):
            return
        self._load(node)
        for child in self._item_children(node):
            child_id = child.data(0, ROLE)[2]
            if any(c.startswith(child_id + "/") for c in chosen):
                child.setCheckState(0, Qt.CheckState.Unchecked)
                self._apply_nested(child, plan)
            else:
                child.setCheckState(
                    0, Qt.CheckState.Checked if plan.has(section_id, child_id) else Qt.CheckState.Unchecked
                )

    def _top_items(self):
        for _sid, (_section, top) in self.sections.items():
            yield from self._item_children(top)

    def _effective(self, node: QTreeWidgetItem) -> list[QTreeWidgetItem]:
        """The nodes that the selection really saves under ``node``: whole items, or chosen sub-items."""
        state = node.checkState(0)
        if state == Qt.CheckState.Checked:
            return [node]
        if state == Qt.CheckState.PartiallyChecked:
            return [n for child in self._item_children(node) for n in self._effective(child)]
        return []

    # ------------------------------------------------------------ results

    def plan(self, action: str) -> Plan:
        plan = Plan(action)

        def walk(node: QTreeWidgetItem) -> None:
            _kind, sec, item_id = node.data(0, ROLE)
            state = node.checkState(0)
            if state == Qt.CheckState.PartiallyChecked and node.data(0, LOADED):
                plan.select(sec, item_id, False)
                for child in self._item_children(node):
                    walk(child)
            else:
                plan.select(sec, item_id, state == Qt.CheckState.Checked)

        for node in self._top_items():
            walk(node)
        return plan

    def apply(self, plan: Plan) -> None:
        self.tree.blockSignals(True)
        for node in self._top_items():
            _kind, sec, item_id = node.data(0, ROLE)
            if sec in plan.selected or sec in plan.excluded:
                node.setCheckState(0, Qt.CheckState.Checked if plan.has(sec, item_id) else Qt.CheckState.Unchecked)
                self._apply_nested(node, plan)
        self._settle()
        self.tree.blockSignals(False)
        self._refresh()

    def selected(self) -> tuple[int, int]:
        """(count, bytes) of what the selection saves; a partly chosen folder counts its chosen parts."""
        chosen = [n for node in self._top_items() for n in self._effective(node)]
        return len(chosen), sum(n.data(1, ROLE) or 0 for n in chosen)

    # ------------------------------------------------------------ actions

    def reset_choices(self) -> None:
        """Every section and item as a fresh inventory gives it, sub-items included, with no memory."""
        sections = [section for section, _top in self.sections.values()]
        self.apply(Plan.from_inventory(Inventory("export", sections=sections)))
        self.reset.emit()

    def _all(self, on: bool) -> None:
        self.tree.blockSignals(True)
        for node in self._top_items():
            if not node.isHidden():
                node.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self._settle()
        self.tree.blockSignals(False)
        self._refresh()

    def _filter(self, text: str) -> None:
        text = text.strip().lower()

        def matches(node: QTreeWidgetItem) -> bool:
            return not text or text in node.text(0).lower() or text in (node.toolTip(0) or "").lower()

        def show(node: QTreeWidgetItem, everything: bool = False) -> bool:
            """``everything``: the folder it is in was found, so all of its content is shown."""
            whole = everything or (bool(text) and node.data(0, ROLE)[0] == "group" and matches(node))
            visible_children = [show(c, whole) for c in self._rows(node)]
            ok = whole or matches(node) or any(visible_children)
            node.setHidden(not ok)
            if text and any(visible_children):
                node.setExpanded(True)
            return ok

        for _sid, (section, top) in self.sections.items():
            visible = [show(child) for child in self._rows(top)]
            top.setHidden(bool(text) and not any(visible) and text not in section.title.lower())
            if text and any(visible):
                top.setExpanded(True)

    def _on_change(self, node: QTreeWidgetItem | None = None, _column: int = 0) -> None:
        if node is not None and node.checkState(0) == Qt.CheckState.Checked:
            other = self._alt_node(node)
            if other is not None and other.checkState(0) != Qt.CheckState.Unchecked:
                other.setCheckState(0, Qt.CheckState.Unchecked)
        self._timer.start()

    # ------------------------------------------------------------ alternatives (two ways to do one thing, one is used)

    def _item(self, section_id: str, item_id: str) -> Item | None:
        entry = self.sections.get(section_id)
        return (entry[0].item(item_id) if entry else None) or self.extra.get((section_id, item_id))

    def _alt_node(self, node: QTreeWidgetItem) -> QTreeWidgetItem | None:
        data = node.data(0, ROLE)
        if not data or data[0] != "item":
            return None
        item = self._item(data[1], data[2])
        alt = item.alternative if item else None
        other = self.nodes.get(alt) if alt else None
        if other is None or not other.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            return None
        return other

    def _settle(self) -> None:
        """After a change of many items at once, keep only one item of each pair: the recommended one."""
        for (sec, item_id), node in list(self.nodes.items()):
            if node.checkState(0) != Qt.CheckState.Checked:
                continue
            other = self._alt_node(node)
            if other is None or other.checkState(0) != Qt.CheckState.Checked:
                continue
            item = self._item(sec, item_id)
            other_item = self._item(*other.data(0, ROLE)[1:])
            keep = item is not None and (
                item.default == Default.ON or other_item is None or other_item.default != Default.ON
            )
            (other if keep else node).setCheckState(0, Qt.CheckState.Unchecked)

    def _via(self, section_id: str, item: Item) -> str:
        return str(item.data.get("via") or self.sections[section_id][0].title)

    def _switch_to_alternative(self) -> None:
        node = self.tree.currentItem()
        other = self._alt_node(node) if node is not None else None
        if other is None:
            return
        other.setCheckState(0, Qt.CheckState.Checked)  # unticks the current one through _on_change
        if other.parent() is not None:
            other.parent().setExpanded(True)
        self.tree.setCurrentItem(other)
        self.tree.scrollToItem(other)

    def _refresh(self) -> None:
        self.tree.blockSignals(True)
        for _sid, (_section, top) in self.sections.items():
            total = sum(n.data(1, ROLE) or 0 for child in self._item_children(top) for n in self._effective(child))
            top.setText(1, fmt.size(total) if total else "")
        for group in self.groups:
            total = sum(n.data(1, ROLE) or 0 for child in self._item_children(group) for n in self._effective(child))
            group.setText(1, fmt.size(total) if total else "")
        self.tree.blockSignals(False)
        self.changed.emit()

    def _on_current(self, node: QTreeWidgetItem | None, _prev=None) -> None:
        if node is None:
            self.inspector.show_hint()
            return
        kind, sec, item_id = node.data(0, ROLE)
        section = self.sections[sec][0]
        if kind == "section":
            total = sum(n.data(1, ROLE) or 0 for child in self._item_children(node) for n in self._effective(child))
            self.inspector.show_section(section, total)
        elif kind == "group":
            total = sum(n.data(1, ROLE) or 0 for child in self._item_children(node) for n in self._effective(child))
            self.inspector.show_folder(section, item_id, self._count_files(node), total)
        elif kind == "item":
            item = section.item(item_id) or self.extra.get((sec, item_id))
            if item:
                other = self._alt_node(node) if item.default != Default.INFO else None
                alternative = None
                if other is not None:
                    other_sec, other_id = other.data(0, ROLE)[1:]
                    other_item = self._item(other_sec, other_id)
                    if other_item is not None:
                        alternative = (
                            self._via(sec, item),
                            self._via(other_sec, other_item),
                            str(item.data.get("alt_note") or ""),
                        )
                self.inspector.show_item(section, item, alternative)

    def summary(self) -> str:
        n, size = self.selected()
        text = ngettext("{n} item", "{n} items", n).format(n=n)
        return text + (f", {fmt.size(size)}" if size else "")
