"""Translation catalogs: extract the strings of the program and check a catalog.

    python3 tools/i18n.py extract            write src/distrohopper/locale/messages.pot
    python3 tools/i18n.py check it           list strings missing from it.po (exit 1 if any)
    python3 tools/i18n.py update it          add missing strings to it.po, empty, ready for a PO editor

Strings are the literal arguments of ``_()``, ``N_()`` and ``ngettext()``.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "distrohopper"
LOCALE = SRC / "locale"
sys.path.insert(0, str(ROOT / "src"))

from distrohopper.core.i18n import parse_po  # noqa: E402


def extract() -> dict[str, tuple[str | None, list[str]]]:
    """{msgid: (msgid_plural or None, ["file:line", ...])} in source order."""
    found: dict[str, tuple[str | None, list[str]]] = {}
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else node.func.attr
                if isinstance(node.func, ast.Attribute)
                else ""
            )
            if name not in ("_", "N_", "ngettext") or not node.args:
                continue
            first = node.args[0]
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                continue
            plural = None
            if name == "ngettext" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                plural = node.args[1].value
            where = f"{path.relative_to(ROOT / 'src')}:{node.lineno}"
            entry = found.setdefault(first.value, (plural, []))
            entry[1].append(where)
    return found


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'


def write_pot(found: dict[str, tuple[str | None, list[str]]]) -> Path:
    lines = ['msgid ""', 'msgstr ""', '"Content-Type: text/plain; charset=UTF-8\\n"', ""]
    for msgid, (plural, places) in found.items():
        lines.append("#: " + " ".join(places[:3]))
        lines.append(f"msgid {_quote(msgid)}")
        if plural is not None:
            lines += [f"msgid_plural {_quote(plural)}", 'msgstr[0] ""', 'msgstr[1] ""']
        else:
            lines.append('msgstr ""')
        lines.append("")
    out = LOCALE / "messages.pot"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def missing(lang: str) -> list[str]:
    po = LOCALE / f"{lang}.po"
    catalog = parse_po(po.read_text(encoding="utf-8")) if po.is_file() else {}
    return [m for m in extract() if m not in catalog]


def unused(lang: str) -> list[str]:
    po = LOCALE / f"{lang}.po"
    catalog = parse_po(po.read_text(encoding="utf-8")) if po.is_file() else {}
    used = extract()
    return [m for m in catalog if m and m not in used]


def update(lang: str) -> int:
    found = extract()
    po = LOCALE / f"{lang}.po"
    have = parse_po(po.read_text(encoding="utf-8")) if po.is_file() else {}
    add = []
    for msgid, (plural, _places) in found.items():
        if msgid in have:
            continue
        add.append(f"msgid {_quote(msgid)}")
        if plural is not None:
            add += [f"msgid_plural {_quote(plural)}", 'msgstr[0] ""', 'msgstr[1] ""']
        else:
            add.append('msgstr ""')
        add.append("")
    if add:
        with open(po, "a", encoding="utf-8") as fh:
            fh.write("\n" + "\n".join(add))
    return len([a for a in add if a.startswith("msgid ")])


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("extract", "check", "update"):
        print(__doc__)
        return 2
    if argv[0] == "extract":
        print(write_pot(extract()))
        return 0
    lang = argv[1] if len(argv) > 1 else "it"
    if argv[0] == "update":
        print(f"{update(lang)} strings added to {lang}.po")
        return 0
    gaps = missing(lang)
    for m in gaps:
        print(m)
    extra = unused(lang)
    if extra:
        print(f"{len(extra)} translations are no longer used", file=sys.stderr)
    print(f"{len(gaps)} missing", file=sys.stderr)
    return 1 if gaps else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
