"""What can be saved or restored (inventory) and what the user chose (plan)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import IntEnum
from typing import Any


class Default(IntEnum):
    """Initial state of an item in the selection."""

    OFF = 0
    ON = 1
    INFO = -1  # not selectable: something the user has to know or do by hand


class Group:
    """How sections are grouped in the interface."""

    DATA = "data"
    APPS = "apps"
    SYSTEM = "system"


ALT = "alt"  # Item.data key: "section/item" of the same thing done another way; at most one of the two is chosen
PATH = "path"  # Item.data key: the file the item stands for; the selection shows such items in a tree of folders


@dataclass
class Item:
    id: str
    label: str
    size: int | None = None
    default: Default = Default.ON
    note: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def alternative(self) -> tuple[str, str] | None:
        """(section, item) of the alternative to this item, if it has one."""
        section, _sep, item = str(self.data.get(ALT) or "").partition("/")
        return (section, item) if section and item else None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["default"] = int(self.default)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Item:
        return cls(
            id=d["id"],
            label=d.get("label", d["id"]),
            size=d.get("size"),
            default=Default(int(d.get("default", 1))),
            note=d.get("note", ""),
            data=dict(d.get("data") or {}),
        )


@dataclass
class Section:
    """One category of the inventory, with its items."""

    id: str
    title: str
    description: str
    group: str = Group.DATA
    default_on: bool = True
    items: list[Item] = field(default_factory=list)

    def add(self, item: Item) -> Item:
        self.items.append(item)
        return item

    def item(self, item_id: str) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)

    @property
    def selectable(self) -> list[Item]:
        return [i for i in self.items if i.default != Default.INFO]

    @property
    def size(self) -> int:
        return sum(i.size or 0 for i in self.items if i.default == Default.ON)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "group": self.group,
            "default_on": self.default_on,
            "items": [i.to_dict() for i in self.items],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Section:
        return cls(
            id=d["id"],
            title=d.get("title", d["id"]),
            description=d.get("description", ""),
            group=d.get("group", Group.DATA),
            default_on=bool(d.get("default_on", True)),
            items=[Item.from_dict(i) for i in d.get("items", [])],
        )


@dataclass
class Inventory:
    kind: str  # "export" or "restore"
    info: dict[str, str] = field(default_factory=dict)
    notices: list[str] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)

    def section(self, section_id: str) -> Section | None:
        return next((s for s in self.sections if s.id == section_id), None)

    def item(self, section_id: str, item_id: str) -> Item | None:
        s = self.section(section_id)
        return s.item(item_id) if s else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "info": self.info,
            "notices": self.notices,
            "sections": [s.to_dict() for s in self.sections],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Inventory:
        return cls(
            kind=d.get("kind", "export"),
            info=dict(d.get("info") or {}),
            notices=list(d.get("notices") or []),
            sections=[Section.from_dict(s) for s in d.get("sections", [])],
        )


@dataclass
class Plan:
    """The user's choices: for each chosen section, the chosen and the excluded items."""

    action: str  # "export" or "restore"
    selected: dict[str, list[str]] = field(default_factory=dict)
    excluded: dict[str, list[str]] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def categories(self) -> list[str]:
        return [c for c, items in self.selected.items() if items]

    def has_category(self, category: str) -> bool:
        return bool(self.selected.get(category))

    def items(self, category: str) -> list[str]:
        return list(self.selected.get(category, []))

    def has(self, category: str, item: str) -> bool:
        return item in self.selected.get(category, ())

    def select(self, category: str, item: str, on: bool = True) -> None:
        chosen = self.selected.setdefault(category, [])
        dropped = self.excluded.setdefault(category, [])
        if on:
            if item not in chosen:
                chosen.append(item)
            if item in dropped:
                dropped.remove(item)
        else:
            if item in chosen:
                chosen.remove(item)
            if item not in dropped:
                dropped.append(item)

    @classmethod
    def from_inventory(cls, inventory: Inventory, previous: Plan | None = None) -> Plan:
        """Default choices, remembering what the user picked or excluded last time."""
        plan = cls(action=inventory.kind, options=dict(previous.options) if previous else {})
        for section in inventory.sections:
            section_on = section.default_on
            if previous is not None and (section.id in previous.selected or section.id in previous.excluded):
                section_on = previous.has_category(section.id)
            for item in section.selectable:
                on = section_on and item.default == Default.ON
                nested: list[tuple[str, bool]] = []
                if previous is not None:
                    prefix = item.id + "/"
                    nested = [(i, True) for i in previous.selected.get(section.id, ()) if i.startswith(prefix)]
                    nested += [(i, False) for i in previous.excluded.get(section.id, ()) if i.startswith(prefix)]
                    if item.id in previous.excluded.get(section.id, ()):
                        on = False
                    elif item.id in previous.selected.get(section.id, ()):
                        on = True
                if nested and any(chosen for _i, chosen in nested):
                    # Last time only some parts of this item were chosen (subfolders): keep exactly those.
                    plan.select(section.id, item.id, False)
                    for sub, chosen in nested:
                        plan.select(section.id, sub, chosen)
                    continue
                plan.select(section.id, item.id, on)
        plan.settle(inventory)
        return plan

    def settle(self, inventory: Inventory, prefer: frozenset[str] | set[str] = frozenset()) -> None:
        """Never keep both items of a pair of alternatives: the one in ``prefer`` ("section/item") stays,
        otherwise the recommended one."""
        for section in inventory.sections:
            for item in section.selectable:
                alt = item.alternative
                if alt is None or not self.has(section.id, item.id) or not self.has(*alt):
                    continue
                mine, theirs = f"{section.id}/{item.id}", "/".join(alt)
                other = inventory.item(*alt)
                if mine in prefer and theirs not in prefer:
                    keep_mine = True
                elif theirs in prefer and mine not in prefer:
                    keep_mine = False
                else:
                    keep_mine = item.default == Default.ON or other is None or other.default != Default.ON
                if keep_mine:
                    self.select(*alt, False)
                else:
                    self.select(section.id, item.id, False)

    def to_dict(self) -> dict[str, Any]:
        return {"action": self.action, "selected": self.selected, "excluded": self.excluded, "options": self.options}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Plan:
        return cls(
            action=d.get("action", "export"),
            selected={k: list(v) for k, v in (d.get("selected") or {}).items()},
            excluded={k: list(v) for k, v in (d.get("excluded") or {}).items()},
            options=dict(d.get("options") or {}),
        )

    def size(self, inventory: Inventory) -> int:
        total = 0
        for cat, items in self.selected.items():
            for item_id in items:
                item = inventory.item(cat, item_id)
                if item and item.size:
                    total += item.size
        return total
